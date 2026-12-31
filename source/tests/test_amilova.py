"""Synthetic Amilova reader and language-selection fixtures."""
import io
import unittest
from PIL import Image

from calibre_plugins.manganana.providers.amilova_source import (
    AmilovaSource, BASE, CATALOG, _canonical_reader, _selector)
from calibre_plugins.manganana.providers.source_policy import is_source_enabled

URL = CATALOG + '1/story.html'
PAGE = CATALOG + '9/story/kapitel-1/seite-1.html'
CHAPTER = _selector(URL, 'de', 1)
ART = BASE + '/images/7/01_800.jpg'
TITLE = """<h3 itemprop="name">Story</h3>
<a onclick="changeThumbs('de',1);" >Deutsch (12 p.)</a>
<a onclick="changeThumbs('es',1);" >Español (2 p.)</a>"""
MENU = """<div id="thumbnails_nav"><div id="selectch">
<a onclick="changeThumbs('de',1);">1</a><a onclick="changeThumbs('de',2);">2</a>
<a onclick="changeThumbs('es',3);">3</a></div>"""
READER = f"""<div class="image_wrapper webfont1" style="width:200px; height:100px;">
<img class="image" src="{ART}" />
<table style="left:10px; top:10px; width:180px; height:80px; font-size:100%; color:black;">
<tr><td>Grüße<br />Welt!</td></tr></table></div>"""


class AmilovaTests(unittest.TestCase):
    def setUp(self):
        image = io.BytesIO()
        Image.new('RGB', (200, 120), 'white').save(image, 'JPEG')
        self.data = {URL: TITLE.encode(), CHAPTER: (MENU + f'<a href="{PAGE}">1</a>').encode(),
                     PAGE: READER.encode(), ART: image.getvalue()}
        self.s = AmilovaSource(self.data.__getitem__)

    def test_opt_in_and_search(self):
        self.assertFalse(is_source_enabled({}, self.s))
        self.data[BASE+'/en/search.html?search=Story'] = (
            f'<li><a href="{URL}">Story</a></li><li><a href="{CATALOG}2/private.html">Other</a></li>').encode()
        self.data[CATALOG+'2/private.html'] = b'<h3 class="warning_title">warning</h3>'
        found = self.s.search('Story')
        self.assertEqual(1, len(found['rows']))
        self.assertEqual(['de', 'es'], found['rows'][0]['available_languages'])
        self.assertEqual(2, found['next_offset'])
        self.assertFalse(found['has_more'])
        self.assertEqual(URL, self.s.parse_manga_ref(BASE+'/fr/BD-manga/1/story.html'))
        self.assertIsNone(self.s.parse_manga_ref(URL.replace('.com', '.com.evil')))

    def test_edition_isolation(self):
        self.assertEqual([], self.s.get_chapters(URL, 'fr'))
        rows = self.s.get_chapters(URL, 'de')
        self.assertEqual(['1', '2'], [row['chapter'] for row in rows])
        self.assertEqual([PAGE], self.s.get_page_manifest(rows[0]['id'])['full'])
        for link in (PAGE.replace('seite-1', 'seite-3'), PAGE.replace('kapitel-1/seite', 'chapter-1/page'),
                     PAGE.replace('/9/', '/8/').replace('seite-1','seite-2')):
            with self.subTest(link=link), self.assertRaises(ValueError):
                self.data[CHAPTER] = (MENU + f'<a href="{PAGE}"></a><a href="{link}"></a>').encode()
                self.s.get_page_manifest(CHAPTER)

    def test_reader_render_and_preview(self):
        blob = self.s.fetch_binary(PAGE)
        self.assertEqual(blob, self.s.fetch_preview_page('', PAGE, 1)[0])
        page = Image.open(io.BytesIO(blob))
        self.assertEqual((200, 120), page.size)
        self.assertLess(page.convert('L').getextrema()[0], 100)
        self.assertEqual((255, 255), page.crop((0, 100, 200, 120)).convert('L').getextrema())

    def test_reject_bad_reader(self):
        for bad in (READER.replace(ART, 'https://example.com/x'), READER.replace('left:10', 'left:500'),
                    READER.replace('Grüße', '<script>'), '<div></div>'):
            with self.assertRaises(ValueError):
                self.data[PAGE] = bad.encode()
                self.s.fetch_binary(PAGE)
        with self.assertRaises(InterruptedError):
            self.s.with_cancel_check(lambda: self.fail_cancel()).fetch_binary(PAGE)

    def fail_cancel(self):
        raise InterruptedError()

    def test_redirect_boundary(self):
        accented = PAGE.replace('story','st%C3%B3ry')+'?a=3'
        self.assertTrue(_canonical_reader(PAGE, accented))
        for invalid in (accented.replace('/9/', '/3/'), accented.replace('.com', '.com.evil'),
                        accented.replace('seite-1','seite-2'), accented + '&key=secret'):
            self.assertFalse(_canonical_reader(PAGE, invalid))
