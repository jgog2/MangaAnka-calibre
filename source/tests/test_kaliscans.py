"""Offline provider checks. Fixtures contain no HAR credentials or artwork."""
import json
import unittest
from calibre_plugins.manganana.providers.kaliscans_source import KaliScansSource
from calibre_plugins.manganana.providers.source_policy import is_source_enabled

URL = 'https://kaliscans.org/series/test'
HOST = 'https://storage.zonatmo.org'


class KaliScansTests(unittest.TestCase):
    def test_opt_in_and_search(self):
        calls = []
        item = dict(title='Example', url='/series/test', author_names=['One'], cover=HOST+'/cover.png')
        def fetch(url):
            calls.append(url)
            return ('<h2>1 result for Example</h2><script id="json-data" type="application/json">'
                    + json.dumps(item) + '</script>').encode()
        source = KaliScansSource(fetch)
        self.assertFalse(is_source_enabled({}, source))
        self.assertFalse(source.search('a')['rows'])
        self.assertEqual([], calls)
        row = source.search('a', include_adult=True)['rows'][0]
        self.assertTrue(row['adult'])
        self.assertEqual(URL, row['url'])
        self.assertEqual(['en'], row['available_languages'])

    def test_series_and_fractional_chapters(self):
        doc = '<h1>Test &amp; Co</h1><strong>Authors :</strong> <span>One</span>'
        doc += ''.join('<a href="/series/test/'+n+'">Read</a>' for n in ('10','2-5','2','2'))
        source = KaliScansSource(lambda url: doc.encode())
        self.assertTrue(source.get_manga(URL)['adult'])
        self.assertEqual('Test & Co', source.get_manga(URL)['title'])
        self.assertEqual(['2','2.5','10'], [r['chapter'] for r in source.get_chapters(URL,'en')])
        self.assertEqual([], source.get_chapters(URL,'de'))
        self.assertEqual(3, source.get_download_plan(URL,'en')['bonus_chapters'])
        self.assertIsNone(source.parse_manga_ref(URL+'/1'))
        self.assertIsNone(source.parse_manga_ref('https://kaliscans.org.example.org/series/test'))

    def test_reader_order_and_hosts(self):
        def manifest(numbers, host=HOST):
            doc = ''.join(f'<img alt="Book - Page {n}" src="{host}/{n}.png">' for n in numbers)
            return KaliScansSource(lambda url:doc.encode()).get_page_manifest(URL+'/1')
        self.assertEqual([HOST+'/1.png',HOST+'/2.png'],manifest([1,2])['full'])
        for numbers in ([], [2], [1,3], [1,1]):
            with self.assertRaises(ValueError):
                manifest(numbers)
        with self.assertRaises(ValueError):
            manifest([1], 'https://other.example')
        self.assertEqual('.webp',KaliScansSource.page_extension(b'RIFF1234WEBP'))

    def test_cancel_before_fetch(self):
        def cancel():
            raise InterruptedError()
        source = KaliScansSource(lambda _: self.fail('unexpected request'),cancel)
        with self.assertRaises(InterruptedError):
            source.get_manga(URL)
