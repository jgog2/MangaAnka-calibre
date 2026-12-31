"""Pinned downloads, complete-install detection and safe removal. No network."""
import hashlib
import io
from pathlib import Path
import json
import tempfile
import unittest
from unittest import mock
import zipfile

from calibre_plugins.manganana.books.imaging import translator_setup as setup


class Response(io.BytesIO):
    headers = {}


class SetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'MangaAnka-translator'
        self.root.mkdir()

    def make_runtime(self):
        interpreter = setup.interpreter(self.root)
        interpreter.parent.mkdir(parents=True)
        interpreter.write_bytes(b'')
        for name in ('detect.onnx', 'read.onnx', 'words.txt'):
            (self.root / name).write_bytes(b'x')
        (self.root / 'ready.json').write_text(json.dumps(dict(runtime=setup._stamp())))

    def test_changed_download_is_discarded(self):
        target = self.root / 'file'
        with mock.patch.object(setup.urllib.request, 'urlopen', lambda *a, **k: Response(b'changed')):
            with self.assertRaisesRegex(ValueError, 'did not match'):
                setup._download('https://example.invalid/x', hashlib.sha256(b'expected').hexdigest(), target, lambda: None, lambda part: None)
        self.assertEqual([], list(self.root.iterdir()))

    def test_cancelled_download_leaves_nothing(self):
        def cancel():
            raise InterruptedError
        with mock.patch.object(setup.urllib.request, 'urlopen', lambda *a, **k: Response(b'data')):
            with self.assertRaises(InterruptedError):
                setup._download('https://example.invalid/x', '0', self.root / 'file', cancel, lambda part: None)
        self.assertEqual([], list(self.root.iterdir()))

    def test_language_needs_complete_files_and_current_runtime(self):
        self.assertFalse(setup.installed(str(self.root), 'es'))
        self.make_runtime()
        self.assertTrue(setup.runtime_ready(self.root))
        self.assertFalse(setup.installed(str(self.root), 'es'))
        self.assertEqual(setup.LANGUAGES['es'][2], setup.download_size(self.root, 'es'))
        (self.root / 'en_es/model').mkdir(parents=True)
        (self.root / 'en_es/model/model.bin').write_bytes(b'x')
        self.assertFalse(setup.installed(str(self.root), 'es'))
        (self.root / 'en_es/sentencepiece.model').write_bytes(b'x')
        self.assertTrue(setup.installed(str(self.root), 'es'))
        (self.root / 'ready.json').write_text('{"runtime": "older"}')
        self.assertFalse(setup.installed(str(self.root), 'es'))

    def test_second_language_only_downloads_its_pack(self):
        self.make_runtime()
        pack = io.BytesIO()
        with zipfile.ZipFile(pack, 'w') as target:
            for name in ('sentencepiece.model', 'model/model.bin', 'model/config.json', 'stanza/extra.bin'):
                target.writestr('en_fr/' + name, b'data')
        opened = []

        def fetch(request, timeout):
            opened.append(request.full_url)
            return Response(pack.getvalue())
        languages = dict(setup.LANGUAGES, fr=('1_9', hashlib.sha256(pack.getvalue()).hexdigest(), 65))
        with mock.patch.object(setup, 'LANGUAGES', languages), mock.patch.object(setup.urllib.request, 'urlopen', fetch), \
                mock.patch.object(setup, 'supported', lambda: True):
            setup.install(self.root, 'fr', lambda: None, lambda *a: None)
        self.assertEqual(1, len(opened))
        self.assertFalse((self.root / 'en_fr/stanza').exists())
        self.assertFalse((self.root / 'downloads').exists())
        self.assertTrue((self.root / 'engine.py').is_file())

    def test_only_its_own_folder_is_removed(self):
        other = self.root.parent / 'Calibre Library'
        other.mkdir()
        setup.remove(other)
        self.assertTrue(other.is_dir())
        setup.remove(self.root)
        self.assertFalse(self.root.exists())

    def test_downloads_are_pinned_and_worker_is_valid(self):
        digests = [digest for _url, digest in setup.UV.values()] + [row[1] for row in setup.SHARED + tuple(setup.LANGUAGES.values())]
        self.assertTrue(all(len(digest) == 64 for digest in digests))
        lines = setup.bundled('assets/translator/requirements.txt').decode().splitlines()
        self.assertTrue(all('==' in line for line in lines if line and not line.startswith((' ', '#'))))
        compile(setup.bundled('assets/translator/engine.py'), 'engine.py', 'exec')


if __name__ == '__main__':
    unittest.main()
