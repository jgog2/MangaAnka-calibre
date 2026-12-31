"""AZW3 page conservation, layout records, cancellation and atomic output."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
import threading
import unittest

from PIL import Image
from calibre_plugins.manganana.books.output.book_export import validate_output, write_book
from calibre_plugins.manganana.books.output import kindle_export as kindle

INFO = (b'<ComicInfo><Title>Kindle</Title><Series>Fixture</Series><Number>2</Number>'
        b'<Writer>A Writer</Writer><LanguageISO>fr</LanguageISO></ComicInfo>')


def blob(shade, size=(60, 90), fmt='PNG'):
    out = BytesIO()
    with Image.new('L', size, shade) as value:
        value.putpixel((shade % size[0], 1), 255 - shade)
        value.save(out, fmt)
    return out.getvalue()


def rows(blobs):
    return iter([(i, ('.img', data, 'INDIVIDUAL')) for i, data in enumerate(blobs)])


def reading_order(path):
    """Page images in KF8 reading order, using Calibre's independent reader."""
    from lxml import etree
    from calibre.ebooks.mobi.reader.mobi6 import MobiReader
    from calibre.ebooks.mobi.reader.mobi8 import Mobi8Reader
    from calibre.ptempfile import TemporaryDirectory
    from calibre.utils.logging import DevNull
    previous = os.getcwd()
    with TemporaryDirectory('_kf8') as folder:
        os.chdir(folder)
        try:
            opf = Path(Mobi8Reader(MobiReader(str(path), DevNull()), DevNull())())
            root = etree.parse(str(opf)).getroot()
            items = {n.get('id'): n.get('href') for n in root.iter('{*}item')}
            spine = next(root.iter('{*}spine'))
            pages = []
            for ref in spine.iter('{*}itemref'):
                document = (opf.parent / items[ref.get('idref')]).resolve()
                images = list(etree.parse(str(document), etree.XMLParser(recover=True)).getroot().iter('{*}img'))
                pages.append([(document.parent / n.get('src')).resolve().read_bytes() for n in images])
            return pages
        finally:
            os.chdir(previous)


class KindleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / 'book.azw3'

    def values(self):
        with self.output.open('rb') as stream:
            return kindle._layout(stream)[4]

    def test_pages_keep_exact_bytes_order_and_direction(self):
        cover = self.root / 'cover.png'
        cover.write_bytes(blob(77, (50, 70)))
        blobs = [blob(10), blob(20, fmt='JPEG'), blob(30, (180, 90)), blob(40), blob(10), blob(50, fmt='JPEG')]
        count = write_book(self.output, 'azw3', rows(blobs), 'Kindle', INFO, reading_direction='rtl', cover_path=cover)
        self.assertEqual(len(blobs), count)
        self.assertEqual([[item] for item in blobs], reading_order(self.output))
        values = self.values()
        self.assertEqual([b'rtl'], values[527])
        self.assertEqual([b'horizontal-rl'], values[525])
        self.assertEqual([b'true'], values[kindle.FIXED_LAYOUT])
        self.assertEqual([b'comic'], values[kindle.BOOK_TYPE])
        self.assertEqual([b'60x90'], values[kindle.ORIGINAL_RESOLUTION])
        from calibre.ebooks.metadata.meta import get_metadata
        with self.output.open('rb') as stream:
            metadata = get_metadata(stream, 'azw3')
        self.assertEqual(('Kindle', ['A Writer']), (metadata.title, metadata.authors))
        with Image.open(BytesIO(metadata.cover_data[1])) as stored:
            self.assertEqual((50, 70), stored.size)  # Calibre may store artwork as JPEG.
        self.assertEqual([self.output, cover], sorted(self.root.iterdir()))

    def test_missing_cover_uses_first_page_without_adding_a_page(self):
        blobs = [blob(10), blob(20)]
        self.assertEqual(2, write_book(self.output, 'azw3', rows(blobs), 'No cover', reading_direction='ltr'))
        self.assertEqual([[item] for item in blobs], reading_order(self.output))
        self.assertEqual(2, validate_output(self.output, 'azw3'))

    def test_cancelling_the_conversion_keeps_the_previous_file(self):
        self.output.write_bytes(b'original')
        started = threading.Event()
        original = kindle._convert

        def convert(source, target, check):
            started.set()
            return original(source, target, check)

        def check():
            if started.is_set():
                raise InterruptedError('cancel')
        kindle._convert = convert
        try:
            with self.assertRaises(InterruptedError):
                write_book(self.output, 'azw3', rows([blob(10), blob(20)]), 'Cancel', check=check)
        finally:
            kindle._convert = original
        self.assertEqual(b'original', self.output.read_bytes())
        self.assertEqual([self.output], list(self.root.iterdir()))

    def test_failed_conversion_reports_an_error_and_leaves_nothing(self):
        broken = self.root / 'broken.epub'
        broken.write_bytes(b'not a book')
        with self.assertRaisesRegex(ValueError, 'Calibre could not create the AZW3 book'):
            kindle._convert(broken, self.output, None)
        self.assertFalse(self.output.exists())

    def test_validation_rejects_wrong_counts_damage_and_other_files(self):
        write_book(self.output, 'azw3', rows([blob(10), blob(20)]), 'Valid')
        with self.assertRaisesRegex(ValueError, 'expected 3 pages, found 2'):
            validate_output(self.output, 'azw3', 3)
        data = self.output.read_bytes()
        self.output.write_bytes(data[:len(data) // 3])
        with self.assertRaises(ValueError):
            validate_output(self.output, 'azw3', 2)
        self.output.write_bytes(b'PK' * 100)
        with self.assertRaisesRegex(ValueError, 'not a Kindle book'):
            validate_output(self.output, 'azw3')

    def test_canvas_is_the_usual_page_size(self):
        self.assertEqual((10, 20), kindle._canvas([(40, 20), (10, 20), (10, 20)]))
        self.assertEqual((40, 20), kindle._canvas([(10, 20), (40, 20)]))

    def test_module_is_packaged(self):
        from tools.build_plugin import files_to_package
        names = {name for _path, name in files_to_package(Path(__file__).resolve().parents[1])}
        self.assertIn('books/output/kindle_export.py', names)


if __name__ == '__main__':
    unittest.main()
