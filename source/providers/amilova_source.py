"""Amilova editions. Reader HTML, not the shared illustration, identifies a page."""
import html
import io
import re
import unicodedata
import urllib.error
import urllib.parse as urls
import urllib.request as http
from contextlib import contextmanager
from contextvars import ContextVar

from calibre_plugins.manganana.providers.source_adapter import SourceAdapter
from calibre_plugins.manganana.providers.transport import IMAGE_LIMIT, TEXT_LIMIT, read_response, cooperative_wait
from calibre_plugins.manganana.version_info import USER_AGENT

BASE = 'https://www.amilova.com'
CATALOG = BASE + '/en/comics-manga/'
SLUG = r'(?:[a-zA-Z0-9_-]|%[a-fA-F0-9]{2})+'
SERIES = r'\d+/' + SLUG + r'\.html'
READER = re.escape(CATALOG) + r'\d+/' + SLUG + r'/(?:chapter-\d+/page|chapitre-\d+/page|kapitel-\d+/seite|capítulo-\d+/página)-\d+\.html'
LABELS = {'fr': ('chapitre', 'page'), 'en': ('chapter', 'page'),
          'es': ('capítulo', 'página'), 'de': ('kapitel', 'seite')}
COVER = r'https://images\.amilova\.com/front/\d+/\d+x\d+\.jpg'


class _NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _text(value):
    return ' '.join(html.unescape(re.sub('<[^>]*>', '', value)).split())


def _selector(url, language, number):
    return f'{url}?mode=change_thumbs&thumb_lg={language}&thumb_num_chapter={number}'


class _Unavailable(ValueError):
    """A title with no public edition for this adapter."""


def _canonical_reader(url, target):
    """Allow a single spelling correction, never another host, edition or page."""
    if not target or re.search('%(?:2e|2f|5c)', target, re.I):
        return False
    path, _, query = target.partition('?')
    if query and query != 'a=3':
        return False
    if not re.fullmatch(READER, urls.unquote(path), re.UNICODE) and not re.fullmatch(
            READER.replace(SLUG, r'[\w-]+'), urls.unquote(path)):
        return False
    def fold(value):
        return ''.join(c for c in unicodedata.normalize('NFD', urls.unquote(value))
                       if not unicodedata.combining(c))
    return fold(url) == fold(path)


class AmilovaSource(SourceAdapter):
    source_id = key = 'amilova'
    display_name = 'Amilova'
    domains = ('www.amilova.com', 'amilova.com')
    enabled_by_default = False
    capabilities = frozenset({'search', 'direct_series', 'direct_chapters', 'metadata',
                              'chapters', 'pages', 'binary'})

    def __init__(self, fetch=None, cancel_check=None):
        self.fetch = fetch
        self.check = cancel_check or (lambda: None)
        self.cache = ContextVar('amilova_listing', default=None)

    def with_cancel_check(self, cancel_check):
        return type(self)(self.fetch, cancel_check)

    @contextmanager
    def operation_context(self):
        token = self.cache.set({})
        try:
            yield
        finally:
            self.cache.reset(token)

    def _read(self, url, limit=TEXT_LIMIT):
        self.check()
        if self.fetch:
            return self.fetch(url)
        request = http.Request(url, headers={'User-Agent': USER_AGENT})
        with http.build_opener(_NoRedirect).open(request, timeout=30) as response:
            return read_response(response, limit, self.check)

    def _listing(self, url):
        cache = self.cache.get()
        if cache is not None and url in cache:
            return cache[url]
        text = self._read(url).decode('utf8')
        if cache is not None:
            cache[url] = text
        return text

    def parse_manga_ref(self, value):
        if isinstance(value, str):
            match = re.fullmatch(r'https://(?:www\.)?amilova\.com/(?:fr/BD-manga|(?:en|es|de)/comics-manga)/('
                                 + SERIES + r')', value)
            if match and not re.search('%(?:2e|2f|5c)', value, re.I):
                return CATALOG + match[1]

    def search(self, query, offset=0, limit=12, include_adult=False, preferred='en', availability_cache=None):
        hits = {}
        if query.strip() and limit > 0:
            text = self._listing(BASE + '/en/search.html?' + urls.urlencode({'search': query.strip()}))
            for link, label in re.findall(r'<li><a href="([^"]+)">(.*?)</a>', text, re.S):
                url = self.parse_manga_ref(link)
                if url and _text(label):
                    hits[url] = _text(label)
        rows = []
        # Search cards omit warning gates and translation coverage. Inspect only
        # a small page of candidates, prioritising exact matches.
        ranked = sorted(hits, key=lambda url: hits[url].casefold() != query.strip().casefold())
        batch = ranked[offset:offset+min(limit, 6)]
        for url in batch:
            self.check()
            try:
                md = self.get_manga(url)
            except (_Unavailable, urllib.error.HTTPError):
                continue
            name = md['title']
            rows.append(dict(id=url, url=url, title=name, full_title=name, alternate_titles=[],
                             author=md['author'], badge='', year=None, cover_url=md['main_cover_url'],
                             available_languages=md['available_languages'],
                             score=1000 if name.casefold() == query.strip().casefold() else 400))
        end = offset + len(batch)
        return dict(query=query, rows=rows, offset=offset, limit=limit, next_offset=end,
                    total=len(hits), has_more=end < len(hits), fetched_count=len(batch),
                    filtered_doujinshi=0, filtered_empty=len(batch)-len(rows))

    def get_manga(self, value, preferred='en'):
        url = self.parse_manga_ref(value)
        if not url:
            raise ValueError('Amilova: expected a series URL.')
        text = self._listing(url)
        if 'class="warning_title"' in text:
            raise _Unavailable('Amilova: this title requires confirmation on the website.')
        title = re.search(r'<h3 itemprop="name">(.*?)</h3>', text, re.S)
        if not title or not _text(title[1]):
            raise ValueError('Amilova: series title unavailable.')
        name = _text(title[1])
        authors = re.findall(r'itemprop="author"><a [^>]*><span [^>]*itemprop="name">([^<]+)', text)
        cover = re.search(r'<meta property="og:image" content="(' + COVER + ')"', text)
        languages = set(re.findall(r"""changeThumbs\('([a-z]+)',1\);"\s*>[^<]+\(\d+ p\.\)""", text))
        if not languages.intersection(LABELS):
            raise _Unavailable('Amilova: no supported translations listed.')
        return dict(uuid=url, source_url=url, title=name, author=', '.join(dict.fromkeys(map(_text, authors))),
                    titles=[dict(title=name, language='en', primary=True)], alternate_titles=[],
                    available_languages=sorted(languages.intersection(LABELS)), original_language='',
                    year=None, main_cover_url=cover[1] if cover else '')

    @SourceAdapter.capture_chapter_inventory
    def get_chapters(self, value, language, start_volume=None, end_volume=None):
        if language not in LABELS or start_volume is not None or end_volume is not None:
            return []
        url = self.parse_manga_ref(value)
        if language not in self.get_manga(url)['available_languages']:
            return []
        fragment = self._listing(_selector(url, language, 1))
        menu = re.search(r'id="selectch"[^>]*>(.*?)</div>', fragment, re.S)
        numbers = re.findall(r"changeThumbs\('" + language + r"',(\d+)\)", menu[1]) if menu else []
        if not numbers:
            raise ValueError('Amilova: missing chapter menu.')
        return [dict(id=_selector(url, language, n), chapter=n, title='', volume=None, pages=None,
                     language=language) for n in sorted(set(numbers), key=int)]

    def get_download_plan(self, value, language, start_volume=None, end_volume=None):
        rows = self.get_chapters(value, language, start_volume, end_volume)
        return dict(volumes=[], pages_by_volume={}, chapters_by_volume={}, bonus_pages=0,
                    bonus_chapters=len(rows), aggregate_error='', feed_error='')

    def get_volume_covers(self, value):
        return {}

    def get_page_manifest(self, chapter_id, retry_callback=None):
        url = self.parse_manga_ref(chapter_id.split('?')[0])
        match = re.search(r'&thumb_lg=([a-z]+)&thumb_num_chapter=(\d+)$', chapter_id)
        if not url or not match or match[1] not in LABELS or chapter_id != _selector(url, *match.groups()):
            raise ValueError('Amilova: invalid chapter.')
        fragment = self._listing(chapter_id)
        ch, pg = LABELS[match[1]]
        slug = url.rsplit('/', 1)[1][:-5]
        links = dict.fromkeys(re.findall(r'href="(https://www\.amilova\.com/[^"]+)"', fragment))
        if 'id="thumbnails_nav"' not in fragment or not links:
            raise ValueError('Amilova: missing pages.')
        pages = []
        for n, link in enumerate(links, 1):
            if (not re.fullmatch(READER, link) or not link.endswith(f'/{slug}/{ch}-{match[2]}/{pg}-{n}.html')
                    or (pages and link.split('/')[5] != pages[0].split('/')[5])):
                raise ValueError('Amilova: page sequence or translation changed.')
            pages.append(urls.quote(link, safe=':/%'))
        return dict(full=pages, data_saver=[])

    def fetch_binary(self, url, **kwargs):
        if re.fullmatch(COVER, url):
            return self._read(url, IMAGE_LIMIT)
        if (not re.fullmatch(READER, urls.unquote(url)) or not url.startswith(CATALOG)
                or re.search('%(?:2e|2f|5c)', url, re.I)):
            raise ValueError('Amilova: invalid page.')
        if not self.fetch:
            cooperative_wait(.2, self.check)
        try:
            reader = self._read(url).decode('utf8')
        except urllib.error.HTTPError as error:
            target = error.headers.get('Location')
            if error.code != 301 or not _canonical_reader(url, target):
                raise
            error.close()
            reader = self._read(target).decode('utf8')
        return _render(reader, lambda src: self._read(src, IMAGE_LIMIT), self.check)

    def fetch_preview_page(self, saver_url, full_url, page_number, log=None, check_cancel=None):
        source = self.with_cancel_check(check_cancel) if check_cancel else self
        return source.fetch_binary(full_url), True

    @staticmethod
    def page_extension(blob):
        return '.png'


def lettering(draw, text, box, size, color):
    x, y, w, h = box
    from PIL import ImageFont
    if len(text) > 1500:
        raise ValueError('Amilova: oversized text box.')
    for px in range(min(96, max(8, size)), 7, -1):
        for face in ('arial.ttf', 'DejaVuSans.ttf', '/System/Library/Fonts/Supplemental/Arial.ttf'):
            try:
                font = ImageFont.truetype(face, px)
                break
            except OSError:
                continue
        else:
            font = ImageFont.load_default(size=px)
        lines = []
        for paragraph in text.split('\n'):
            line = ''
            for word in paragraph.split():
                trial = (line + ' ' + word).strip()
                if line and draw.textlength(trial, font=font) > w:
                    lines.append(line)
                    line = word
                else:
                    line = trial
            lines.append(line)
        value = '\n'.join(lines)
        opts = dict(font=font, align='center', spacing=1)
        l, t, r, b = draw.multiline_textbbox((0, 0), value, **opts)
        if r-l <= w and b-t <= h:
            draw.multiline_text((x+(w-r-l)/2, y+(h-b-t)/2), value, fill=color, **opts)
            return
    raise ValueError('Text does not fit')


def _render(reader, fetch, check):
    from PIL import Image, ImageDraw
    wrap = re.search(r'<div class="image_wrapper [^>]*width:(\d+)px; height:(\d+)px;[^>]*>(.*?)</div>', reader, re.S)
    if not wrap:
        raise ValueError('Missing reader')
    body = wrap[3]
    image = re.search(r'<img class="image" src="([^"]+)"', body)
    if not image:
        raise ValueError('Amilova: missing artwork.')
    src = image[1]
    if not re.fullmatch(r'https://www\.amilova\.com/images/\d+/[\w-]+\.(?:jpg|jpeg|png|webp)', src):
        raise ValueError('Amilova: unexpected artwork URL.')
    img = Image.open(io.BytesIO(fetch(src)))
    if img.width * img.height > 24000000:
        raise ValueError('Amilova: oversized image.')
    img = img.convert('RGB')
    width, height = map(int, wrap.groups()[:2])
    if img.width != width or not 0 <= img.height - height <= 40:
        raise ValueError('Amilova: unexpected artwork dimensions.')

    draw = ImageDraw.Draw(img)
    bubbles = re.findall(r'<table [^>]*style="([^"]+)"[^>]*>\s*<tr><td>(.*?)</td></tr></table>', body, re.S)
    if body.count('<table') != len(bubbles):
        raise ValueError('Unknown overlay format')
    bubbles = [(style, raw) for style, raw in bubbles if html.unescape(re.sub(r'<br\s*/?>', '', raw)).strip()]
    for style, raw in bubbles:
        check()
        css = dict(rule.strip().split(':', 1) for rule in style.split(';') if rule.strip())
        box = [int(css[k].strip().removesuffix('px')) for k in ('left','top','width','height')]
        x, y, w, h = box
        box = [max(0,x), max(0,y), min(width,x+w)-max(0,x), min(height,y+h)-max(0,y)]
        if min(box[2:]) <= 0:
            if raw.strip() == '.':  # off-canvas placeholder on Spanish p.30
                continue
            raise ValueError('Amilova: dialogue outside the artwork.')
        text = re.sub(r'<br\s*/?>', '\n', raw).strip()
        if '<' in text or not text:
            raise ValueError('Unsupported formatting')
        lettering(draw, html.unescape(text), box, round(float(css['font-size'].rstrip('%'))*.14), css['color'].strip())
    output = io.BytesIO()
    img.save(output, 'PNG')
    return output.getvalue()
