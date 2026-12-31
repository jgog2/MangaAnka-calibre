"""Offline translation controls in Book Customization, including one-time setup."""
import re
from pathlib import Path

from PIL import ImageFont
from qt.core import QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QObject, QPlainTextEdit, QPushButton, QThread, QTimer, QToolButton, QVBoxLayout, QWidget, Qt, pyqtSignal
from calibre.constants import config_dir
from calibre_plugins.manganana.app.settings.config import prefs
from calibre_plugins.manganana.books.imaging import translator_setup as setup
from calibre_plugins.manganana.common.i18n import tr
from calibre_plugins.manganana.discovery.character_names import find_names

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


class NamesWorker(QThread):
    """Look up the characters of each series. Only titles or AniList ids are sent."""
    found = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, series):
        super().__init__()
        self.series = series

    def check(self):
        if self.isInterruptionRequested():
            raise InterruptedError()

    def run(self):
        try:
            results = [find_names(titles, series_id, self.check) for titles, series_id in self.series[:5]]
            self.check()
            self.found.emit([row for row in results if row])
        except InterruptedError:
            pass
        except Exception as exc:
            self.failed.emit(str(exc)[:200] or type(exc).__name__)


def split_names(text):
    return tuple(dict.fromkeys(name.strip() for name in re.split('[,\n]', text) if re.search('[A-Za-z]', name)))


class TranslationControls(QObject):
    changed = pyqtSignal()          # Settings that alter pages.
    compared = pyqtSignal()         # Preview-only original toggle.

    def __init__(self, dialog, layout):
        super().__init__(dialog)
        self.d = dialog
        self.worker = self.lookup = None
        self.key, self.series, self._tried = '', (), set()
        self.root = translator_root()
        self.target = QComboBox()
        self.target.addItem(tr('Off'), '')
        for label, code in (('Français', 'fr'), ('Deutsch', 'de'), ('Español', 'es')):
            self.target.addItem('English → ' + label, code)
        self.install = QPushButton()
        self.install.setAutoDefault(False)
        self.install.clicked.connect(self._setup)
        self.original = QCheckBox(tr('Show original in preview only'))
        self.advanced = QToolButton()
        self.advanced.setText(tr('Advanced options'))
        self.advanced.setCheckable(True)
        self.advanced.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced.setArrowType(Qt.ArrowType.RightArrow)
        self.advanced.setStyleSheet('QToolButton{border:none;background:transparent;padding:4px 0;}')
        self.advanced.toggled.connect(self._toggle_advanced)
        self.panel = QWidget()
        inner = QVBoxLayout(self.panel)
        inner.setContentsMargins(0, 0, 0, 0)
        self.names_label = QLabel(tr('Do not translate'))
        self.find = QPushButton(tr('Find names'))
        self.find.setAutoDefault(False)
        self.find.setToolTip(tr('Looks up this series on AniList. Only the title is sent.'))
        self.find.clicked.connect(self._find_names)
        self.names = QPlainTextEdit()
        self.names.setFixedHeight(76)
        self.names.setTabChangesFocus(True)
        self.names.setPlaceholderText('Guts, Griffith, Casca')
        self.names.setToolTip(tr('Characters, places and attacks to leave untranslated. Separate them with commas.'))
        self.names_note = QLabel()
        self.names_note.setWordWrap(True)
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(1200)
        self._typing.timeout.connect(self._names_changed)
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
        row = QHBoxLayout()
        row.addWidget(self.names_label, 1)
        row.addWidget(self.find)
        inner.addLayout(row)
        inner.addWidget(self.names)
        inner.addWidget(self.names_note)
        row = QHBoxLayout()
        row.addWidget(self.font, 1)
        row.addWidget(self.font_reset)
        inner.addLayout(row)
        layout.addWidget(self.advanced)
        layout.addWidget(self.panel)
        layout.addWidget(self.status)
        self._names = ()
        self.target.currentIndexChanged.connect(self._target_changed)
        self.original.toggled.connect(lambda _on: self.compared.emit())
        self.names.textChanged.connect(self._typing.start)
        dialog.finished.connect(self.detach)
        self.refresh()

    def settings(self):
        target = self.target.currentData()
        if not target:
            return None
        font = prefs['translation_font']
        return self.root, target, self._names, font if font and Path(font).is_file() else ''

    def ready(self):
        target = self.target.currentData()
        return bool(target) and setup.installed(self.root, target)

    def refresh(self):
        target = self.target.currentData()
        ready = self.ready()
        self.original.setEnabled(ready)
        for widget in (self.original, self.advanced):
            widget.setVisible(bool(target))
        self.panel.setVisible(bool(target) and self.advanced.isChecked())
        font = prefs['translation_font']
        self.font.setText(tr('Lettering font: {}').format(Path(font).stem) if font else tr('Use your own lettering font…'))
        self.font_reset.setVisible(bool(font))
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
            self.status.setText(tr('Experimental machine translation. Check the preview, since mistakes are likely.'))

    def _toggle_advanced(self, shown):
        self.advanced.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        self.panel.setVisible(shown and bool(self.target.currentData()))

    def _target_changed(self, *_args):
        self.original.blockSignals(True)
        self.original.setChecked(False)
        self.original.blockSignals(False)
        self.refresh()
        self._auto_find()
        self.changed.emit()

    def use_series(self, key, series):
        """Show the names saved for these books. series holds (titles, AniList id) pairs."""
        if key == self.key:
            self._auto_find()
            return
        self.commit()
        self._stop_lookup()
        self.key, self.series = key, tuple(series)
        saved = self._saved().get(key) or {}
        self._names = split_names(saved.get('names') or '')
        self._show_names()
        self._note(saved.get('source'))
        self.find.setEnabled(bool(self.series))
        self._auto_find()

    @staticmethod
    def _saved():
        saved = prefs['translation_series_names']
        return dict(saved) if isinstance(saved, dict) else {}

    def _save(self, source=None):
        saved = self._saved()
        previous = saved.pop(self.key, None) or {}
        saved[self.key] = dict(names=', '.join(self._names), source=previous.get('source', '') if source is None else source)
        prefs['translation_series_names'] = dict(list(saved.items())[-200:])

    def _show_names(self):
        self.names.blockSignals(True)
        self.names.setPlainText(', '.join(self._names))
        self.names.blockSignals(False)

    def _note(self, source):
        self.names_note.setText(tr('From AniList: {}').format(source) if source else '')

    def commit(self):
        """Apply typing that is still waiting for a pause."""
        if self._typing.isActive():
            self._typing.stop()
            self._names_changed()

    def _names_changed(self):
        value = split_names(self.names.toPlainText())
        if value != self._names:
            self._names = value
            self._save()
            self.changed.emit()

    def _auto_find(self):
        if (self.ready() and self.series and self.key not in self._tried and self.key not in self._saved()
                and self.lookup is None and prefs['search_enrichment']):
            self._find_names()

    def _find_names(self, *_args):
        if self.lookup is not None or not self.series:
            return
        self.commit()
        self._tried.add(self.key)
        worker = self.lookup = NamesWorker(self.series)
        _JOBS.add(worker)
        worker.found.connect(lambda rows, w=worker: self._found(w, rows))
        worker.failed.connect(lambda message, w=worker: self._found(w, None, message))
        worker.finished.connect(lambda w=worker: _JOBS.discard(w))
        self.d._retain_async_worker(worker)
        self.find.setEnabled(False)
        self.names_note.setText(tr('Looking up character names…'))
        worker.start()

    def _found(self, worker, rows, message=''):
        if worker is not self.lookup:
            return
        self.lookup = None
        self.find.setEnabled(True)
        if rows is None:
            self.names_note.setText(tr('Names could not be looked up. Try again or type them.'))
            self.d.add_log('Character names: ' + message)
            return
        if not any(names for _title, names in rows):
            self.names_note.setText(tr('No names found for this series. You can type them.'))
            return
        self.commit()
        known = {name.casefold() for name in self._names}
        added = {name.casefold(): name for _title, names in rows for name in names if name.casefold() not in known}
        source = ', '.join(title for title, names in rows if names)
        self._names += tuple(added.values())
        self._save(source)
        self._show_names()
        self._note(source)
        if added:
            self.changed.emit()

    def pause(self):
        """Names must not change once the book is being finalized."""
        self.commit()
        if self.lookup is not None:
            self._stop_lookup()
            self._tried.discard(self.key)
            self.find.setEnabled(True)
            self._note((self._saved().get(self.key) or {}).get('source'))

    def _stop_lookup(self):
        worker, self.lookup = self.lookup, None
        if worker is not None:
            worker.requestInterruption()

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
            self._auto_find()
            self.changed.emit()

    def detach(self, *_args):
        self.commit()
        self._stop_lookup()
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.requestInterruption()
