"""Offline translation before layout. No network, source mutation or shell commands."""
from collections import OrderedDict
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from PIL import Image
from calibre_plugins.manganana.books.imaging.translator_setup import (
    clean_environment, installed, interpreter, refresh_engine)
from calibre_plugins.manganana.common.i18n import tr

PAGE_TIMEOUT = 240
FIRST = 'first.txt'         # The preview names the page being looked at here.


class TranslationCache:
    """Finished preview pages, so a click, refresh or export never repeats them."""
    def __init__(self, limit=60):
        self.limit, self.lock, self.rows = limit, threading.Lock(), OrderedDict()

    def get(self, key):
        with self.lock:
            if key in self.rows:
                self.rows.move_to_end(key)
            return self.rows.get(key)

    def put(self, key, png, placed, missed):
        with self.lock:
            self.rows[key] = (png, placed, missed)
            while len(self.rows) > self.limit:
                self.rows.popitem(last=False)


def page_bytes(record):
    if record.get('image') is not None:
        return None
    return Path(record['local_path']).read_bytes() if record.get('local_path') else record['blob']


def page_key(record, settings):
    """Identify a page by its pixels, since the preview and the export store it differently."""
    pixels = record.get('_pixels')
    if pixels is None:
        from io import BytesIO
        data = page_bytes(record)
        with (Image.open(BytesIO(data)) if data is not None else record['image'].copy()) as image:
            plain = image.convert('RGB')
            pixels = record['_pixels'] = hashlib.sha1(repr(plain.size).encode('ascii') + plain.tobytes()).hexdigest()
    return pixels + hashlib.sha1(repr(settings[1:]).encode('utf-8')).hexdigest()


def translated_record(record, png):
    """A copy of a page carrying its translated picture."""
    from io import BytesIO
    new = dict(record, ext='.png')
    new.pop('_pixels', None)
    with Image.open(BytesIO(png)) as img:
        if img.format != 'PNG' or img.size != tuple(record['size']):
            raise ValueError(tr('Incomplete translation output.'))
        img.load()
        if record.get('image') is not None:
            new['image'] = img.copy()
        elif record.get('local_path'):
            # staged_pages owns this private directory until export completes.
            path = Path(record['local_path']).with_suffix('.translated.png')
            path.write_bytes(png)
            new['local_path'] = str(path)
        else:
            new['blob'] = png
    return new


def _write_input(record, destination):
    data = page_bytes(record)
    if data is None:
        record['image'].save(destination, 'PNG')
    else:
        destination.write_bytes(data)


def _run(settings, directory, check, count, progress, page=None):
    root, target, names, minor = settings
    if not installed(root, target):
        raise ValueError(tr('The translator is still getting ready.'))
    base = Path(root).resolve()
    refresh_engine(base)
    options = json.dumps(dict(names=list(names), minor=list(minor)))
    results, errors = directory / 'results.txt', directory / 'errors.txt'
    with results.open('wb') as output, errors.open('wb') as problems:
        process = subprocess.Popen([str(interpreter(base)), '-I', str(base / 'engine.py'), target, options],
                                   cwd=directory, env=clean_environment(), stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=problems,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        done, deadline = 0, time.monotonic() + PAGE_TIMEOUT

        def collect():
            nonlocal done, deadline
            lines = results.read_bytes().split(b'\n')[:-1]
            if len(lines) != done:
                if page is not None:
                    for line in lines[done:]:
                        page(*json.loads(line))
                done, deadline = len(lines), time.monotonic() + PAGE_TIMEOUT
                progress(done)
        try:
            while process.poll() is None:
                check()
                collect()
                if time.monotonic() > deadline:
                    raise TimeoutError(tr('Offline translation failed.') + ' (timeout)')
                time.sleep(.1)
            collect()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    if process.returncode:
        lines = errors.read_text('utf-8', 'replace').strip().splitlines()
        raise RuntimeError(tr('Offline translation failed.') + (' ' + lines[-1][:300] if lines else ''))
    return [json.loads(line) for line in results.read_text('utf-8').splitlines()]


def translate_text(text, settings, check):
    """Translate plain paragraphs, such as a description, with the installed model."""
    root, target, names, minor = settings
    base = Path(root).resolve()
    refresh_engine(base)
    with tempfile.TemporaryDirectory(prefix='anka-translate-') as tmp:
        folder = Path(tmp)
        (folder / 'text.json').write_text(json.dumps(text.split('\n')), 'ascii')
        options = json.dumps(dict(names=list(names), minor=list(minor), text=True))
        with (folder / 'result.json').open('wb') as output, (folder / 'errors.txt').open('wb') as problems:
            process = subprocess.Popen([str(interpreter(base)), '-I', str(base / 'engine.py'), target, options],
                                       cwd=folder, env=clean_environment(), stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=problems,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            deadline = time.monotonic() + 120
            try:
                while process.poll() is None:
                    check()
                    if time.monotonic() > deadline:
                        raise TimeoutError('timeout')
                    time.sleep(.1)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if process.returncode:
            raise RuntimeError((folder / 'errors.txt').read_text('utf-8', 'replace').strip().splitlines()[-1:] or 'failed')
        return '\n'.join(json.loads((folder / 'result.json').read_text('utf-8')))


def translate_preview(records, settings, check, cache, ready, prefer=lambda: (), *, runner=_run):
    """Translate pages one at a time into the cache, the page being viewed first."""
    keys = [page_key(record, settings) for record in records]
    waiting = [n for n, key in enumerate(keys) if cache.get(key) is None]
    ready(len(keys) - len(waiting), len(keys), -1)
    if not waiting:
        return
    with tempfile.TemporaryDirectory(prefix='anka-translate-') as tmp:
        folder = Path(tmp)
        for n in waiting:
            check()
            _write_input(records[n], folder / f'{n:06}.input')
        state = dict(done=len(keys) - len(waiting), first=None)

        def page(name, placed, missed):
            n = int(name)
            cache.put(keys[n], (folder / (name + '.png')).read_bytes() if placed else None, placed, missed)
            state['done'] += 1
            ready(state['done'], len(keys), n)

        def watch():
            check()
            first = '\n'.join(f'{n:06}' for n in prefer())
            if first != state['first']:
                state['first'] = first
                partial = folder / 'first.part'
                partial.write_text(first, 'ascii')
                try:
                    partial.replace(folder / FIRST)
                except OSError:
                    state['first'] = None       # Being read; try again shortly.
        watch()
        runner(settings, folder, watch, len(waiting), lambda _done: None, page)


def preview_records(records, settings, cache):
    """(records with every finished translation in place, indexes still waiting, stats)."""
    output, waiting, placed, missed, unchanged = [], [], 0, 0, 0
    for n, record in enumerate(records):
        row = cache.get(page_key(record, settings))
        if row is None:
            waiting.append(n)
        else:
            placed, missed, unchanged = placed + row[1], missed + row[2], unchanged + (not row[1])
        output.append(translated_record(record, row[0]) if row and row[0] else record)
    return output, waiting, (placed, missed, unchanged)


def translate_records(records, settings, check, log=None, *, runner=_run, cache=None):
    if not settings:
        return records, (0,0,0)
    results = []
    total = skipped = unchanged = 0
    # Bound temporary disk space and preserve disk-backed imports.
    for start in range(0,len(records),32):
        batch = records[start:start+32]
        info = {}
        if cache is not None:
            for n,record in enumerate(batch):
                check()
                info[n] = cache.get(page_key(record,settings))
        missing = [n for n in range(len(batch)) if not info.get(n)]
        def progress(done, start=start, known=len(batch)-len(missing)):
            done += known
            if log and (done % 5 == 0 or start+done == len(records)):
                log(tr('Translated {} of {} pages').format(start+done,len(records)))
        with tempfile.TemporaryDirectory(prefix='anka-translate-') as tmp:
            folder = Path(tmp)
            for n in missing:
                check()
                _write_input(batch[n], folder / f'{n:06}.input')
            rows = runner(settings,folder,check,len(missing),progress) if missing else []
            if [row[0] for row in rows] != [f'{n:06}' for n in missing] or any(min(row[1:])<0 for row in rows):
                raise ValueError(tr('Incomplete translation output.'))
            for name,done,missed in rows:
                info[int(name)] = ((folder/(name+'.png')).read_bytes() if done else None,done,missed)
            for n,record in enumerate(batch):
                check()
                png,done,missed = info[n]
                total += done
                skipped += missed
                unchanged += not done
                results.append(translated_record(record,png) if done else record)
    stats = total,skipped,unchanged
    if log:
        log(translation_summary(stats))
    return results, stats


def translation_summary(stats):
    return tr('{} translated · {} unplaced · {} unchanged pages').format(*stats)
