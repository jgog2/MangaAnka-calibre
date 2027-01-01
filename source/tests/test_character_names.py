"""Name lookup and name protection without network or the translator runtime."""
import ast
import json
from pathlib import Path
import re
import unicodedata
import unittest

from calibre_plugins.manganana.discovery import character_names as lookup

ENGINE = Path(__file__).resolve().parents[1] / 'assets/translator/engine.py'


def engine_parts(*names):
    """The language helpers alone; the engine's own libraries are not in Calibre."""
    tree = ast.parse(ENGINE.read_text('utf-8'))
    tree.body = [node for node in tree.body if getattr(node, 'name', '') in names]
    space = dict(re=re, unicodedata=unicodedata)
    exec(compile(tree, str(ENGINE), 'exec'), space)
    return space


class Words:
    score = dict(light=-3.9, guts=-5.8, hope=-4.1, will=-2.9, the=-1.5, turn=-4, on=-2)

    def known(self, word):
        return word.lower() in self.score


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def request(self, _url, data=b'', **_kw):
        sent = json.loads(data)
        self.calls.append(sent['variables'])
        if 'search' in sent['variables']:
            media = [dict(id=1, format='NOVEL', title=dict(english='Death Note'), synonyms=[]),
                     dict(id=2, format='MANGA', title=dict(romaji='DEATH NOTE'), synonyms=['DN']),
                     dict(id=3, format='MANGA', title=dict(romaji='Death Note: Special'), synonyms=[])]
            return dict(data=dict(Page=dict(media=media))), {}
        first = sent['variables']['page'] == 1
        edges = ([dict(role='MAIN', node=dict(name=row)) for row in (dict(first='Light', last='Yagami', full='Light Yagami'), dict(first='L', last='Lawliet'))]
                 if first else [dict(role='SUPPORTING', node=dict(name=dict(full='Ryuk'))), None, *(
                     dict(role='BACKGROUND', node=dict(name=dict(first=name))) for name in ('Narrator', '夜神', 'Light no Haha', 'Zoku 3', 'Gross'))])
        return dict(data=dict(Media=dict(title=dict(english='Death Note'), characters=dict(pageInfo=dict(hasNextPage=first), edges=edges)))), {}

    def test_exact_series_and_separate_names(self):
        found = lookup.find_names(('Death Note',), None, lambda: None, self.request)
        self.assertEqual(('Death Note', ('Light', 'Yagami', 'L', 'Lawliet', 'Ryuk'), ('Gross',)), found)
        self.assertEqual([dict(search='Death Note'), dict(id=2, page=1), dict(id=2, page=2)], self.calls)

    def test_known_id_skips_search_and_unknown_title_is_not_guessed(self):
        lookup.find_names(('Anything',), '2', lambda: None, self.request)
        self.assertNotIn('search', self.calls[0])
        self.assertIsNone(lookup.find_names(('Death Notes of Tokyo',), None, lambda: None, self.request))

    def test_volume_markers_are_not_part_of_the_title(self):
        for value in ('Bleach v37 (2011)', 'Bleach Vol. 37', 'Bleach - Chapter 319', 'Bleach_v01', 'Bleach #3', 'Bleach 37'):
            self.assertIn('Bleach', lookup.series_titles(value), value)
        self.assertEqual(('20th Century Boys',), lookup.series_titles('20th Century Boys'))
        self.assertEqual((), lookup.series_titles('', None))


class LockTests(unittest.TestCase):
    def setUp(self):
        space = self.space = engine_parts('Names', 'fold', 'distance')
        self.make = lambda *names: space['Names'](names, Words())

    def locked(self, text, *names):
        keeper = self.make(*names)
        return [keeper.show(mark) for mark in keeper.inside(keeper.lock(text))]

    def test_names_and_ordinary_words(self):
        for text, expected in (('LIGHT, WAKE UP!', ['Light']), ('TURN ON THE LIGHT!', []), ("CAPTAIN GUTS' MEN", ['Guts']),
                               ('YOU HAVE NO GUTS!', []), ('THANKS TO GUTS.', ['Guts']), ('HOPE NO ONE SAW', []),
                               ('RYUK WILL COME', []), ('WILL, WAKE UP!', ['Will'])):
            self.assertEqual(expected, self.locked(text, 'Light', 'Guts', 'Hope', 'Will'), text)

    def test_background_names_do_not_protect_ordinary_words(self):
        keeper = self.space['Names'](('Guts',), Words(), ('Light', 'Rickert'))
        self.assertEqual(['Rickert'], [keeper.show(mark) for mark in keeper.inside(keeper.lock('LIGHT, WAKE RICKERT!'))])

    def test_spelling_variants_and_misread_letters(self):
        self.assertEqual(['Sosuke'], self.locked('SOSUKE IS HERE', 'Sousuke'))
        # The page's own spelling is protected, never replaced.
        self.assertEqual(['Griith'], self.locked('ASK GRIITH', 'Griffith'))
        self.assertEqual([], self.locked('SOMETHING ELSE', 'Griffith'))
        self.assertEqual(['Soul Society'], self.locked('THE SOUL SOCIETY', 'Soul Society', 'Soul'))
        self.assertEqual([], self.locked("IT'S HIM", 'S'))


if __name__ == '__main__':
    unittest.main()
