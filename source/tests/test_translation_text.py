"""Reading repairs and sentences shared by balloons, without the translator runtime."""
import ast
import math
from pathlib import Path
import re
import unittest

ENGINE = Path(__file__).resolve().parents[1] / 'assets/translator/engine.py'
WANTED = {'Words', 'repair', 'LOST', 'clean', 'continued', 'join', 'share', 'WHOLE', 'ACTION', 'WAITING', 'exclamation', 'EXCLAMATIONS', 'CONTRACTION',
          'SOFT', 'JOINED', 'VOWELS', 'broken_words'}
SPACE = dict(re=re, math=math)
_tree = ast.parse(ENGINE.read_text('utf-8'))
_tree.body = [node for node in _tree.body if getattr(node, 'name', '') in WANTED or (
    isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') in WANTED)]
exec(compile(_tree, str(ENGINE), 'exec'), SPACE)


class NoNames:
    MARK = '\ue100-\uf8ff'


def words():
    value = SPACE['Words'].__new__(SPACE['Words'])
    value.score = dict(seen=-4.1, i=-2.5, rip=-5.3, a=-2.0, heart=-4, what=-2.8, hundred=-4.2, forgotten=-4.9, first=-3.2,
                       appearance=-4.6, how=-3, the=-1.6, of=-1.9, fool=-5.1, rumour=-5)
    value.score['is'], value.score['if'] = -2.3, -2.9
    return value


class TextTests(unittest.TestCase):
    def test_misread_text(self):
        for given, expected in (('SEENIFIRIP', 'SEEN IF I RIP'), ('WHAT ISA HEART', 'WHAT IS A HEART'), ('HUINDRED', 'HUNDRED'),
                                ("HASN'TFORCOTTEN", "HASN'T FORGOTTEN"), ('IVE SEEN', "I'VE SEEN"), ("IT'SS A", "IT'S A"),
                                ('AFOOL', 'A FOOL'), ('RUMOR', 'RUMOR'), ('ULQUIORRA', 'ULQUIORRA'), ('KENPACHI', 'KENPACHI')):
            self.assertEqual(expected, SPACE['clean'](given, words()))

    def test_sentence_across_balloons(self):
        texts = ["I've come to...", 'My name is...', '...Take your life.', 'Sorry.', '...But I am here.', '...Really?']
        boxes = [(0, 0, 90, 60), (300, 0, 390, 60), (40, 200, 130, 260), (300, 300, 390, 360), (300, 90, 390, 150), (0, 90, 90, 150)]
        chains = SPACE['continued'](boxes, texts, NoNames)
        self.assertIn([0, 2], chains)
        self.assertEqual(5, len(chains))
        self.assertEqual("I've come to take your life.", SPACE['join']([texts[0], texts[2]], NoNames))

    def test_translation_is_shared_out_whole(self):
        texts = ["I've come to...", '...Take your life.']
        self.assertEqual(['He venido...', '...a quitarte la vida.'], SPACE['share']('He venido a quitarte la vida.', texts))
        self.assertIsNone(SPACE['share']('Hola', texts))

    def test_exclamations(self):
        say = SPACE['exclamation']
        self.assertEqual('¡Maldición!', say('Rats!', 'es'))
        self.assertEqual('Argh !', say('Ugh!', 'fr'))
        self.assertEqual('Aaah!!', say('Aaah!!', 'fr'))
        self.assertIsNone(say('Hey you!', 'de'))

    def test_only_long_words_may_be_broken(self):
        shown = lambda text: [row.replace(SPACE['SOFT'] + ' ', '-') for row in SPACE['broken_words'](text)]
        self.assertEqual('ER WIRD ZURÜCK-KOMMEN...',shown('ER WIRD ZURÜCKKOMMEN...')[0])
        self.assertEqual('VERANT-WORTLICH.',shown('VERANTWORTLICH.')[0])
        self.assertEqual([],shown('¡OLVÍDALO!'))
        self.assertEqual('HERAUS-SCHRECKEN.',shown('HERAUSSCHRECKEN.')[0])
        self.assertEqual([],shown(''))


if __name__ == '__main__':
    unittest.main()
