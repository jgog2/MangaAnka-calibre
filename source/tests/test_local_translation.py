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
        self.settings=('test','es',(),'')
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

    def test_cancellation(self):
        def cancel():
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            translate_records(self.records,self.settings,cancel,runner=fake_run)
