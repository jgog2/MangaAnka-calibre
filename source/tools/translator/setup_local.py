"""Run with Python 3.10 in a dedicated folder. Setup alone uses the network."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import venv
import zipfile

ROOT = Path(__file__).resolve().parent
DATA = {
    'en_es': ('1_0', 'd698d0ef87ad70d5d184b7fa6965905bf4368f09a2bb9ffb165a79bac96af0c4'),
    'en_fr': ('1_9', '3a65ed83364f4e7b06e30f9dd823db1934899ed3ce839e63f46dc7b09dc797b4'),
    'en_de': ('1_3', '6cd847f0c06c9c66013e6b0932e07fd54a6d90894659c02bf6c5247b72fb25b1'),
}


def download(name, url, digest):
    path = ROOT / name
    if not path.exists():
        tmp = path.with_suffix('.part')
        with urllib.request.urlopen(url, timeout=90) as source, tmp.open('wb') as dest:
            shutil.copyfileobj(source, dest)
        tmp.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise RuntimeError('Unexpected model contents: ' + name)
    return path


def install_models():
    download('eng.traineddata', 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata',
             '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2')
    for pair, (version, digest) in DATA.items():
        path = download(pair + '.zip', f'https://argos-net.com/v1/translate-{pair}-{version}.argosmodel', digest)
        with zipfile.ZipFile(path) as pack:
            for entry in pack.namelist():
                suffix = entry.partition('/')[2]
                if suffix in ('sentencepiece.model', 'model/model.bin', 'model/config.json',
                              'model/shared_vocabulary.json', 'model/shared_vocabulary.txt'):
                    target = ROOT / pair / suffix
                    target.parent.mkdir(exist_ok=True, parents=True)
                    with pack.open(entry) as source, target.open('wb') as dest:
                        shutil.copyfileobj(source, dest)


if __name__ == '__main__':
    if sys.version_info[:2] != (3, 10) or sys.platform != 'win32':
        raise SystemExit('This test runtime requires Windows and Python 3.10 x64.')
    venv.create(ROOT/'env', with_pip=True)
    subprocess.check_call([str(ROOT/'env/Scripts/python.exe'), '-m', 'pip', 'install', '--only-binary=:all:',
                           'numpy==1.26.4', 'opencv-python-headless==4.10.0.84', 'Pillow==11.3.0',
                           'ctranslate2==4.6.0', 'sentencepiece==0.2.1', 'tesserocr==2.13.0'])
    install_models()
    print('Choose this folder in MangaAnka:', ROOT)
