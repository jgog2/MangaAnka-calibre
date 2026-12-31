"""Opt-in, chapter-based KaliScans adapter. All listings are age-gated."""
import html
import json
import re
import urllib.parse as urls
import urllib.request as http
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from calibre_plugins.manganana.providers.source_adapter import SourceAdapter
from calibre_plugins.manganana.providers.transport import IMAGE_LIMIT, TEXT_LIMIT, read_response
from calibre_plugins.manganana.version_info import USER_AGENT

BASE = 'https://kaliscans.org'
MEDIA = {'storage.zonatmo.org', 'storage2.zonatmo.org', 'octopusmanga.com'}
SERIES = r'/series/[a-z0-9][a-z0-9-]*'
PAGE_SIZE = 36


class _NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _allowed(url, hosts):
    try:
        parsed = urls.urlsplit(url)
        return parsed.scheme == 'https' and parsed.netloc in hosts and not parsed.fragment
    except ValueError:
        return False


def _text(value):
    return ' '.join(html.unescape(re.sub('<[^>]*>', ' ', value)).split())


class KaliScansSource(SourceAdapter):
    source_id = key = 'kaliscans'
    display_name = 'KaliScans'
    domains = ('kaliscans.org',)
    enabled_by_default = False
    requires_adult_preference = True
    content_languages = ('en',)
    capabilities = frozenset({'search', 'direct_series', 'direct_chapters', 'metadata',
                              'chapters', 'pages', 'binary'})

    def __init__(self, fetch=None, cancel_check=None):
        self.fetch = fetch
        self.check = cancel_check or (lambda: None)
        self._cache = ContextVar('kali_listing', default=None)

    def with_cancel_check(self, cancel_check):
        return type(self)(self.fetch, cancel_check)

    @contextmanager
    def operation_context(self):
        token = self._cache.set({})
        try:
            yield
        finally:
            self._cache.reset(token)

    def _read(self, url, hosts, limit, timeout):
        self.check()
        if not _allowed(url, hosts):
            raise ValueError('KaliScans: unsupported host or URL.')
        if self.fetch:
            return self.fetch(url)
        request = http.Request(url, headers={'User-Agent': USER_AGENT})
        with http.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            return read_response(response, limit, self.check)

    def _html(self, url):
        cache = self._cache.get()
        if cache is not None and url in cache:
            return cache[url]
        text = self._read(url, self.domains, TEXT_LIMIT, 25).decode('utf-8')
        if cache is not None and self.parse_manga_ref(url):
            cache[url] = text
        return text

    def parse_manga_ref(self, value):
        if not isinstance(value, str) or not _allowed(value, self.domains):
            return None
        path = urls.urlsplit(value).path.rstrip('/')
        if re.fullmatch(SERIES, path):
            return BASE + path

    def _series(self, value):
        url = self.parse_manga_ref(value)
        if not url:
            raise ValueError('KaliScans: expected a series URL.')
        return url, self._html(url)

    def search(self, query, offset=0, limit=12, include_adult=False, preferred='en', availability_cache=None):
        rows, total = [], 0
        if include_adult and query.strip() and limit > 0:
            page, start = divmod(offset, PAGE_SIZE)
            params = urls.urlencode({'q': query.strip(), 'page': page + 1})
            text = self._html(BASE + '/search?' + params)
            count = re.search(r'<h2>([\d,]+) results? for ', text, re.I)
            cards = re.findall(r'<script id="json-data" type="application/json">(.*?)</script>', text, re.S)
            total = int(count[1].replace(',', '')) if count else offset + len(cards)
            for payload in cards[start:start + limit]:
                self.check()
                item = json.loads(payload)
                url = self.parse_manga_ref(urls.urljoin(BASE, item.get('url') or ''))
                title = item.get('title') or item.get('name')
                if not url or not title:
                    continue
                cover = item.get('cover') or ''
                rows.append(dict(id=url, url=url, title=title, full_title=title, adult=True,
                                 author=', '.join(item.get('author_names') or []), alternate_titles=[],
                                 available_languages=['en'], cover_url=cover if _allowed(cover, MEDIA) else '',
                                 score=1000 if query.casefold() == title.casefold() else 400,
                                 badge='', year=None))
        next_offset = offset + len(rows)
        return dict(query=query, rows=rows, offset=offset, limit=limit, next_offset=next_offset,
                    total=total, has_more=bool(rows) and next_offset < total, fetched_count=len(rows),
                    filtered_doujinshi=0, filtered_empty=0)

    def get_manga(self, value, preferred='en'):
        url, text = self._series(value)
        title = re.search(r'<h1[^>]*>(.*?)</h1>', text, re.S)
        if not title or not _text(title[1]):
            raise ValueError('KaliScans: series title unavailable.')
        covers = re.findall(r'<img [^>]*data-src="([^"]+)"', text[:title.start()])
        cover = html.unescape(covers[-1]) if covers else ''
        author = re.search(r'Authors?\s*:</strong>\s*<span>(.*?)</span>', text[title.end():], re.S)
        name = _text(title[1])
        return dict(uuid=url, source_url=url, title=name, author=_text(author[1]) if author else '',
                    titles=[dict(title=name, language='en', primary=True)], alternate_titles=[],
                    available_languages=['en'], original_language='', adult=True, year=None,
                    main_cover_url=cover if _allowed(cover, MEDIA) else '')

    @SourceAdapter.capture_chapter_inventory
    def get_chapters(self, value, language, start_volume=None, end_volume=None):
        if language != 'en' or start_volume is not None or end_volume is not None:
            return []
        url, text = self._series(value)
        pattern = r'href="(' + re.escape(urls.urlsplit(url).path) + r'/\d+(?:-\d+)?)"'
        found = {}
        for path in re.findall(pattern, text):
            self.check()
            number = path.rsplit('/', 1)[1].replace('-', '.')
            found[path] = dict(id=BASE + path, chapter=number, title='', volume=None, pages=None)
        if not found:
            raise ValueError('KaliScans: chapter list unavailable.')
        return sorted(found.values(), key=lambda row: Decimal(row['chapter']))

    def get_download_plan(self, value, language, start_volume=None, end_volume=None):
        rows = self.get_chapters(value, language, start_volume, end_volume)
        return dict(volumes=[], pages_by_volume={}, chapters_by_volume={}, bonus_pages=0,
                    bonus_chapters=len(rows), aggregate_error='', feed_error='')

    def get_volume_covers(self, value):
        return {}

    def get_page_manifest(self, chapter_id, retry_callback=None):
        if not re.fullmatch(re.escape(BASE) + SERIES + r'/\d+(?:-\d+)?', chapter_id):
            raise ValueError('KaliScans: invalid chapter URL.')
        text = self._html(chapter_id)
        pages = []
        for tag in re.findall(r'<img\b[^>]*>', text, re.I):
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
            index = re.search(r' - Page (\d+)$', attrs.get('alt', ''))
            if not index:
                continue
            url = html.unescape(attrs.get('src', ''))
            if int(index[1]) != len(pages) + 1 or not _allowed(url, MEDIA) or url in pages:
                raise ValueError('KaliScans: invalid page host, repeated page or gap in reader order.')
            pages.append(url)
        if not pages:
            raise ValueError('KaliScans: no readable pages.')
        return dict(full=pages, data_saver=[])

    @staticmethod
    def page_extension(blob):
        # Some CDNs send WebP as JPEG and JPEG as PNG.
        if blob.startswith(bytes.fromhex('ffd8ff')):
            return '.jpg'
        if blob.startswith(bytes.fromhex('89504e470d0a1a0a')):
            return '.png'
        if blob[:4] == b'RIFF' and blob[8:12] == b'WEBP':
            return '.webp'
        raise ValueError('KaliScans: unsupported page image.')

    def fetch_binary(self, url, **kwargs):
        return self._read(url, MEDIA, IMAGE_LIMIT, kwargs.get('timeout', 45))

    def fetch_preview_page(self, saver_url, full_url, page_number, log=None, check_cancel=None):
        source = self.with_cancel_check(check_cancel) if check_cancel else self
        return source.fetch_binary(full_url), True
