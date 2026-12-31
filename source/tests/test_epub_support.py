"""EPUB page conservation, metadata, container safety and output regressions."""
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image
from calibre_plugins.manganana.books.imports.local_import import inspect_book, staged_pages, cover_bytes, preview_records, import_plan
from calibre_plugins.manganana.books.imports.epub_import import inspect_epub, resolve_member, read_xml
from calibre_plugins.manganana.books.output.book_export import write_book, comicinfo_for_import
from calibre_plugins.manganana.books.output.epub_export import validate_epub
from calibre_plugins.manganana.books.output.output_series_metadata import bind_output_identity, effective_output_metadata


def image(color, size=(32, 48), fmt='PNG'):
    out = BytesIO()
    with Image.new('RGB', size, color) as value:
        value.save(out, fmt)
    return out.getvalue()


def fixture(path, bodies=None, spine=('second', 'first'), extra=None, properties='', epub2=False):
    """Independent input fixture: filename/ZIP order intentionally oppose spine."""
    bodies = bodies or {
        'first': '<img src="../images/1.png" alt=""/>',
        'second': '<img src="../images/2.png" alt=""/>',
    }
    resources = {
        'mimetype': b'application/epub+zip',
        'META-INF/container.xml': b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        'OEBPS/images/1.png': image('red'),
        'OEBPS/images/2.png': image('blue'),
        'OEBPS/images/cover.png': image('green'),
    }
    doctype = '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">' if epub2 else ''
    for name, body in bodies.items():
        resources[f'OEBPS/text/{name}.xhtml'] = (doctype + '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Page</title></head><body>' + body + '</body></html>').encode()
    resources['OEBPS/content.opf'] = (f'<package xmlns="http://www.idpf.org/2007/opf" version="{"2.0" if epub2 else "3.0"}"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:title>Fixture &amp; 漫画</dc:title><dc:creator>A Writer</dc:creator><dc:language>en</dc:language>'
        '<meta name="calibre:series" content="Fixture Series"/><meta name="calibre:series_index" content="2.5"/>'
        '<meta name="cover" content="cover"/></metadata><manifest>'
        + ''.join(f'<item id="{name}" href="text/{name}.xhtml" media-type="application/xhtml+xml" {properties}/>' for name in bodies)
        + '<item id="cover" href="images/cover.png" media-type="image/png" properties="cover-image"/>'
        '<item id="one" href="images/1.png" media-type="image/png"/><item id="two" href="images/2.png" media-type="image/png"/>'
        '</manifest><spine page-progression-direction="rtl">'
        + ''.join(f'<itemref idref="{name}"/>' for name in spine) + '</spine></package>').encode()
    resources.update(extra or {})
    with zipfile.ZipFile(path, 'w') as archive:
        for name, blob in resources.items():
            archive.writestr(name, blob)
    return path


class EpubTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='MangaAnka-epub-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def colors(self, book):
        with staged_pages(book) as records:
            colors = []
            for record in records:
                with Image.open(record['local_path']) as page:
                    colors.append(page.convert('RGB').getpixel((0, 0)))
            return colors

    def test_import_uses_spine_instead_of_filename_order_and_separate_cover(self):
        book = inspect_book(fixture(self.root/'input.epub'))
        self.assertEqual((book['pages'], book['title'], book['series'], book['number'], book['reading_direction']),
                         (2, 'Fixture & 漫画', 'Fixture Series', '2.5', 'rtl'))
        self.assertEqual(self.colors(book), [(0, 0, 255), (255, 0, 0)])
        with Image.open(BytesIO(cover_bytes(book))) as cover:
            self.assertEqual(cover.getpixel((0, 0)), (0, 128, 0))
        self.assertEqual(len(import_plan([book], output_format='epub')), 1)
        samples = preview_records(book)
        self.assertEqual(len(samples), 2)
        for sample in samples:
            sample['image'].close()

    def test_epub2_doctype_and_svg_image_wrappers(self):
        body = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 32 48"><image xlink:href="../images/1.png" width="32" height="48"/></svg>'
        book = inspect_book(fixture(self.root/'input.epub', bodies={'first': body}, spine=('first',), epub2=True))
        self.assertEqual(self.colors(book), [(255, 0, 0)])

    def test_repeated_spine_image_is_not_deduplicated(self):
        book = inspect_book(fixture(self.root/'repeat.epub', spine=('first', 'first', 'second')))
        self.assertEqual(book['pages'], 3)
        self.assertEqual(self.colors(book), [(255, 0, 0), (255, 0, 0), (0, 0, 255)])

    def test_fixed_layout_output_round_trip_metadata_provenance_and_direction(self):
        output = self.root/'out.epub'
        original = inspect_book(fixture(self.root/'input.epub'))
        row = bind_output_identity(import_plan([original])[0])
        row['output_overrides'] = dict(title='Edited & 漫画', series='Edited Series', author='New Writer', series_index=67.5)
        row.update(effective_output_metadata(row, output_format='epub'))
        cover = self.root/'cover.png'; cover.write_bytes(image('green'))
        xml = comicinfo_for_import(original, row, 2)
        pages = iter([(0, ('.png', image('red'), 'INDIVIDUAL')), (1, ('.png', image('blue', (64, 48)), 'SPREAD'))])
        self.assertEqual(write_book(output, 'epub', pages, row['title'], xml, reading_direction='ltr', cover_path=cover), 2)
        self.assertEqual(validate_epub(output, 2), 2)
        book = inspect_book(output)
        self.assertEqual((book['title'], book['series'], book['number'], book['author'], book['reading_direction']),
                         ('Edited & 漫画', 'Edited Series', '67.5', 'New Writer', 'ltr'))
        self.assertEqual(self.colors(book), [(255, 0, 0), (0, 0, 255)])
        self.assertEqual(ET.fromstring(book['comicinfo']).findtext('MangaAnkaOutputIdentity'), row['output_identity'])
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(archive.infolist()[0].filename, 'mimetype')
            self.assertEqual(archive.infolist()[0].compress_type, zipfile.ZIP_STORED)
            opf = ET.fromstring(archive.read('EPUB/package.opf'))
            ns = {'o': 'http://www.idpf.org/2007/opf'}
            self.assertEqual(opf.find('o:metadata/o:meta[@property="rendition:layout"]', ns).text, 'pre-paginated')
            self.assertEqual(len(opf.findall('o:spine/o:itemref', ns)), 2)
            second = ET.fromstring(archive.read('EPUB/page-00002.xhtml'))
            self.assertEqual(second.find('{http://www.w3.org/1999/xhtml}head/{http://www.w3.org/1999/xhtml}meta').get('content'), 'width=64,height=48')
        # Independently use Calibre's real EPUB metadata reader.
        from calibre.ebooks.metadata.epub import get_metadata
        with output.open('rb') as stream:
            metadata = get_metadata(stream)
        self.assertEqual((metadata.title, metadata.series, metadata.series_index), ('Edited & 漫画', 'Edited Series', 67.5))

    def test_webp_rendered_pages_become_lossless_core_images(self):
        output = self.root/'out.epub'
        write_book(output, 'epub', iter([(0, ('.webp', image('red', fmt='WEBP'), 'INDIVIDUAL'))]))
        with zipfile.ZipFile(output) as archive:
            self.assertIn('EPUB/images/page-00001.png', archive.namelist())
        self.assertEqual(inspect_book(output)['pages'], 1)

    def test_import_rejects_text_composition_or_remote_resources_without_losing_pages(self):
        for body in ('<p>A novel chapter</p>', '<img src="../images/1.png"/><p>caption</p>',
                     '<img src="../images/1.png"/><img src="../images/2.png"/>',
                     '<img src="https://example.invalid/1.png"/>', '<img src="file:///C:/private.png"/>',
                     '<svg xmlns="http://www.w3.org/2000/svg"><polygon points="0,0 1,1"/></svg>',
                     '<script>alert(1)</script><img src="../images/1.png"/>',
                     '<img src="../../../private.png"/>',
                     '<img style="transform:rotate(90deg)" src="../images/1.png"/>'):
            with self.subTest(body=body):
                path = fixture(self.root/'unsupported.epub', bodies={'first': body}, spine=('first',))
                with self.assertRaises(ValueError):
                    inspect_book(path)

    def test_container_safety_and_required_resources(self):
        for extra in ({'META-INF/encryption.xml': b'<encryption/>'},
                      {'mimetype': b'not epub'}, {'OEBPS/content.opf': b'<broken'},
                      {'META-INF/container.xml': b'<!DOCTYPE a [<!ENTITY x "expanded">]><a>&x;</a>'},
                      {'META-INF/container.xml': '<!DOCTYPE a [<!ENTITY x "expanded">]><a>&x;</a>'.encode('utf-16')}):
            with self.subTest(extra=list(extra)):
                with self.assertRaises(ValueError):
                    inspect_book(fixture(self.root/'bad.epub', extra=extra))
        path = self.root/'bad.epub'; path.write_bytes(b'not a zip')
        with self.assertRaises(ValueError):
            inspect_book(path)

    def test_cancel_and_validation_failure_are_atomic_and_close_generator(self):
        output = self.root/'out.epub'; output.write_bytes(b'original')
        state = []
        def pages():
            try:
                yield 0, ('.png', image('red'), 'INDIVIDUAL')
                raise InterruptedError('cancel during render')
            finally:
                state.append('closed')
        with self.assertRaises(InterruptedError):
            write_book(output, 'epub', pages())
        self.assertEqual(output.read_bytes(), b'original')
        self.assertEqual(state, ['closed'])
        self.assertFalse(Path(str(output)+'.part').exists())
        with patch('calibre_plugins.manganana.books.output.epub_export.validate_epub', side_effect=ValueError('validation failed')):
            with self.assertRaises(ValueError):
                write_book(output, 'epub', iter([(0, ('.png', image('red'), 'INDIVIDUAL'))]))
        self.assertEqual(output.read_bytes(), b'original')
        self.assertFalse(Path(str(output)+'.part').exists())

    def test_validation_count_and_inspection_cancellation(self):
        path = fixture(self.root/'input.epub')
        with self.assertRaisesRegex(ValueError, 'expected 3'):
            validate_epub(path, 3)
        def cancel():
            raise InterruptedError('cancel')
        with self.assertRaises(InterruptedError):
            inspect_book(path, cancel)
        with self.assertRaises(InterruptedError):
            with staged_pages(inspect_book(path), cancel):
                pass

    def test_plain_css_and_percent_encoded_local_paths(self):
        path = fixture(self.root/'input.epub', bodies={'first': '<img src="../images/one%20page.png"/>'},
                       spine=('first',), extra={'OEBPS/images/one page.png': image('red')})
        self.assertEqual(inspect_book(path)['pages'], 1)
        self.assertEqual(resolve_member('OEBPS/text/page.xhtml', '../images/a.png#unused'), 'OEBPS/images/a.png')
        for href in ('//evil/a.png', '../../../../../a.png', 'C:/a.png', '../a\\b.png'):
            with self.assertRaises(ValueError):
                resolve_member('OEBPS/a.xhtml', href)

    def test_packaging_contains_both_modules(self):
        from tools.build_plugin import files_to_package
        names = {name for _path, name in files_to_package(Path(__file__).resolve().parents[1])}
        self.assertTrue({'books/imports/epub_import.py', 'books/output/epub_export.py'} <= names)

    def test_local_import_cancellation_token_survives_native_worker_deletion(self):
        from PyQt6 import sip
        from calibre_plugins.manganana.books.imports.import_workers import ImportPreviewWorker
        for cancelled in (False, True):
            worker = ImportPreviewWorker((), {}, 'epub')
            if cancelled:
                worker.cancel()
            sip.delete(worker)
            self.assertEqual(getattr(worker, 'cancelled', False), cancelled)

    def test_pdf_input_can_be_rendered_into_epub_without_losing_pages(self):
        source = self.root/'input.pdf'
        write_book(source, 'pdf', iter(enumerate(('.png', image(color), 'INDIVIDUAL') for color in ('red', 'blue'))), 'PDF input')
        book = inspect_book(source)
        output = self.root/'converted.epub'
        with staged_pages(book) as pages:
            iterator = ((index, (row['ext'], Path(row['local_path']).read_bytes(), 'INDIVIDUAL')) for index, row in enumerate(pages))
            write_book(output, 'epub', iterator, book['title'])
        self.assertEqual(inspect_book(output)['pages'], 2)
        colors = self.colors(inspect_book(output))
        self.assertTrue(colors[0][0] > 245 and colors[1][2] > 245)


if __name__ == '__main__':
    unittest.main()
