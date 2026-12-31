"""Offline translation before layout. No network, source mutation or shell commands."""
import json
from pathlib import Path
import subprocess
import tempfile
import time

from PIL import Image
from calibre_plugins.manganana.books.imaging.translator_setup import (
    clean_environment, installed, interpreter, refresh_engine)
from calibre_plugins.manganana.common.i18n import tr

PAGE_TIMEOUT = 240


def _run(settings, directory, check, count, progress):
    root, target, names, font = settings
    if not installed(root, target):
        raise ValueError(tr('Set up the translator for this language first.'))
    base = Path(root).resolve()
    refresh_engine(base)
    options = json.dumps(dict(names=list(names), font=font))
    results, errors = directory / 'results.txt', directory / 'errors.txt'
    with results.open('wb') as output, errors.open('wb') as problems:
        process = subprocess.Popen([str(interpreter(base)), '-I', str(base / 'engine.py'), target, options],
                                   cwd=directory, env=clean_environment(), stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=problems,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        done, deadline = 0, time.monotonic() + PAGE_TIMEOUT
        try:
            while process.poll() is None:
                check()
                finished = results.read_bytes().count(b'\n')
                if finished != done:
                    done, deadline = finished, time.monotonic() + PAGE_TIMEOUT
                    progress(done)
                if time.monotonic() > deadline:
                    raise TimeoutError(tr('Offline translation failed.') + ' (timeout)')
                time.sleep(.15)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    if process.returncode:
        lines = errors.read_text('utf-8', 'replace').strip().splitlines()
        raise RuntimeError(tr('Offline translation failed.') + (' ' + lines[-1][:300] if lines else ''))
    rows = [json.loads(line) for line in results.read_text('utf-8').splitlines()]
    if len(rows) != done:
        progress(len(rows))
    return rows


def translate_records(records, settings, check, log=None, *, runner=_run):
    if not settings:
        return records, (0,0,0)
    results = []
    total = skipped = unchanged = 0
    # Bound temporary disk space and preserve disk-backed imports.
    for start in range(0,len(records),32):
        batch = records[start:start+32]
        def progress(done, start=start):
            if log and (done % 5 == 0 or start+done == len(records)):
                log(tr('Translated {} of {} pages').format(start+done,len(records)))
        with tempfile.TemporaryDirectory(prefix='anka-translate-') as tmp:
            folder = Path(tmp)
            for n,record in enumerate(batch):
                check()
                dest = folder / f'{n:06}.input'
                if record.get('image') is not None:
                    record['image'].save(dest,'PNG')
                elif record.get('local_path'):
                    dest.write_bytes(Path(record['local_path']).read_bytes())
                else:
                    dest.write_bytes(record['blob'])
            info = runner(settings,folder,check,len(batch),progress)
            if len(info) != len(batch):
                raise ValueError(tr('Incomplete translation output.'))
            for n,(record,(name,done,missed)) in enumerate(zip(batch,info)):
                check()
                if name != f'{n:06}' or min(done,missed)<0:
                    raise ValueError(tr('Incomplete translation output.'))
                total += done
                skipped += missed
                if not done:
                    unchanged += 1
                    results.append(record)
                    continue
                output = folder/(name+'.png')
                new = dict(record,ext='.png')
                with Image.open(output) as img:
                    if img.format != 'PNG' or img.size != tuple(record['size']):
                        raise ValueError(tr('Incomplete translation output.'))
                    img.load()
                    if record.get('image') is not None:
                        new['image'] = img.copy()
                    elif record.get('local_path'):
                        # staged_pages owns this private directory until export completes.
                        translated = Path(record['local_path']).with_suffix('.translated.png')
                        translated.write_bytes(output.read_bytes())
                        new['local_path'] = str(translated)
                    else:
                        new['blob'] = output.read_bytes()
                results.append(new)
    stats = total,skipped,unchanged
    if log:
        log(translation_summary(stats))
    return results, stats


def translation_summary(stats):
    return tr('{} translated · {} unplaced · {} unchanged pages').format(*stats)

