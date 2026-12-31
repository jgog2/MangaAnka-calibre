import unittest
from io import BytesIO
from PIL import Image
from calibre_plugins.manganana.app.main import output_page_jobs, render_output_page, output_job_size


class StripTests(unittest.TestCase):
    def test_gutters_and_row_conservation(self):
        image = Image.new('RGB', (120, 480))
        for y in range(480):
            if 146 <= y <= 154 or 324 <= y <= 332:
                continue
            image.paste((255, y % 256, 30), (0,y,60,y+1))
            image.paste((0, y % 256, 60), (60,y,120,y+1))
        buf = BytesIO()
        image.save(buf, 'PNG')
        for record in [dict(image=image),dict(blob=buf.getvalue(),size=image.size)]:
            jobs,_ = output_page_jobs([record], 'long_strip','rtl')
            self.assertEqual(3,len(jobs))
            self.assertIn(jobs[0]['crop'][3], range(148,154))
            restored = Image.new('RGB',image.size)
            y = 0
            for job in jobs:
                ext,raw,_ = render_output_page(job,None)
                with Image.open(BytesIO(raw)) as part:
                    self.assertEqual(part.size,output_job_size(job,None))
                    restored.paste(part,(0,y))
                    y += part.height
            self.assertEqual(480,y)
            self.assertEqual(image.tobytes(),restored.tobytes())

    def test_small_pages_are_preserved(self):
        record=dict(size=(100,180),ext='.jpg',blob=b'unchanged')
        jobs,_=output_page_jobs([record],'long_strip','ltr')
        self.assertEqual(b'unchanged',render_output_page(jobs[0],None)[1])

    def test_cancellation(self):
        def stop():
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            output_page_jobs([{}],'long_strip','ltr',stop)
