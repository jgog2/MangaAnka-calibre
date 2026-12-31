"""Read image-based EPUBs in spine order without extracting arbitrary paths.

Manga pages must be a raster image, or a single-image XHTML/SVG wrapper.
Text and composed pages need a renderer; refusing them avoids lossy imports.
"""
from pathlib import PurePosixPath
import posixpath
import re
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile

XML_LIMIT = 4 * 1024 * 1024
IMAGE_LIMIT = 256 * 1024 * 1024
RASTER_TYPES = frozenset(('image/jpeg', 'image/png', 'image/gif', 'image/webp'))
NS = {'opf': 'http://www.idpf.org/2007/opf', 'dc': 'http://purl.org/dc/elements/1.1/'}


def _check(check):
    if check:
        check()


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def resolve_member(base, href):
    """Resolve an EPUB URL inside its ZIP, never on the host filesystem."""
    url = urlsplit(href)
    path = unquote(url.path)
    if url.scheme or url.netloc or url.query or not path or '\\' in path or '\x00' in path or path.startswith('/'):
        raise ValueError('EPUB contains an unsafe or external resource reference.')
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(base), path))
    if resolved in ('.', '..') or resolved.startswith('../') or ':' in resolved:
        raise ValueError('EPUB resource reference escapes the book container.')
    return resolved


def read_xml(archive, name, check=None):
    _check(check)
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise ValueError(f'EPUB is missing a required resource: {name}') from exc
    if info.file_size > XML_LIMIT or info.flag_bits & 1:
        raise ValueError('EPUB XML resource is oversized or encrypted.')
    data = archive.read(info)
    declarations = data.replace(b'\x00', b'').upper()
    if b'<!DOCTYPE' in declarations or b'<!ENTITY' in declarations:
        # EPUB 2 XHTML often has an ordinary external DOCTYPE. Remove only that
        # declaration; never allow internal subsets, entities or external I/O.
        data = re.sub(br'<!DOCTYPE\s+[^\[>]+>', b'', data, flags=re.I)
        declarations = data.replace(b'\x00', b'').upper()
        if b'<!DOCTYPE' in declarations or b'<!ENTITY' in declarations:
            raise ValueError('EPUB XML entity declarations are not supported.')
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f'EPUB contains unreadable XML: {name}') from exc
    _check(check)
    return root


def _raster(archive, name):
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise ValueError(f'EPUB page image is missing: {name}') from exc
    if info.is_dir() or info.flag_bits & 1 or info.file_size > IMAGE_LIMIT:
        raise ValueError('EPUB page image is encrypted or too large to process safely.')
    if PurePosixPath(name).suffix.lower() not in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
        raise ValueError('EPUB page is not a supported raster manga image.')
    return info.header_offset


def _page_image(archive, name, media_type, check):
    if media_type in RASTER_TYPES:
        return _raster(archive, name)
    if media_type not in ('application/xhtml+xml', 'image/svg+xml'):
        raise ValueError(f'EPUB reading page has an unsupported media type: {media_type}')
    root = read_xml(archive, name, check)
    body = next((node for node in root.iter() if _local(node.tag) == 'body'), root)
    images = []
    for node in body.iter():
        tag = _local(node.tag)
        if node.tag.startswith('{http://www.w3.org/2000/svg}') and tag not in ('svg', 'g', 'image', 'title', 'desc'):
            raise ValueError('EPUB contains vector artwork that requires page rendering.')
        if tag in ('script', 'iframe', 'object', 'video', 'audio', 'canvas', 'foreignObject',
                   'text', 'path', 'rect', 'circle', 'use', 'clipPath', 'mask'):
            raise ValueError('EPUB contains composed or interactive pages; only image-based manga EPUBs are supported.')
        if node.get('transform') or node.get('clip-path') or node.get('mask'):
            raise ValueError('EPUB contains transformed images that cannot be imported without changing the layout.')
        if tag not in ('title', 'desc', 'style') and (node.text or '').strip():
            raise ValueError('EPUB contains text pages; only image-based manga EPUBs are supported.')
        if (node.tail or '').strip():
            raise ValueError('EPUB contains text alongside its images; import would lose that content.')
        if tag in ('img', 'image'):
            href = node.get('src') if tag == 'img' else (node.get('href') or node.get('{http://www.w3.org/1999/xlink}href'))
            if not href:
                raise ValueError('EPUB page has an image without a local source.')
            images.append(_raster(archive, resolve_member(name, href)))
    # Background art, cropping and visual CSS would require a page renderer.
    styles = [node.text or '' for node in root.iter() if _local(node.tag) == 'style']
    styles.extend(node.get('style', '') for node in root.iter())
    for node in root.iter():
        if _local(node.tag) == 'link' and 'stylesheet' in node.get('rel', '').split():
            css_name = resolve_member(name, node.get('href', ''))
            info = archive.getinfo(css_name)
            if info.file_size > XML_LIMIT:
                raise ValueError('EPUB stylesheet is too large.')
            styles.append(archive.read(info).decode('utf-8', 'replace'))
    if any(re.search(r'url\s*\(|@import|\b(?:transform|clip|clip-path|mask)\s*:', style, re.I) for style in styles):
        raise ValueError('EPUB uses composed page styling; only plain full-page manga images are supported.')
    if len(images) != 1:
        raise ValueError('EPUB reading pages must each contain one full-page manga image.')
    return images[0]


def inspect_epub(path, check=None):
    """Return page offsets plus OPF metadata; auxiliary cover art is not a page."""
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError('EPUB has ambiguous duplicate ZIP entries.')
            if 'META-INF/encryption.xml' in names or any(i.flag_bits & 1 for i in archive.infolist()):
                raise ValueError('Encrypted/DRM-protected EPUBs are not supported.')
            if archive.getinfo('mimetype').file_size != 20 or archive.read('mimetype') != b'application/epub+zip':
                raise ValueError('File is not an EPUB container.')
            container = read_xml(archive, 'META-INF/container.xml', check)
            rootfile = next((n for n in container.iter() if _local(n.tag) == 'rootfile'
                             and n.get('media-type') == 'application/oebps-package+xml'), None)
            if rootfile is None:
                raise ValueError('EPUB has no package document.')
            opf_name = resolve_member('', rootfile.get('full-path', ''))
            opf = read_xml(archive, opf_name, check)
            manifest = {}
            for item in opf.findall('opf:manifest/opf:item', NS):
                identity = item.get('id')
                if not identity or identity in manifest:
                    raise ValueError('EPUB manifest has missing or duplicate identities.')
                manifest[identity] = dict(path=resolve_member(opf_name, item.get('href', '')),
                    media=item.get('media-type', ''), properties=item.get('properties', '').split())
            spine = opf.find('opf:spine', NS)
            if spine is None:
                raise ValueError('EPUB has no reading order.')
            members = []
            for item in spine:
                _check(check)
                record = manifest.get(item.get('idref'))
                if record is None:
                    raise ValueError('EPUB reading order references a missing manifest item.')
                if 'nav' not in record['properties']:
                    members.append(_page_image(archive, record['path'], record['media'], check))
            if not members:
                raise ValueError('EPUB contains no supported manga pages.')
            meta = opf.find('opf:metadata', NS)
            result = dict(members=tuple(members), pages=len(members), cover_index=0,
                          reading_direction=spine.get('page-progression-direction', 'default'))
            if meta is not None:
                for field, tag in (('title', 'title'), ('author', 'creator'), ('language', 'language')):
                    values = [n.text.strip() for n in meta.findall('dc:' + tag, NS) if n.text and n.text.strip()]
                    if values:
                        result[field] = ', '.join(values) if field == 'author' else values[0]
                metas = meta.findall('opf:meta', NS)
                for field, key in (('series', 'calibre:series'), ('number', 'calibre:series_index')):
                    value = next((n.get('content') for n in metas if n.get('name') == key), None)
                    if value:
                        result[field] = value
                collection = next((n for n in metas if n.get('property') == 'belongs-to-collection'), None)
                if collection is not None and not result.get('series'):
                    result['series'] = collection.text or ''
                    result['number'] = next((n.text for n in metas if n.get('property') == 'group-position'
                        and n.get('refines') == '#' + (collection.get('id') or '')), '')
                cover_id = next((n.get('content') for n in metas if n.get('name') == 'cover'), None)
                cover = next((v for k, v in manifest.items() if 'cover-image' in v['properties'] or k == cover_id), None)
                if cover and cover['media'] in RASTER_TYPES:
                    result['cover_member'] = _raster(archive, cover['path'])
                    if result['cover_member'] in members:
                        result['cover_index'] = members.index(result['cover_member'])
            comic = next((v for v in manifest.values() if PurePosixPath(v['path']).name == 'ComicInfo.xml'), None)
            if comic:
                # Only our optional small XML sidecar is retained, never executed.
                root = read_xml(archive, comic['path'], check)
                if root.tag == 'ComicInfo':
                    result['comicinfo'] = ET.tostring(root, encoding='utf-8')
            _check(check)
            return result
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError('Unreadable or incomplete EPUB container.') from exc
