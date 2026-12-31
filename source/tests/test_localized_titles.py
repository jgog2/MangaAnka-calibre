import unittest
from types import SimpleNamespace

from calibre_plugins.manganana.common.core_helpers import choose_preferred_title
from calibre_plugins.manganana.discovery import localized_titles as local
from calibre_plugins.manganana.discovery.canonical_identity import fold_accents
from calibre_plugins.manganana.discovery.search_ranking import MatchTier, match_result
from calibre_plugins.manganana.metadata.title_metadata import title_language_label


def titles(*pairs):
    return [dict(language=code, title=text, primary=False) for code, text in pairs]


TITAN = dict(source_id='mangadex', id='1', title='Attack on Titan', external_ids={'anilist_id': '53390'}, structured_titles=titles(
    ('en', 'AoT'), ('en', 'Attack on Titan'), ('ja-ro', 'Shingeki no Kyojin'), ('es', 'Ataque a los Titanes'),
    ('fr', "L'Attaque des Titans"), ('de', 'Attack on Titan'), ('es-la', 'Ataque de los Titanes')))


class LocalizedTitleTests(unittest.TestCase):
    def test_typed_title_finds_the_english_one(self):
        for query in ('ataque a los titanes', "l'attaque des titans", 'Ataque de los Titanes', 'ataque a los'):
            self.assertEqual('Attack on Titan', local.search_alias(query, [TITAN])[0], query)

    def test_english_and_unrelated_searches_are_left_alone(self):
        for query in ('Attack on Titan', 'shingeki no kyojin', 'ataque', 'Berserk', ''):
            self.assertIsNone(local.search_alias(query, [TITAN]), query)

    def test_external_id_chooses_the_official_english_title(self):
        row = dict(TITAN, structured_titles=titles(('en', 'Shingeki'), ('es', 'Ataque a los Titanes')))
        known = SimpleNamespace(english_title='Attack on Titan', cross_ids={'anilist_id': '53390'})
        other = SimpleNamespace(english_title='Wrong', cross_ids={'anilist_id': '1'})
        self.assertEqual('Attack on Titan', local.search_alias('ataque a los titanes', [row], (other, known))[0])

    def test_english_source_answers_to_the_typed_title(self):
        row = dict(source_id='mangapill', id='9', title='Attack on Titan', alternate_titles=[])
        _alias, typed = local.search_alias('ataque a los titanes', [TITAN])
        self.assertTrue(local.is_same_title(row, 'Attack On Titan'))
        self.assertFalse(local.is_same_title(dict(title='Attack on Titan: Lost Girls'), 'Attack on Titan'))
        added = local.add_title(row, typed)
        self.assertEqual([], row['alternate_titles'])
        self.assertIs(MatchTier.EXACT_ALIAS, match_result('Ataque a los titanes', added).tier)

    def test_accents(self):
        self.assertEqual('demonios', fold_accents('demoníos'))
        self.assertEqual('ガンダム', fold_accents('ガンダム'))
        self.assertIs(MatchTier.EXACT_PRIMARY, match_result('el corazon', dict(title='El Corazón')).tier)

    def test_cards(self):
        pill = dict(source_id='mangapill', id='9', title='Attack on Titan', canonical_work_id='w', _canonical_identity_confidence='high')
        rows = [dict(TITAN, canonical_work_id='w', _canonical_identity_confidence='high'), pill, dict(source_id='x', id='3', title='Other')]
        self.assertEqual({('mangadex', '1'): 'Ataque a los Titanes', ('mangapill', '9'): 'Ataque a los Titanes'}, local.card_titles(rows, 'es'))
        self.assertEqual({}, local.card_titles(rows, 'en'))

    def test_regional_titles_and_labels(self):
        rows = titles(('en', 'Demon Slayer'), ('es-la', 'Guardianes de la noche'), ('ja-ro', 'Kimetsu no Yaiba'))
        self.assertEqual('Guardianes de la noche', choose_preferred_title(rows, 'es'))
        self.assertEqual('Demon Slayer', choose_preferred_title(rows, 'ja'))
        self.assertEqual('Spanish (Latin America)', title_language_label(rows[1]))


if __name__ == '__main__':
    unittest.main()
