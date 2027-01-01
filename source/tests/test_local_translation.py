import io
from pathlib import Path
import tempfile
import unittest

from PIL import Image
from calibre_plugins.manganana.books.imaging.local_translation import translate_records
from calibre_plugins.manganana.books.imaging.translator_setup import installed


def fake_run(settings,folder,check,count,progress):
    info=[]
    for path in sorted(folder.glob('*.input')):
        with Image.open(path) as source:
            Image.new('RGB',source.size,'black').save(path.with_suffix('.png'))
        info.append((path.stem,1,0))
    return info


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.settings=('test','es',(),())
        self.image=Image.new('RGB',(80,40),'white')
        b=io.BytesIO()
        self.image.save(b,'PNG')
        self.data=b.getvalue()
        self.records=[dict(size=self.image.size,image=self.image),dict(size=self.image.size,blob=self.data)]

    def test_off_is_identity(self):
        self.assertIs(self.records,translate_records(self.records,None,None)[0])
        self.assertFalse(installed('', 'es'))

    def test_preview_and_final_match(self):
        rows,stats=translate_records(self.records,self.settings,lambda:None,runner=fake_run)
        self.assertEqual((2,0,0),stats)
        self.assertEqual(rows[0]['image'].tobytes(),Image.open(io.BytesIO(rows[1]['blob'])).tobytes())
        self.assertEqual(self.image.getpixel((0,0)),(255,255,255))
        self.assertEqual(self.records[1]['blob'],self.data)

    def test_staged_import(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'page.png'
            p.write_bytes(self.data)
            rows,_=translate_records([dict(local_path=str(p),size=self.image.size)],
                                     self.settings,lambda:None,runner=fake_run)
            self.assertNotEqual(rows[0]['local_path'],str(p))
            self.assertEqual(p.read_bytes(),self.data)

    def test_empty_and_partial(self):
        rows,stats=translate_records(self.records,self.settings,lambda:None,
                                      runner=lambda *a:[('000000',0,1),('000001',0,0)])
        self.assertEqual((0,1,2),stats)
        self.assertEqual(self.records,rows)
        with self.assertRaises(ValueError):
            translate_records(self.records,self.settings,lambda:None,runner=lambda *a:[])

    def test_finished_pages_are_never_repeated(self):
        from calibre_plugins.manganana.books.imaging.local_translation import TranslationCache, page_key, preview_records, translate_preview
        cache=TranslationCache(); seen=[]; order=[]
        self.records[0]=dict(size=self.image.size,image=Image.new('RGB',self.image.size,'gray'))
        # The same pixels count as one page however they are stored.
        self.assertEqual(page_key(dict(image=self.image,size=self.image.size),self.settings),page_key(self.records[1],self.settings))
        def one_page(settings,folder,check,count,progress,page):
            check()
            order.append((folder/'first.txt').read_text('ascii'))
            for path in sorted(folder.glob('*.input')):
                with Image.open(path) as source:
                    Image.new('RGB',source.size,'black').save(path.with_suffix('.png'))
                page(path.stem,2,1)
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            translate_preview(self.records,self.settings,lambda:None,cache,lambda *a:seen.append(a),lambda:(1,),runner=one_page)
        self.assertEqual(['000001'],order)
        rows,waiting,stats=preview_records(self.records,self.settings,cache)
        self.assertEqual(([1],(2,1,0)),(waiting,stats))
        self.assertIs(self.records[1],rows[1])
        self.assertEqual((0,0,0),rows[0]['image'].getpixel((0,0)))
        self.assertEqual([(0,2,-1),(1,2,0)],seen)
        # The export reuses the finished page and translates only the other one.
        asked=[]
        def rest(settings,folder,check,count,progress):
            asked.extend(path.stem for path in folder.glob('*.input'))
            return fake_run(settings,folder,check,count,progress)
        _rows,stats=translate_records(self.records,self.settings,lambda:None,runner=rest,cache=cache)
        self.assertEqual((['000001'],(3,1,0)),(asked,stats))
        self.assertEqual([0,1],preview_records(self.records,('test','fr',(),()),cache)[1])

    def test_cancellation(self):
        def cancel():
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            translate_records(self.records,self.settings,cancel,runner=fake_run)

    def test_progress_reports_every_page_and_logs_the_time(self):
        from calibre_plugins.manganana.books.imaging.local_translation import translation_progress
        def paced(settings,folder,check,count,progress):
            rows=fake_run(settings,folder,check,count,progress)
            for done in range(1,count+1):
                progress(done)
            return rows
        records=[dict(size=self.image.size,image=self.image) for _ in range(6)]
        seen,log=[],[]
        translate_records(records,self.settings,lambda:None,log.append,runner=paced,report=lambda *a:seen.append(a))
        self.assertEqual([0,1,2,3,4,5,6],[row[0] for row in seen])
        self.assertTrue(all(row[1]==6 for row in seen))
        self.assertIsNone(seen[3][2])
        self.assertIsNotNone(seen[4][2])
        self.assertIn('seconds per page',log[-1])
        self.assertIn('15 of 223',translation_progress(30,1,1,15,223,600))
        self.assertIn('10 min',translation_progress(30,1,1,15,223,600))

    def test_log_milestones_survive_pages_finishing_together(self):
        def jumpy(settings,folder,check,count,progress):
            rows=fake_run(settings,folder,check,count,progress)
            for done in (*range(3,count,3),count):
                progress(done)
            return rows
        records=[dict(size=self.image.size,image=self.image) for _ in range(130)]
        log=[]
        translate_records(records,self.settings,lambda:None,log.append,runner=jumpy)
        reached=[int(line.split()[1]) for line in log if line.startswith('Translated ') and ' of ' in line]
        self.assertEqual([1,2,3,4,5],[value//25 for value in reached[:5]])
        self.assertEqual(130,reached[-1])
        self.assertEqual(len(set(reached)),len(reached))

    def test_workers_follow_the_computer(self):
        from unittest import mock
        from calibre_plugins.manganana.books.imaging import local_translation as module
        for cores,memory,expected in ((2,8000,1),(4,8000,1),(12,16000,3),(32,64000,4),(12,2000,1),(12,0,2)):
            with mock.patch.object(module.os,'cpu_count',return_value=cores), mock.patch.object(module,'_free_memory',return_value=memory):
                self.assertEqual(expected,module.worker_count())
        self.assertGreaterEqual(module._free_memory(),0)

    def test_speed_ignores_startup_and_previews_never_replace_a_download(self):
        from unittest import mock
        from calibre_plugins.manganana.books.imaging import local_translation as module
        Pace=module.Pace
        now=[0.]
        with mock.patch.object(module.time,'monotonic',lambda:now[0]), mock.patch.object(Pace,'seconds',0.), mock.patch.object(Pace,'guess',0.):
            clock=Pace(200)
            now[0]=10.          # Starting up.
            self.assertIsNone(clock.step(1))
            for done in range(2,31):
                now[0]+=.6
                left=clock.step(done)
            self.assertAlmostEqual(.6,Pace.seconds,2)
            self.assertAlmostEqual(.6*170,left,1)
            preview=Pace(12,preview=True)
            for done in range(1,13):
                now[0]+=2
                preview.step(done)
            self.assertAlmostEqual(.6,Pace.seconds,2)
            self.assertAlmostEqual(2,Pace.guess,2)
