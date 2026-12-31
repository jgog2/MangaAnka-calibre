"""Install the optional translator into its own folder. No Qt; run in a worker.

Every direct download is pinned by SHA-256. uv verifies the Python build it
fetches, and pip packages are checked against assets/translator/requirements.txt.
Nothing is added to Calibre or to a system Python.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

PYTHON = '3.12'
PYPI = 'https://files.pythonhosted.org/packages/'
UV = {
    ('win32', 'x64'): ('bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/uv-0.14.0-py3-none-win_amd64.whl',
                       'bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3'),
    ('darwin', 'arm64'): ('4f/b6/53273f03693939d28b735d44d37dadd578187efefab8f91e1b3fdfb5dbfe/uv-0.14.0-py3-none-macosx_11_0_arm64.whl',
                          'facb765f1064d5831935155ff350e181a691aeb57671edac3df03e4fc19c43ee'),
    ('linux', 'x64'): ('82/2e/71128f4d8235d7d82560f0c9ab305f26880a2122e4402f464dff7aae14f1/uv-0.14.0-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl',
                       'db600d1278ae358b79cad74f956e1e147a9d234303dbf67c2749bb9f0446bb66'),
    ('linux', 'arm64'): ('c0/6d/7b67b9def9b7f3fa40141c2fba461f33e88d3c55f0be90e55c77386b201d/uv-0.14.0-py3-none-manylinux_2_28_aarch64.whl',
                         '48006965143d897c13ea391911db5611305bddbfb87cd3703ee5ffe72515a471'),
}
# (address, digest, {member: local name})
SHARED = (
    (PYPI + '95/6b/9867b4316ef83931a631470c9a79145a4f1206866085363b012b7bf58c75/rapidocr-3.10.1-py3-none-any.whl',
     '2ee479ab844a802aaffb22b8dd3ae05b5a5f73094578cfdd533c16bf8431a31d',
     {'rapidocr/models/PP-OCRv6_det_small.onnx': 'detect.onnx', 'rapidocr/models/PP-OCRv6_rec_small.onnx': 'read.onnx',
      'rapidocr-3.10.1.dist-info/licenses/LICENSE': 'LICENSE.rapidocr.txt',
      'rapidocr-3.10.1.dist-info/licenses/MODEL_LICENSES.md': 'LICENSE.ocr-models.md'}),
    (PYPI + 'a8/e7/a685e9d0e90eecc832f2249946dde9e69c23d49a6ca1d23fd949d6ed0554/symspellpy-6.10.2-py3-none-any.whl',
     '5a7cee286ef16e9ee25913ea5b9fb42ebc51ced60ce2b85c4d4be30ac3e81a51',
     {'symspellpy/frequency_dictionary_en_82_765.txt': 'words.txt',
      'symspellpy-6.10.2.dist-info/licenses/LICENSE': 'LICENSE.words.txt'}),
)
LANGUAGES = {
    'es': ('1_0', 'd698d0ef87ad70d5d184b7fa6965905bf4368f09a2bb9ffb165a79bac96af0c4', 88),
    'fr': ('1_9', '3a65ed83364f4e7b06e30f9dd823db1934899ed3ce839e63f46dc7b09dc797b4', 65),
    'de': ('1_3', '6cd847f0c06c9c66013e6b0932e07fd54a6d90894659c02bf6c5247b72fb25b1', 151),
}
MODEL_FILES = ('sentencepiece.model', 'model/model.bin', 'model/config.json',
               'model/shared_vocabulary.json', 'model/shared_vocabulary.txt')
BUNDLED = {'assets/translator/engine.py': 'engine.py', 'assets/translator/lettering.ttf': 'lettering.ttf',
           'assets/translator/requirements.txt': 'requirements.txt'}
RUNTIME_MEGABYTES = 190


def machine():
    name = platform.machine().lower()
    return (sys.platform if not sys.platform.startswith('linux') else 'linux',
            'x64' if name in ('amd64', 'x86_64') else 'arm64' if name in ('arm64', 'aarch64') else name)


def supported():
    return machine() in UV


def interpreter(root):
    return Path(root) / 'env' / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')


def bundled(name):
    from calibre_plugins.manganana.presentation.choose_manga_resources import asset_root
    return (asset_root() / name).read_bytes()


def _stamp():
    return hashlib.sha256(bundled('assets/translator/requirements.txt')).hexdigest()


def runtime_ready(root):
    try:
        marker = json.loads((Path(root) / 'ready.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return (isinstance(marker, dict) and marker.get('runtime') == _stamp() and interpreter(root).is_file()
            and all((Path(root) / name).is_file() for name in ('detect.onnx', 'read.onnx', 'words.txt')))


def installed(root, target):
    folder = Path(root or '.') / ('en_' + str(target))
    return bool(root and target in LANGUAGES and (folder / 'model/model.bin').is_file()
                and (folder / 'sentencepiece.model').is_file() and runtime_ready(root))


def download_size(root, target):
    """Approximate megabytes still to download."""
    language = 0 if (Path(root) / ('en_' + target) / 'sentencepiece.model').is_file() else LANGUAGES[target][2]
    return language + (0 if runtime_ready(root) else RUNTIME_MEGABYTES)


def refresh_engine(root):
    """Keep the worker script and font in step with the installed plugin version."""
    for source, name in BUNDLED.items():
        data, path = bundled(source), Path(root) / name
        if not path.is_file() or path.read_bytes() != data:
            partial = path.with_name(path.name + '.part')
            partial.write_bytes(data)
            os.replace(partial, path)


def clean_environment(**extra):
    """Calibre's own library and Python settings must not reach another Python."""
    drop = ('PYTHON', 'UV_', 'PIP_', 'LD_LIBRARY_PATH', 'LD_PRELOAD', 'DYLD_', 'VIRTUAL_ENV', 'CONDA_', 'QT_', 'OPENSSL_', 'SSL_CERT')
    return {**{key: value for key, value in os.environ.items() if not key.upper().startswith(drop)}, **extra}


def _download(url, digest, path, check, report):
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
        return
    partial = path.with_name(path.name + '.part')
    request = urllib.request.Request(url, headers={'User-Agent': 'MangaAnka-Calibre'})
    value, received = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(request, timeout=60) as source, partial.open('wb') as output:
            total = int(source.headers.get('Content-Length') or 0)
            while chunk := source.read(256 * 1024):
                check()
                output.write(chunk)
                value.update(chunk)
                received += len(chunk)
                report(received / total if total else 0)
        if value.hexdigest() != digest:
            raise ValueError('A translator download did not match its expected contents and was discarded.')
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def _extract(archive, members, folder):
    with zipfile.ZipFile(archive) as source:
        for member, name in members.items():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + '.part')
            with source.open(member) as stream, partial.open('wb') as output:
                shutil.copyfileobj(stream, output, 1024 * 1024)
            os.replace(partial, target)


def _command(arguments, root, env, check, timeout=1800):
    log = root / 'setup.log'
    with log.open('ab') as output:
        process = subprocess.Popen([str(value) for value in arguments], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=output,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                check()
                if time.monotonic() > deadline:
                    raise TimeoutError('Translator setup took too long.')
                time.sleep(.2)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    if process.returncode:
        lines = [line.strip() for line in log.read_text('utf-8', 'replace').splitlines() if line.strip()]
        useful = [line for line in lines if line.startswith(('error', 'cause'))][-2:] or lines[-1:]
        raise RuntimeError(' '.join(useful) or 'unknown error')


def install(root, target, check, report):
    """Install the shared runtime if needed, then one language. report(percent, stage)."""
    if target not in LANGUAGES or not supported():
        raise ValueError('The translator is not available for this computer.')
    root = Path(root)
    downloads = root / 'downloads'
    downloads.mkdir(parents=True, exist_ok=True)
    refresh_engine(root)
    if not runtime_ready(root):
        (root / 'ready.json').unlink(missing_ok=True)
        (root / 'setup.log').unlink(missing_ok=True)
        address, digest = UV[machine()]
        wheel = downloads / 'uv.whl'
        _download(PYPI + address, digest, wheel, check, lambda part: report(int(8 * part), 'tools'))
        with zipfile.ZipFile(wheel) as source:
            member = next(name for name in source.namelist() if name.rsplit('/', 1)[-1] in ('uv', 'uv.exe'))
        tool = downloads / member.rsplit('/', 1)[-1]
        _extract(wheel, {member: tool.name}, downloads)
        if sys.platform != 'win32':
            tool.chmod(0o755)
        for index, (url, expected, members) in enumerate(SHARED):
            path = downloads / f'shared-{index}.whl'
            _download(url, expected, path, check, lambda part, i=index: report(8 + int(6 * (i + part)), 'reading'))
            _extract(path, members, root)
        env = clean_environment(UV_PYTHON_INSTALL_DIR=str(root / 'python'), UV_CACHE_DIR=str(root / 'cache'),
                                UV_NO_CONFIG='1', UV_SYSTEM_CERTS='1', UV_PYTHON_PREFERENCE='only-managed', UV_NO_PROGRESS='1',
                                UV_PYTHON_INSTALL_BIN='0', UV_PYTHON_INSTALL_REGISTRY='0')
        report(22, 'runtime')
        shutil.rmtree(root / 'env', ignore_errors=True)
        _command([tool, 'venv', '--python', PYTHON, root / 'env'], root, env, check)
        report(35, 'runtime')
        _command([tool, 'pip', 'install', '--python', interpreter(root), '--require-hashes', '--only-binary', ':all:',
                  '-r', root / 'requirements.txt'], root, env, check)
        report(60, 'runtime')
        partial = root / 'ready.json.part'
        partial.write_text(json.dumps(dict(runtime=_stamp())), encoding='utf-8')
        os.replace(partial, root / 'ready.json')
    if not installed(root, target):
        version, digest, _size = LANGUAGES[target]
        package = downloads / f'en_{target}.zip'
        _download(f'https://argos-net.com/v1/translate-en_{target}-{version}.argosmodel', digest, package, check,
                  lambda part: report(62 + int(35 * part), 'language'))
        with zipfile.ZipFile(package) as source:
            members = {name: name.partition('/')[2] for name in source.namelist() if name.partition('/')[2] in MODEL_FILES}
        # The tokenizer is written last and marks a complete language.
        ordered = dict(sorted(members.items(), key=lambda item: item[1] == 'sentencepiece.model'))
        _extract(package, ordered, root / ('en_' + target))
    check()
    if not installed(root, target):
        raise RuntimeError('Translator setup is incomplete. Try again.')
    for name in ('downloads', 'cache'):
        shutil.rmtree(root / name, ignore_errors=True)
    report(100, 'done')


def remove(root):
    """Delete only a folder this module created."""
    root = Path(root)
    if root.name == 'MangaAnka-translator' and root.is_dir():
        shutil.rmtree(root)
