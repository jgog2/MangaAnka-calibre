"""Known chapters and new-chapter notices for bookmarks. No Qt or network.

The first successful check of a bookmark only records what already exists.
Seen chapters are never forgotten, so a partial or empty response cannot make
old chapters look new later.
"""
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading

SCHEMA_VERSION = 1
MAX_BYTES = 32 * 1024 * 1024
MAX_NOTICES = 200
MAX_LISTED = 100
CHECK_INTERVAL = 6 * 3600
RETRY_INTERVAL = 3600


def _digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:12]


def _number(value):
    text = ' '.join(str(value if value is not None else '').split()).casefold()
    try:
        number = Decimal(text)
        if number.is_finite():
            return format(number.normalize(), 'f')
    except InvalidOperation:
        pass
    return text


def _facts(row):
    kind = str(row.get('_unit_kind') or 'chapter')
    number = _number(row.get('chapter'))
    volume = row.get('volume')
    return (str(row.get('id') or ''), f'{kind}:{number}' if number else '',
            _number(volume) if volume not in (None, '') else '')


def _tokens(row):
    identity, number, volume = _facts(row)
    tokens = set()
    if identity:
        tokens.add('i' + _digest(identity))
    if number:
        tokens.add('n' + _digest(number))
        tokens.add('v' + _digest(volume + '/' + number))
    return tokens


def _restarting(rows):
    """Whether numbering starts over in each volume, so a number is not unique."""
    volumes = {}
    for row in rows:
        _identity, number, volume = _facts(row)
        if number and volume:
            volumes.setdefault(number, set()).add(volume)
    return any(len(found) > 1 for found in volumes.values())


def new_chapters(rows, seen):
    """Rows that are not another release or a relabelled copy of a known chapter."""
    restarting = _restarting(rows)
    found, added = [], set()
    for row in rows:
        identity, number, volume = _facts(row)
        if not identity and not number or 'i' + _digest(identity) in seen:
            continue
        if number:
            exact = 'v' + _digest(volume + '/' + number)
            loose = 'v' + _digest('/' + number)
            if restarting and volume:
                known = exact in seen or loose in seen
                logical = exact
            else:
                logical = 'n' + _digest(number)
                known = logical in seen
            if known or logical in added:
                continue
            added.add(logical)
        found.append(row)
    return found


def _sort_key(chapter):
    try:
        return (0, Decimal(_number(chapter['number'])), '')
    except InvalidOperation:
        return (1, Decimal(0), chapter['number'])


class ChapterTracker:
    def __init__(self, config_directory):
        self.path = Path(config_directory) / 'plugins' / 'MangaNana-chapter-updates.json'
        self.lock = threading.RLock()
        self.states, self.notices, self.languages = {}, {}, {}
        self.warning = ''
        self.read_only = False
        self.changed = False
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        try:
            if self.path.stat().st_size > MAX_BYTES:
                raise ValueError('file exceeds its size limit')
            document = json.loads(self.path.read_bytes())
            version = document.get('version') if isinstance(document, dict) else None
            if type(version) is int and version > SCHEMA_VERSION:
                # Written by a newer plugin; keep it intact.
                self.read_only = True
                self.warning = 'Chapter updates were saved by a newer MangaAnkā version.'
                return
            if version != SCHEMA_VERSION:
                raise ValueError('unknown format')
            for key, state in document['states'].items():
                self.states[str(key)] = dict(checked=float(state.get('checked') or 0),
                    attempted=float(state.get('attempted') or 0),
                    seen={str(token) for token in state['seen']} if state.get('seen') is not None else None)
            for key, notice in document['notices'].items():
                self.notices[str(key)] = dict(key=str(notice['key']), language=str(notice['language']),
                    title=str(notice['title']), source=str(notice['source']), count=int(notice['count']),
                    found=float(notice['found']), unread=bool(notice['unread']),
                    chapters=[dict(number=str(c['number']), title=str(c['title']), kind=str(c['kind']))
                              for c in notice['chapters']][:MAX_LISTED])
            self.languages = {str(k): str(v) for k, v in document['languages'].items()}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            self.states, self.notices, self.languages = {}, {}, {}
            # Starting again is silent: the next check only records a baseline.
            self.warning = f'Chapter updates could not be read and were restarted: {exc}'
            try:
                os.replace(self.path, self.path.with_suffix('.damaged.json'))
            except OSError:
                self.read_only = True

    def save(self):
        with self.lock:
            if self.read_only or not self.changed:
                return
            document = dict(version=SCHEMA_VERSION, languages=self.languages, notices=self.notices,
                states={key: dict(state, seen=sorted(state['seen']) if state['seen'] is not None else None)
                        for key, state in self.states.items()})
            data = json.dumps(document, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            temporary = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix='.manganana-chapters-', delete=False) as output:
                    temporary = output.name
                    output.write(data)
                os.replace(temporary, self.path)
                self.changed = False
            except OSError as exc:
                self.warning = f'Chapter updates could not be saved: {exc}'
                if temporary and os.path.exists(temporary):
                    os.unlink(temporary)

    @staticmethod
    def identity(key, language):
        return f'{key}|{language}'

    def language(self, key, default):
        return self.languages.get(key) or default

    def set_language(self, key, language):
        """An empty language follows the general reading language again."""
        with self.lock:
            if self.languages.get(key, '') == language:
                return
            if language:
                self.languages[key] = language
            else:
                del self.languages[key]
            self.changed = True

    def due(self, key, language, now, force=False):
        state = self.states.get(self.identity(key, language))
        if state is None or force:
            return True
        # A clock moved backwards must not postpone checks indefinitely.
        def elapsed(moment, interval):
            return not moment or not 0 <= now - moment < interval
        return elapsed(state['checked'], CHECK_INTERVAL) and elapsed(state['attempted'], RETRY_INTERVAL)

    def attempted(self, key, language, now):
        with self.lock:
            state = self.states.setdefault(self.identity(key, language), dict(checked=0, attempted=0, seen=None))
            state['attempted'] = now
            self.changed = True

    def record(self, key, language, listing, rows, now):
        """Merge one complete inventory and return how many chapters are new."""
        rows = [row for row in rows or () if isinstance(row, dict)]
        with self.lock:
            self.attempted(key, language, now)
            identity = self.identity(key, language)
            state = self.states[identity]
            if not rows:
                return 0  # Never a baseline: it may be an outage.
            state['checked'] = now
            first = state['seen'] is None
            fresh = [] if first else new_chapters(rows, state['seen'])
            state['seen'] = (state['seen'] or set()).union(*map(_tokens, rows))
            if not fresh:
                return 0
            chapters = [dict(number=' '.join(str(row.get('chapter') or '').split())[:80],
                             title=' '.join(str(row.get('title') or '').split())[:200],
                             kind=str(row.get('_unit_kind') or 'chapter')) for row in fresh]
            previous = self.notices.pop(identity, None)
            count = len(chapters)
            if previous and previous['unread']:
                chapters = previous['chapters'] + chapters
                count += previous['count']
            chapters.sort(key=_sort_key)
            self.notices[identity] = dict(key=key, language=language, title=listing.get('title') or 'Untitled',
                source=listing.get('source_name') or listing.get('source_id') or '', count=count,
                chapters=chapters[-MAX_LISTED:], found=now, unread=True)
            for old in sorted(self.notices, key=lambda k: (self.notices[k]['unread'], self.notices[k]['found']))[:-MAX_NOTICES]:
                del self.notices[old]
            return len(fresh)

    def inbox(self):
        return sorted(self.notices.items(), key=lambda item: -item[1]['found'])

    def unread(self):
        return sum(notice['unread'] for notice in self.notices.values())

    def mark_read(self, identity=None):
        with self.lock:
            for key, notice in self.notices.items():
                if notice['unread'] and identity in (None, key):
                    notice['unread'] = False
                    self.changed = True

    def dismiss(self, identity):
        with self.lock:
            if self.notices.pop(identity, None) is not None:
                self.changed = True

    def keep_only(self, keys):
        """Forget removed bookmarks."""
        with self.lock:
            for table in (self.states, self.notices):
                for identity in [i for i in table if i.rpartition('|')[0] not in keys]:
                    del table[identity]
                    self.changed = True
            for key in [k for k in self.languages if k not in keys]:
                del self.languages[key]
                self.changed = True

    def last_checked(self):
        return max((state['checked'] for state in self.states.values()), default=0)


_trackers = {}
_trackers_lock = threading.Lock()


def shared_tracker(config_directory):
    """One owner per file, so a reopened window sees unsaved changes."""
    key = os.path.normcase(str(Path(config_directory).resolve()))
    with _trackers_lock:
        if key not in _trackers:
            _trackers[key] = ChapterTracker(config_directory)
        return _trackers[key]


def summary(chapters):
    """Compact numbers such as 101–103, 105; empty when nothing is numbered."""
    parts, run = [], []

    def flush():
        if run:
            parts.append(str(run[0]) if len(run) == 1 else f'{run[0]}–{run[-1]}')
            run.clear()
    for chapter in chapters:
        number = _number(chapter['number'])
        if number.isdigit() and len(number) < 10:
            if run and int(number) != run[-1] + 1:
                flush()
            run.append(int(number))
        elif chapter['number'] or chapter['title']:
            flush()
            parts.append(chapter['number'] or chapter['title'])
    flush()
    return ', '.join(parts[:6]) + ('…' if len(parts) > 6 else '')
