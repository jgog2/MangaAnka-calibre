import unittest
from types import SimpleNamespace
from unittest import mock

from qt.core import QObject

from calibre_plugins.manganana.presentation import localized_details as details
from calibre_plugins.manganana.providers.mangadex_source import local_descriptions


class DetailsTests(unittest.TestCase):
    def setUp(self):
        self.language = 'es'
        for name, value in (('reader_language', lambda: self.language), ('setup', SimpleNamespace(installed=lambda *_a: False))):
            patch = mock.patch.object(details, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.view = details.LocalizedDetails.__new__(details.LocalizedDetails)
        QObject.__init__(self.view)
        self.view.worker, self.view.texts, self.view.problems = None, {}, set()
        listing = dict(source_id='mangadex', title='Attack on Titan', descriptions={'es-la': 'Sinopsis.'},
                       structured_titles=[dict(language='es', title='Ataque a los Titanes')])
        self.view.d = SimpleNamespace(workflow_state=SimpleNamespace(selected_provider_record={}), _search_content_results=[listing],
                                      translation_controls=SimpleNamespace(root='', names=(), minor=()))

    def test_official_texts_come_from_the_same_manga(self):
        original = dict(title='Attack on Titan', description='English.', status='Complete', tags=['Action', 'Seinen'])
        shown = self.view.localize(original)
        self.assertEqual(('Ataque a los Titanes', 'Sinopsis.', 'Completo', ['Acción', 'Seinen']),
                         tuple(shown[key] for key in ('title', 'description', 'status', 'tags')))
        self.assertEqual('Attack on Titan', original['title'])
        other = self.view.localize(dict(title='Berserk', description='English.'))
        self.assertEqual(('Berserk', 'English.'), (other['title'], other['description']))

    def test_english_readers_see_the_source_text(self):
        self.language = 'en'
        original = dict(title='Attack on Titan', status='Complete')
        self.assertIs(original, self.view.localize(original))

    def test_mangadex_descriptions(self):
        self.assertEqual({'fr': 'Bonjour'}, local_descriptions(dict(description=dict(en='Hi', fr=' Bonjour ', it='Ciao', de=''))))
        self.assertEqual({}, local_descriptions(dict(description=[])))


if __name__ == '__main__':
    unittest.main()
