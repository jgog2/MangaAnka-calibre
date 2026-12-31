"""Fixed-layout AZW3 output through Calibre's own converter. No Qt widgets or network.

Calibre converts the page images without re-encoding them, but it writes a
reflowable book. The comic/fixed-layout records are therefore added afterwards.
"""
from collections import Counter
import os
from pathlib import Path
import shutil
import struct
import tempfile

from calibre_plugins.manganana.books.output.epub_export import _image, write_epub

FIXED_LAYOUT, BOOK_TYPE, ORIENTATION_LOCK = 122, 123, 124
ORIGINAL_RESOLUTION, ZERO_GUTTER, ZERO_MARGIN = 126, 127, 128
COVER_OFFSET, THUMBNAIL_OFFSET = 201, 202
OPTIONS = dict(margin_left=0.0, margin_right=0.0, margin_top=0.0, margin_bottom=0.0,
               no_inline_toc=True, prefer_metadata_cover=True, chapter='/', chapter_mark='none',
               page_breaks_before='/', remove_paragraph_spacing=False, max_toc_links=0,
               dont_compress=False)


def _canvas(sizes):
    """The usual page size; the largest one when several are equally common."""
    counts = Counter(sizes)
    return max(counts, key=lambda size: (counts[size], size[0] * size[1]))


class _Abort:
    """Polled by Calibre's worker supervisor in this same thread."""
    def __init__(self, check):
        self.check, self.error = check, None

    def is_set(self):
        if self.error is None and self.check:
            try:
                self.check()
            except BaseException as exc:
                self.error = exc
        return self.error is not None


def _convert(source, target, check):
    from calibre.customize.conversion import OptionRecommendation
    from calibre.utils.ipc.simple_worker import WorkerError, fork_job
    abort = _Abort(check)
    options = [(name, value, OptionRecommendation.HIGH) for name, value in OPTIONS.items()]
    try:
        fork_job('calibre.gui2.convert.gui_conversion', 'gui_convert',
                 args=(str(source), str(target), options), timeout=3600, no_output=True, abort=abort)
    except WorkerError as exc:
        if abort.error is not None:
            raise abort.error
        detail = (getattr(exc, 'orig_tb', '') or str(exc)).strip().splitlines()
        raise ValueError('Calibre could not create the AZW3 book: ' + (detail[-1] if detail else 'unknown error')) from exc
    if abort.error is not None:
        raise abort.error
    if not Path(target).is_file():
        raise ValueError('Calibre finished without creating an AZW3 book.')


def _layout(stream):
    """Return (record offsets, record 0, EXTH start, EXTH length, {type: [values]})."""
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(0)
    head = stream.read(78)
    if len(head) != 78 or head[60:68] != b'BOOKMOBI':
        raise ValueError('AZW3 validation failed: not a Kindle book.')
    total = struct.unpack('>H', head[76:78])[0]
    table = stream.read(total * 8)
    if total < 2 or len(table) != total * 8:
        raise ValueError('AZW3 validation failed: incomplete record table.')
    offsets = [struct.unpack_from('>I', table, index * 8)[0] for index in range(total)] + [size]
    if any(a >= b for a, b in zip(offsets, offsets[1:])):
        raise ValueError('AZW3 validation failed: invalid record offsets.')
    stream.seek(offsets[0])
    record = stream.read(offsets[1] - offsets[0])
    if record[16:20] != b'MOBI' or struct.unpack_from('>I', record, 36)[0] != 8:
        raise ValueError('AZW3 validation failed: not a KF8 book.')
    start = 16 + struct.unpack_from('>I', record, 20)[0]
    if record[start:start + 4] != b'EXTH':
        raise ValueError('AZW3 validation failed: missing metadata.')
    length, amount = struct.unpack_from('>II', record, start + 4)
    values, position = {}, start + 12
    for _ in range(amount):
        kind, extent = struct.unpack_from('>II', record, position)
        if extent < 8 or position + extent > len(record):
            raise ValueError('AZW3 validation failed: invalid metadata.')
        values.setdefault(kind, []).append(record[position + 8:position + extent])
        position += extent
    return offsets, record, start, length + (-length % 4), values


def _mark_fixed_layout(source, target, canvas):
    """Copy a KF8 book, adding comic/fixed-layout records to its metadata."""
    extra = {FIXED_LAYOUT: b'true', BOOK_TYPE: b'comic', ORIENTATION_LOCK: b'none',
             ORIGINAL_RESOLUTION: b'%dx%d' % canvas, ZERO_GUTTER: b'true', ZERO_MARGIN: b'true'}
    with open(source, 'rb') as stream:
        offsets, record, start, old, values = _layout(stream)
        rows = [(kind, value) for kind, items in values.items() if kind not in extra for value in items]
        rows += extra.items()
        body = b''.join(struct.pack('>II', kind, len(value) + 8) + value for kind, value in rows)
        block = b'EXTH' + struct.pack('>II', len(body) + 12, len(rows)) + body
        block += b'\0' * (-len(block) % 4)
        shift = len(block) - old
        header = bytearray(record[:start])
        struct.pack_into('>I', header, 84, struct.unpack_from('>I', header, 84)[0] + shift)  # full title
        changed = bytes(header) + block + record[start + old:]
        stream.seek(0)
        prefix = bytearray(stream.read(offsets[0]))
        for index in range(1, len(offsets) - 1):
            struct.pack_into('>I', prefix, 78 + index * 8, offsets[index] + shift)
        with open(target, 'wb') as output:
            output.write(prefix)
            output.write(changed)
            stream.seek(offsets[1])
            shutil.copyfileobj(stream, output, 1024 * 1024)


def write_azw3(path, pages, title, comicinfo, check, metrics, reading_direction='rtl', cover_path=None):
    path = Path(path)
    chosen = []
    with tempfile.TemporaryDirectory(prefix='.kindle-', dir=path.parent, ignore_cleanup_errors=True) as directory:
        folder = Path(directory)
        first = folder / 'first-page'

        def keep_first():
            try:
                for item in pages:
                    if not cover_path and not first.exists():
                        first.write_bytes(_image(item[1][1])[2])
                    yield item
            finally:
                close = getattr(pages, 'close', None)
                if close: close()

        def canvas(sizes):
            chosen.append(_canvas(sizes))
            return chosen[0]

        # A Kindle library needs a cover; without artwork use a copy of page one.
        source, converted = folder / 'book.epub', folder / 'book.azw3'
        count = write_epub(source, keep_first(), title, comicinfo, check, metrics, reading_direction,
                           cover_path or first, shared_canvas=canvas)
        _convert(source, converted, check)
        _mark_fixed_layout(converted, path, chosen[0])
    return count


def validate_azw3(path, expected_pages=None, check=None):
    with open(path, 'rb') as stream:
        offsets, record, _start, _length, values = _layout(stream)
        if values.get(FIXED_LAYOUT) != [b'true'] or not values.get(ORIGINAL_RESOLUTION):
            raise ValueError('AZW3 validation failed: missing fixed-layout settings.')
        first = struct.unpack_from('>I', record, 108)[0]
        covers = {first + struct.unpack('>I', items[0])[0] for kind, items in values.items()
                  if kind in (COVER_OFFSET, THUMBNAIL_OFFSET)}
        count = 0
        for index in range(first, len(offsets) - 1):
            if check:
                check()
            stream.seek(offsets[index])
            magic = stream.read(8)
            if index not in covers and (magic[:3] == b'\xff\xd8\xff' or magic == b'\x89PNG\r\n\x1a\n'):
                count += 1
    if not count or expected_pages is not None and count != expected_pages:
        raise ValueError(f'AZW3 validation failed: expected {expected_pages} pages, found {count}.')
    return count
