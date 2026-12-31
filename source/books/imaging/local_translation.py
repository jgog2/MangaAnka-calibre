"""Offline translation before layout. No network, source mutation or shell commands."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from PIL import Image
from calibre_plugins.manganana.common.i18n import tr


def installed(root, target):
    if not root or target not in ('fr', 'de', 'es'):
        return False
    return all((Path(root)/name).is_file() for name in (
        'engine.py', 'env/Scripts/python.exe', 'eng.traineddata',
        'en_'+target+'/sentencepiece.model', 'en_'+target+'/model/model.bin'))


def _run(root, target, directory, check, count):
    if not installed(root, target):
        raise ValueError(tr('Choose a trusted translation folder first.'))
    base = Path(root).resolve()
    env = {k:v for k,v in os.environ.items() if k.upper() not in ('PYTHONPATH','PYTHONHOME')}
    command = [str(base/'env/Scripts/python.exe'), '-I', str(base/'engine.py'), target]
    with subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
        deadline = time.monotonic() + 60 + 90 * count
        try:
            while True:
                check()
                try:
                    stdout, _ = proc.communicate(timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() > deadline:
                        raise TimeoutError(tr('Offline translation failed. Check the language pack.'))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    if proc.returncode:
        raise RuntimeError(tr('Offline translation failed. Check the language pack.'))
    return [json.loads(line) for line in stdout.splitlines()]


def translate_records(records, settings, check, log=None, *, runner=_run):
    if not settings:
        return records, (0,0,0)
    root,target = settings
    results = []
    total = skipped = unchanged = 0
    # Bound temporary disk space and preserve disk-backed imports.
    for start in range(0,len(records),32):
        batch = records[start:start+32]
        if log:
            log(tr('Translating pages {}–{} of {}').format(start+1,start+len(batch),len(records)))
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
            info = runner(root,target,folder,check,len(batch))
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

