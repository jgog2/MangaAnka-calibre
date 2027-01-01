"""One language choice drives menus, titles, search and downloads."""
import unittest
from unittest import mock

from calibre_plugins.manganana.app.settings import reader_language as reader


class Prefs(dict):
    def __missing__(self, _key):
        return ''


class ReaderLanguageTests(unittest.TestCase):
    def setUp(self):
        self.prefs = Prefs(language='en', ui_language='system')
        patch = mock.patch.object(reader, 'prefs', self.prefs)
        patch.start()
        self.addCleanup(patch.stop)

    def test_everyone_is_asked_once(self):
        self.assertTrue(reader.needs_question())
        reader.set_reader_language('de')
        self.assertFalse(reader.needs_question())
        self.assertEqual(('de', 'de', 'de'), (reader.reader_language(), reader.interface_choice(), self.prefs['language']))

    def test_guess_prefers_an_earlier_choice(self):
        self.assertEqual('fr', reader.best_guess(['it-IT', 'fr-CA']))
        self.assertEqual('en', reader.best_guess(['pt-BR']))
        self.prefs['language'] = 'es-la'
        self.assertEqual('es', reader.best_guess(['en-US']))
        self.prefs['language'] = 'pt-br'        # Offered by 1.0 only.
        self.assertEqual('en', reader.best_guess(['en-US']))

    def test_menus_can_differ(self):
        reader.set_reader_language('es')
        self.prefs['ui_language'] = 'en'
        self.assertEqual('en', reader.interface_choice())


class SpanishTests(unittest.TestCase):
    def source(self, spain, latin):
        from calibre_plugins.manganana.providers import mangadex_source as dex
        dex._SPANISH.clear()
        asked = []

        def api(url, **_kw):
            code = url.split('translatedLanguage%5B%5D=')[1].split('&')[0]
            if '/aggregate' in url:
                count = dict(zip(('es', 'es-la'), (spain, latin)))[code]
                return dict(volumes={'1': dict(volume='1', count=count, chapters={str(n): dict(chapter=str(n), id=str(n), count=1) for n in range(count)})})
            asked.append(code)
            return dict(data=[])
        return dex.MangaDexSource(api_json=api), asked

    def test_the_fuller_spanish_version_is_used_alone(self):
        manga = 'https://mangadex.org/title/11111111-1111-4111-8111-111111111111'
        for spain, latin, expected in ((3, 9, 'es-la'), (9, 3, 'es'), (0, 4, 'es-la')):
            source, asked = self.source(spain, latin)
            source.get_chapters(manga, 'es')
            self.assertEqual([expected], asked)

    def test_regions_are_reported_as_one_language(self):
        from calibre_plugins.manganana.providers.mangadex_source import reported_languages
        self.assertEqual(['en', 'es', 'fr'], reported_languages(dict(availableTranslatedLanguages=['en', 'es-la', 'fr', 'es'])))


class MangaKTests(unittest.TestCase):
    def test_one_unusual_link_does_not_hide_the_other_results(self):
        from calibre_plugins.manganana.providers.mangak_source import MangaKSource
        source = MangaKSource()
        items = [dict(id=1, name='Odd', url='/Not_A-Valid/Link'), dict(id=2, name='Good', url='/good-manga')]
        source._json = lambda _url, **_kw: dict(data=dict(items=items, pagination=dict(total=2)))
        self.assertEqual(['Good'], [row['title'] for row in source.search('good')['rows']])


if __name__ == '__main__':
    unittest.main()
