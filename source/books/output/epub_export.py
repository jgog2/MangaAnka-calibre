"""Streaming fixed-layout EPUB 3 writer for the shared rendered-page pipeline."""
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from time import perf_counter
import uuid
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

OPF = 'http://www.idpf.org/2007/opf'
DC = 'http://purl.org/dc/elements/1.1/'
XHTML = 'http://www.w3.org/1999/xhtml'
EPUB = 'http://www.idpf.org/2007/ops'


def _xml(root):
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _image(blob):
    with Image.open(BytesIO(blob)) as image:
        image.load()
        if getattr(image, 'n_frames', 1) != 1:
            raise ValueError('Animated images cannot be exported as fixed manga pages.')
        size = image.size
        if image.format == 'JPEG':
            return '.jpg', 'image/jpeg', blob, size
        if image.format == 'PNG':
            return '.png', 'image/png', blob, size
        # WebP is not a core EPUB image type; retain pixels as a lossless PNG.
        out = BytesIO()
        image.save(out, 'PNG')
        return '.png', 'image/png', out.getvalue(), size


def write_epub(path, pages, title, comicinfo, check, metrics, reading_direction='rtl', cover_path=None):
    info = ET.fromstring(comicinfo) if comicinfo else ET.Element('ComicInfo')
    package = ET.Element('package', xmlns=OPF, version='3.0', **{'unique-identifier': 'book-id',
        'prefix': 'rendition: http://www.idpf.org/vocab/rendition/#'})
    metadata = ET.SubElement(package, 'metadata', {'xmlns:dc': DC})
    identity = info.findtext('MangaAnkaOutputIdentity')
    book_id = uuid.uuid5(uuid.NAMESPACE_URL, identity) if identity else uuid.uuid4()
    ET.SubElement(metadata, 'dc:identifier', id='book-id').text = 'urn:uuid:' + str(book_id)
    ET.SubElement(metadata, 'dc:title').text = title or info.findtext('Title') or 'Untitled'
    ET.SubElement(metadata, 'dc:language').text = info.findtext('LanguageISO') or 'und'
    for tag, source in (('dc:creator', 'Writer'), ('dc:description', 'Summary'), ('dc:source', 'Web')):
        if info.findtext(source):
            ET.SubElement(metadata, tag).text = info.findtext(source)
    ET.SubElement(metadata, 'meta', property='dcterms:modified').text = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    for prop, value in (('layout', 'pre-paginated'), ('orientation', 'auto'), ('spread', 'none')):
        ET.SubElement(metadata, 'meta', property='rendition:' + prop).text = value
    if info.findtext('Series'):
        ET.SubElement(metadata, 'meta', name='calibre:series', content=info.findtext('Series'))
        ET.SubElement(metadata, 'meta', property='belongs-to-collection', id='series').text = info.findtext('Series')
        ET.SubElement(metadata, 'meta', refines='#series', property='collection-type').text = 'series'
        if info.findtext('Number'):
            ET.SubElement(metadata, 'meta', name='calibre:series_index', content=info.findtext('Number'))
            ET.SubElement(metadata, 'meta', refines='#series', property='group-position').text = info.findtext('Number')
    manifest = ET.SubElement(package, 'manifest')
    spine = ET.SubElement(package, 'spine', {'page-progression-direction': reading_direction if reading_direction in ('rtl', 'ltr') else 'default'})
    nav = ET.Element('html', xmlns=XHTML, **{'xmlns:epub': EPUB})
    head = ET.SubElement(nav, 'head')
    ET.SubElement(head, 'title').text = 'Contents'
    navigation = ET.SubElement(ET.SubElement(nav, 'body'), 'nav', {'epub:type': 'toc', 'id': 'toc'})
    ET.SubElement(navigation, 'h1').text = 'Contents'
    entries = ET.SubElement(navigation, 'ol')
    count = 0
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('mimetype', b'application/epub+zip', compress_type=zipfile.ZIP_STORED)
        container = ET.Element('container', version='1.0', xmlns='urn:oasis:names:tc:opendocument:xmlns:container')
        ET.SubElement(ET.SubElement(container, 'rootfiles'), 'rootfile', {
            'full-path': 'EPUB/package.opf', 'media-type': 'application/oebps-package+xml'})
        archive.writestr('META-INF/container.xml', _xml(container))
        for _index, (_ext, blob, _kind) in pages:
            if check:
                check()
            started = perf_counter()
            ext, media, blob, (width, height) = _image(blob)
            count += 1
            name = f'page-{count:05d}'
            archive.writestr('EPUB/images/' + name + ext, blob, compress_type=zipfile.ZIP_STORED)
            doc = ET.Element('html', xmlns=XHTML)
            doc_head = ET.SubElement(doc, 'head')
            ET.SubElement(doc_head, 'title').text = f'Page {count}'
            ET.SubElement(doc_head, 'meta', name='viewport', content=f'width={width},height={height}')
            ET.SubElement(doc_head, 'style').text = 'html,body{margin:0;padding:0;width:100%;height:100%}img{display:block;width:100%;height:100%;object-fit:contain}'
            ET.SubElement(ET.SubElement(doc, 'body'), 'img', src=f'images/{name}{ext}', alt=f'Page {count}')
            archive.writestr('EPUB/' + name + '.xhtml', _xml(doc))
            ET.SubElement(manifest, 'item', id=name, href=name + '.xhtml', **{'media-type': 'application/xhtml+xml'})
            ET.SubElement(manifest, 'item', id=name + '-image', href='images/' + name + ext, **{'media-type': media})
            ET.SubElement(spine, 'itemref', idref=name)
            ET.SubElement(ET.SubElement(entries, 'li'), 'a', href=name + '.xhtml').text = f'Page {count}'
            metrics['write_seconds'] += perf_counter() - started
        if not count:
            raise ValueError('Cannot export a book with no pages.')
        if check:
            check()
        started = perf_counter()
        if cover_path:
            ext, media, blob, _size = _image(Path(cover_path).read_bytes())
            archive.writestr('EPUB/images/cover' + ext, blob, compress_type=zipfile.ZIP_STORED)
            ET.SubElement(manifest, 'item', id='cover-image', href='images/cover' + ext,
                          **{'media-type': media, 'properties': 'cover-image'})
            ET.SubElement(metadata, 'meta', name='cover', content='cover-image')
        if comicinfo:
            archive.writestr('EPUB/ComicInfo.xml', comicinfo)
            ET.SubElement(manifest, 'item', id='comicinfo', href='ComicInfo.xml', **{'media-type': 'application/xml'})
        ET.SubElement(manifest, 'item', id='nav', href='nav.xhtml', properties='nav', **{'media-type': 'application/xhtml+xml'})
        archive.writestr('EPUB/nav.xhtml', _xml(nav))
        archive.writestr('EPUB/package.opf', _xml(package))
        metrics['write_seconds'] += perf_counter() - started
    return count


def validate_epub(path, expected_pages=None, check=None):
    from calibre_plugins.manganana.books.imports.epub_import import inspect_epub
    book = inspect_epub(path, check)
    with zipfile.ZipFile(path) as archive:
        first = archive.infolist()[0]
        if first.filename != 'mimetype' or first.compress_type != zipfile.ZIP_STORED or first.extra:
            raise ValueError('EPUB validation failed: invalid mimetype entry.')
        # Cancellable CRC verification without holding the whole archive in RAM.
        for info in archive.infolist():
            if check:
                check()
            with archive.open(info) as stream:
                while stream.read(1024 * 1024):
                    if check:
                        check()
    if expected_pages is not None and book['pages'] != expected_pages:
        raise ValueError(f'EPUB validation failed: expected {expected_pages} pages, found {book["pages"]}.')
    return book['pages']
