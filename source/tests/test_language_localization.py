"""Offline language selection, filtering and locale regressions."""
import unittest
from calibre_plugins.manganana.common.i18n import resolve_language, tr
from calibre_plugins.manganana.discovery.saved_manga_ui import filter_languages


class LanguageTests(unittest.TestCase):
    def test_system_locales_and_explicit_override(self):
        for locale, expected in [('fr-CA', 'fr'), ('de_AT', 'de'), ('en-GB', 'en'), ('pl', 'en')]:
            self.assertEqual(expected, resolve_language('system', [locale]))
        self.assertEqual('de', resolve_language('de', ['fr']))
        self.assertEqual('fr', resolve_language('system', ['it', 'fr-FR']))
        self.assertEqual('en', resolve_language('system', []))

    def test_message_fields_are_preserved(self):
        from string import Formatter
        from calibre_plugins.manganana.common.i18n import _STRINGS
        def fields(message):
            return [field for _, field, _, _ in Formatter().parse(message) if field is not None]
        for source in _STRINGS:
            for language in ('fr', 'de'):
                with self.subTest(message=source, language=language):
                    translated = tr(source, language)
                    self.assertTrue(translated.strip())
                    self.assertEqual(fields(source), fields(translated))

    def test_every_literal_message_has_translations(self):
        import ast
        from pathlib import Path
        from calibre_plugins.manganana.common.i18n import _STRINGS
        root = Path(__file__).resolve().parents[1]
        missing = set()
        for path in root.rglob('*.py'):
            if path.relative_to(root).parts[0] in ('tests', 'tools', 'examples', 'experimental'):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding='utf8'))):
                if (isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'tr' and node.args
                        and isinstance(node.args[0], ast.Constant) and node.args[0].value not in _STRINGS):
                    missing.add(node.args[0].value)
        self.assertEqual(set(), missing)

    def test_inline_messages_do_not_gain_line_breaks(self):
        from calibre_plugins.manganana.common.i18n import _STRINGS
        for source, translations in _STRINGS.items():
            if '\n' not in source:
                self.assertFalse(any('\n' in text for text in translations), source)

    def test_redundant_import_introduction_is_hidden_in_every_language(self):
        from qt.core import QLabel
        from calibre_plugins.manganana.app.settings.config import prefs
        from tests.rc_ui_behavior import dialog
        previous = prefs['ui_language']
        try:
            for code in ('en', 'fr', 'de'):
                prefs['ui_language'] = code
                with self.subTest(language=code), dialog() as (window, app):
                    window._set_workflow_mode('import')
                    app.processEvents()
                    note = window.import_panel.findChild(QLabel, 'importIntro')
                    self.assertIsNotNone(note)
                    self.assertTrue(note.isHidden())
        finally:
            from calibre_plugins.manganana.common.i18n import configure
            prefs['ui_language'] = previous
            configure('en')

    def test_dialog_and_status_text(self):
        self.assertEqual('Quellenvergleich fehlgeschlagen.', tr('Inventory comparison failed.', 'de'))
        self.assertEqual('Clé API Google Books', tr('Google Books API Key', 'fr'))
        for code in ('fr', 'de'):
            self.assertIn('MangaDex', tr('Loading {} metadata...', code).format('MangaDex'))

    def test_translation_fallback(self):
        self.assertEqual('Lesesprache', tr('Reading language', 'de'))
        self.assertEqual('Langue de lecture', tr('Reading language', 'fr'))
        self.assertEqual('Search', tr('Search', 'en'))
        self.assertEqual('unknown', tr('unknown', 'fr'))

    def test_keep_provider_order_and_unknown_availability(self):
        rows = [{'available_languages': ['en']}, {'id': 'unknown'},
                {'available_languages': ['en', 'fr']}, {'available_languages': ['fr']}]
        self.assertEqual([rows[2], rows[3], rows[1]], filter_languages(rows, 'fr', False))
        self.assertEqual([rows[2], rows[3], rows[1], rows[0]], filter_languages(rows, 'fr', True))
        self.assertEqual([], filter_languages(rows[:1], 'de', False))
        self.assertEqual(['en'], rows[0]['available_languages'])
