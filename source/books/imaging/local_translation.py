"""Offline translation before layout. No network, source mutation or shell commands."""
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from PIL import Image
from calibre_plugins.manganana.books.imaging.translator_setup import (
    clean_environment, installed, interpreter, refresh_engine)
from calibre_plugins.manganana.common.i18n import tr

PAGE_TIMEOUT = 240
WORKER_MEMORY = 1500        # Megabytes that should be free for each translator.
BATCH = 64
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


def worker_count():
    """Pages are independent, so several translators finish sooner than one using every core."""
    cores = os.cpu_count() or 2
    memory = _free_memory()
    return max(1, min(4, cores // 4, int(memory // WORKER_MEMORY) if memory else 2))


def _free_memory():
    """Free memory in megabytes, or 0 when unknown."""
    try:
        if sys.platform == 'win32':
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in ('total', 'free', 'a', 'b', 'c', 'd', 'e')]
            status = Status()
            status.length = ctypes.sizeof(Status)
            return status.free / 2**20 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else 0
        return os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') / 2**20
    except (OSError, ValueError, AttributeError):
        return 0


def _run(settings, directory, check, count, progress, page=None):
    root, target, names, minor = settings
    if not installed(root, target):
        raise ValueError(tr('The translator is still getting ready.'))
    base = Path(root).resolve()
    refresh_engine(base)
    workers = min(worker_count(), max(1, count))
    options = json.dumps(dict(names=list(names), minor=list(minor),
                              threads=max(1, (os.cpu_count() or 2) // 2 // workers) if workers > 1 else 0))
    # Leave the computer usable while a long book is translated.
    quiet = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
    outputs = [directory / f'results-{n}.txt' for n in range(workers)]
    errors = [directory / f'errors-{n}.txt' for n in range(workers)]
    processes, files, seen = [], [], [0] * workers
    done, deadline = 0, time.monotonic() + PAGE_TIMEOUT

    def collect():
        nonlocal done, deadline
        for n, path in enumerate(outputs):
            lines = path.read_bytes().split(b'\n')[:-1]
            if page is not None:
                for line in lines[seen[n]:]:
                    page(*json.loads(line))
            seen[n] = len(lines)
        if sum(seen) != done:
            done, deadline = sum(seen), time.monotonic() + PAGE_TIMEOUT
            progress(done)
    try:
        for output, problems in zip(outputs, errors):
            files += [output.open('wb'), problems.open('wb')]
            process = subprocess.Popen([str(interpreter(base)), '-I', str(base / 'engine.py'), target, options],
                                       cwd=directory, env=clean_environment(), stdin=subprocess.DEVNULL,
                                       stdout=files[-2], stderr=files[-1], creationflags=quiet)
            processes.append(process)
            if hasattr(os, 'setpriority'):
                try:
                    os.setpriority(os.PRIO_PROCESS, process.pid, 5)
                except OSError:
                    pass
        while any(process.poll() is None for process in processes) and not any(process.poll() for process in processes):
            check()
            collect()
            if time.monotonic() > deadline:
                raise TimeoutError(tr('Offline translation failed.') + ' (timeout)')
            time.sleep(.1)
        collect()
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
        for handle in files:
            handle.close()
    for process, problems in zip(processes, errors):
        if process.returncode > 0 or process.returncode < 0 and done < count:
            lines = problems.read_text('utf-8', 'replace').strip().splitlines()
            raise RuntimeError(tr('Offline translation failed.') + (' ' + lines[-1][:300] if lines else ''))
    return sorted(json.loads(line) for path in outputs for line in path.read_text('utf-8').splitlines())


def duration(seconds):
    """A rounded time a reader can plan around."""
    seconds = max(0, int(seconds))
    return tr('{} min').format(max(1, round(seconds / 60))) if seconds >= 50 else tr('{} s').format(max(5, -(-seconds // 5) * 5))


class Pace:
    """Measured speed on this computer, for time left and the estimate beside the switch."""
    seconds = 0.0       # From a download, long enough to trust.
    guess = 0.0         # From a preview; used only until there is something better.
    ENOUGH = 20

    def __init__(self, total, preview=False):
        self.total, self.preview = total, preview
        self.started, self.first = time.monotonic(), None

    def step(self, done):
        """Seconds left, or None while it is too early to say. Starting up is not counted as speed."""
        now = time.monotonic()
        if done < 1:
            return None
        if self.first is None:
            self.first = now, done
        begun, before = self.first
        if done - before < 3:
            return None
        each = (now - begun) / (done - before)
        if self.preview:
            Pace.guess = each
        elif done >= self.ENOUGH:
            Pace.seconds = each
        return each * (self.total - done)

    def spent(self):
        return time.monotonic() - self.started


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
        clock = Pace(len(waiting), preview=True)
        runner(settings, folder, watch, len(waiting), clock.step, page)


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


def translate_records(records, settings, check, log=None, *, runner=_run, cache=None, report=None):
    """report(done, total, seconds left or None) follows every page."""
    if not settings:
        return records, (0,0,0)
    results = []
    total = skipped = unchanged = 0
    fresh, clock, logged = 0, None, 0
    if report:
        report(0, len(records), None)
    # Bound temporary disk space and preserve disk-backed imports.
    for start in range(0,len(records),BATCH):
        batch = records[start:start+BATCH]
        info = {}
        if cache is not None:
            for n,record in enumerate(batch):
                check()
                info[n] = cache.get(page_key(record,settings))
        missing = [n for n in range(len(batch)) if not info.get(n)]
        if missing and clock is None:
            clock = Pace(len(records) - start - len(batch) + len(missing))
        def progress(done, start=start, known=len(batch)-len(missing), before=fresh):
            left = clock.step(before + done) if clock else None
            done += start + known
            if report:
                report(done, len(records), left)
            # Several pages can finish together, so a multiple of 25 may be passed over.
            nonlocal logged
            if log and (done // 25 > logged // 25 or done == len(records) > logged):
                logged = done
                log(tr('Translated {} of {} pages').format(done,len(records)))
        if not missing:
            progress(0)
        with tempfile.TemporaryDirectory(prefix='anka-translate-') as tmp:
            folder = Path(tmp)
            for n in missing:
                check()
                _write_input(batch[n], folder / f'{n:06}.input')
            rows = runner(settings,folder,check,len(missing),progress) if missing else []
            fresh += len(rows)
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
        if clock and fresh:
            log(tr('Translation took {}, {} seconds per page.').format(duration(clock.spent()), f'{clock.spent() / fresh:.1f}'))
    return results, stats


def translation_progress(percent, output, outputs, done, total, left):
    text = tr('Batch') + f' {percent}% · ' + (tr('Output') + f' {output}/{outputs} · ' if outputs > 1 else '')
    text += tr('Translating pages: {} of {}').format(done, total)
    return text + ' · ' + (tr('about {} left').format(duration(left)) if left is not None else tr('this is the slow part'))


def translation_summary(stats):
    return tr('{} translated · {} unplaced · {} unchanged pages').format(*stats)
