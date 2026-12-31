"""Offline translation controls in Book Customization, including one-time setup."""
import re
from pathlib import Path

from PIL import ImageFont
from qt.core import QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QObject, QPushButton, QThread, pyqtSignal
from calibre.constants import config_dir
from calibre_plugins.manganana.app.settings.config import prefs
from calibre_plugins.manganana.books.imaging import translator_setup as setup
from calibre_plugins.manganana.common.i18n import tr

STAGES = {'tools': 'Downloading setup tools…', 'reading': 'Downloading text recognition…',
          'runtime': 'Installing the translator…', 'language': 'Downloading the language…', 'done': 'Finishing…'}
# A cancelled setup can outlive its window until the current step stops.
_JOBS = set()


def translator_root():
    return str(Path(config_dir) / 'plugins' / 'MangaAnka-translator')


class SetupWorker(QThread):
    progress = pyqtSignal(int, str)
    succeeded = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, root, target):
        super().__init__()
        self.root, self.target = root, target

    def check(self):
        if self.isInterruptionRequested():
            raise InterruptedError('Setup cancelled')

    def run(self):
        try:
            setup.install(self.root, self.target, self.check, self.progress.emit)
            self.succeeded.emit()
        except InterruptedError:
            self.failed.emit('')
        except Exception as exc:
            self.failed.emit(str(exc)[:400] or type(exc).__name__)


class TranslationControls(QObject):
    changed = pyqtSignal()          # Settings that alter pages.
    compared = pyqtSignal()         # Preview-only original toggle.

    def __init__(self, dialog, layout):
        super().__init__(dialog)
        self.d = dialog
        self.worker = None
        self.root = translator_root()
        self.target = QComboBox()
        self.target.addItem(tr('Off'), '')
        for label, code in (('Français', 'fr'), ('Deutsch', 'de'), ('Español', 'es')):
            self.target.addItem('English → ' + label, code)
        self.install = QPushButton()
        self.install.setAutoDefault(False)
        self.install.clicked.connect(self._setup)
        self.original = QCheckBox(tr('Show original in preview only'))
        self.names_label = QLabel(tr('Names to keep'))
        self.names = QLineEdit(prefs['translation_names'])
        self.names.setMaxLength(1000)
        self.names.setPlaceholderText('Guts, Light, Death')
        self.names.setToolTip(tr('Names that are also ordinary words. Separate them with commas.'))
        self.font = QPushButton()
        self.font.setAutoDefault(False)
        self.font.setToolTip(tr('Use a comic font you own instead of the included one.'))
        self.font.clicked.connect(self._pick_font)
        self.font_reset = QPushButton(tr('Reset'))
        self.font_reset.setAutoDefault(False)
        self.font_reset.clicked.connect(lambda: self._set_font(''))
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.target)
        layout.addWidget(self.install)
        layout.addWidget(self.original)
        layout.addWidget(self.names_label)
        layout.addWidget(self.names)
        row = QHBoxLayout()
        row.addWidget(self.font, 1)
        row.addWidget(self.font_reset)
        layout.addLayout(row)
        layout.addWidget(self.status)
        self._names = self.names.text()
        self.target.currentIndexChanged.connect(self._target_changed)
        self.original.toggled.connect(lambda _on: self.compared.emit())
        self.names.editingFinished.connect(self._names_changed)
        dialog.finished.connect(self.detach)
        self.refresh()

    def settings(self):
        target = self.target.currentData()
        if not target:
            return None
        names = tuple(name.strip() for name in prefs['translation_names'].split(',') if re.search('[A-Za-z]', name))
        font = prefs['translation_font']
        return self.root, target, names, font if font and Path(font).is_file() else ''

    def ready(self):
        target = self.target.currentData()
        return bool(target) and setup.installed(self.root, target)

    def refresh(self):
        target = self.target.currentData()
        ready = self.ready()
        self.original.setEnabled(ready)
        for widget in (self.original, self.names_label, self.names, self.font):
            widget.setVisible(bool(target))
        font = prefs['translation_font']
        self.font.setText(tr('Lettering font: {}').format(Path(font).stem) if font else tr('Use your own lettering font…'))
        self.font_reset.setVisible(bool(target and font))
        if self.worker is not None:
            return
        self.install.setVisible(bool(target) and not ready)
        self.install.setEnabled(setup.supported())
        if target and not ready:
            self.install.setText(tr('Set up translator ({} MB download)').format(setup.download_size(self.root, target)))
        if not setup.supported():
            self.status.setText(tr('The translator is not available for this computer.'))
        elif not target:
            self.status.setText(tr('Translates English pages on this computer. Free, with no account.'))
        elif not ready:
            self.status.setText(tr('One-time setup. Afterwards it works without internet.'))
        else:
            self.status.setText(tr('Machine translation. Check the preview, since mistakes are likely.'))

    def _target_changed(self, *_args):
        self.original.blockSignals(True)
        self.original.setChecked(False)
        self.original.blockSignals(False)
        self.refresh()
        self.changed.emit()

    def _names_changed(self):
        value = self.names.text().strip()
        if value != self._names:
            self._names = prefs['translation_names'] = value
            self.changed.emit()

    def _pick_font(self):
        path, _filter = QFileDialog.getOpenFileName(self.d, tr('Use your own lettering font…'), prefs['translation_font'], 'Fonts (*.ttf *.otf)')
        if path:
            self._set_font(path)

    def _set_font(self, path):
        if path:
            try:
                ImageFont.truetype(path, 20)
            except (OSError, ValueError):
                self.status.setText(tr('That font could not be opened.'))
                return
        prefs['translation_font'] = path
        self.refresh()
        self.changed.emit()

    def _setup(self):
        if self.worker is not None:
            self.worker.requestInterruption()
            self.install.setEnabled(False)
            self.status.setText(tr('Cancelling…'))
            return
        target = self.target.currentData()
        if not target:
            return
        worker = self.worker = SetupWorker(self.root, target)
        _JOBS.add(worker)
        worker.progress.connect(self._progress)
        worker.succeeded.connect(lambda: self._settled(''))
        worker.failed.connect(lambda message: self._settled(message or None))
        worker.finished.connect(lambda w=worker: _JOBS.discard(w))
        self.d._retain_async_worker(worker)
        self.target.setEnabled(False)
        self.install.setText(tr('Cancel setup'))
        self._progress(0, 'tools')
        worker.start()

    def _progress(self, percent, stage):
        if self.worker is not None and not self.worker.isInterruptionRequested():
            self.status.setText(f'{percent}% · ' + tr(STAGES.get(stage, 'Installing the translator…')))

    def _settled(self, message):
        """An empty message is success and None is a cancelled setup."""
        if self.worker is None:
            return
        self.worker = None
        self.target.setEnabled(True)
        self.refresh()
        if message:
            self.status.setText(tr('Setup did not finish. Try again.') + ' ' + message)
            self.d.add_log('Translator setup: ' + message)
        elif message == '':
            self.changed.emit()

    def detach(self, *_args):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.requestInterruption()
