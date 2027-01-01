"""One switch that translates English pages into the reader's language."""
from pathlib import Path

from qt.core import QCheckBox, QLabel, QObject, QThread, QTimer, pyqtSignal
from calibre.constants import config_dir
from calibre_plugins.manganana.app.settings.config import prefs
from calibre_plugins.manganana.app.settings.reader_language import language_name, reader_language
from calibre_plugins.manganana.books.imaging import translator_setup as setup
from calibre_plugins.manganana.books.imaging.local_translation import Pace, duration
from calibre_plugins.manganana.common.i18n import tr
from calibre_plugins.manganana.discovery.character_names import find_names

STAGES = {'tools': 'Downloading setup tools…', 'reading': 'Downloading text recognition…',
          'runtime': 'Installing the translator…', 'language': 'Downloading the language…', 'done': 'Finishing…'}
NAMES_WAIT = 9000       # Milliseconds before translating without the names.
# A cancelled setup can outlive its window until the current step stops.
_JOBS = set()


def translator_root():
    return str(Path(config_dir) / 'plugins' / 'MangaAnka-translator')


def time_needed():
    """An honest wait: measured here when possible, otherwise a cautious guess."""
    if Pace.seconds and abs(Pace.seconds - prefs['translation_seconds_per_page']) > .1:
        prefs['translation_seconds_per_page'] = round(Pace.seconds, 2)
    seconds = prefs['translation_seconds_per_page'] or Pace.guess
    if seconds:
        return tr('Translating a 200-page volume takes about {} on this computer.').format(duration(200 * seconds))
    return tr('A volume usually takes 2 to 10 minutes, longer on older computers.')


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


class TranslationControls(QObject):
    """Shared by the offer beside a manga and the switch in Book Customization."""
    changed = pyqtSignal()          # Settings that alter pages.
    compared = pyqtSignal()         # Preview-only original toggle.
    updated = pyqtSignal()          # Anything a caption shows.

    def __init__(self, dialog, layout):
        super().__init__(dialog)
        self.d = dialog
        self.worker = self.lookup = None
        self.offered = False
        self.key, self.series = '', ()
        self.names, self.minor = (), ()
        self.progress, self.error = '', ''
        self.root = translator_root()
        self.switch = QCheckBox()
        self.original = QCheckBox(tr('Show original in preview only'))
        self.status = QLabel()
        self.status.setWordWrap(True)
        for widget in (self.switch, self.original, self.status):
            layout.addWidget(widget)
        self.switch.toggled.connect(self._toggled)
        self.original.toggled.connect(lambda _on: self.compared.emit())
        self._patience = QTimer(self)
        self._patience.setSingleShot(True)
        self._patience.setInterval(NAMES_WAIT)
        self._patience.timeout.connect(lambda: self._found(self.lookup, None, 'timeout'))
        dialog.finished.connect(self.detach)
        self.refresh()

    # ------------------------------------------------------------ state

    def target(self):
        return reader_language()

    def on(self):
        return self.offered and self.switch.isChecked()

    def settings(self):
        return (self.root, self.target(), self.names, self.minor) if self.on() else None

    def ready(self):
        return self.on() and setup.installed(self.root, self.target())

    def waiting(self):
        """Names are about to arrive; translating now would only be repeated."""
        return self.lookup is not None

    def caption(self):
        name = language_name(self.target())
        if self.error:
            return self.error
        if self.on() and self.progress:
            return tr('Getting the translator ready. You can keep going.') + ' ' + self.progress
        if self.on():
            return tr('The English pages will be translated into {}. Some lines will be wrong.').format(name) + ' ' + time_needed()
        return tr('Only available in English here. MangaAnkā can translate it. Experimental, so expect mistakes.')

    def action(self):
        """Label for the button that turns translation on."""
        text = tr('Translate into {}').format(language_name(self.target()))
        size = 0 if setup.installed(self.root, self.target()) else setup.download_size(self.root, self.target())
        return text + (' · ' + tr('{} MB download, once').format(size) if size else '')

    def refresh(self):
        self.switch.setText(tr('Translate into {}').format(language_name(self.target())))
        self.original.setVisible(self.ready())
        self.status.setText(self.caption())
        self.updated.emit()

    # ------------------------------------------------------------ actions

    def offer(self, offered, key, series):
        """A manga was chosen. Another manga starts without translation."""
        offered = bool(offered and setup.supported())
        if key == self.key and offered == self.offered:
            return
        self._stop_lookup()
        self.offered, self.key, self.series = offered, key, tuple(series)
        self.names, self.minor, self.error = (), (), ''
        for box in (self.switch, self.original):
            box.blockSignals(True)
            box.setChecked(False)
            box.blockSignals(False)
        self._cancel_setup()
        self.refresh()
        self.changed.emit()

    def set_on(self, on):
        self.switch.setChecked(bool(on))

    def _toggled(self, on):
        self.error = ''
        if on:
            if not setup.installed(self.root, self.target()):
                self._setup()
            self._find_names()
        else:
            self._cancel_setup()
            self._stop_lookup()
        self.refresh()
        self.changed.emit()

    def _setup(self):
        if self.worker is not None:
            return
        worker = self.worker = SetupWorker(self.root, self.target())
        _JOBS.add(worker)
        worker.progress.connect(lambda percent, stage, w=worker: self._progress(w, percent, stage))
        worker.succeeded.connect(lambda w=worker: self._settled(w, None))
        worker.failed.connect(lambda message, w=worker: self._settled(w, message))
        worker.finished.connect(lambda w=worker: _JOBS.discard(w))
        self.d._retain_async_worker(worker)
        self._progress(worker, 0, 'tools')
        worker.start()

    def _progress(self, worker, percent, stage):
        if worker is self.worker:
            self.progress = f'{percent}% · ' + tr(STAGES.get(stage, 'Installing the translator…'))
            self.refresh()

    def _settled(self, worker, message):
        if worker is not self.worker:
            return
        self.worker, self.progress = None, ''
        if message is not None:
            self.switch.blockSignals(True)
            self.switch.setChecked(False)
            self.switch.blockSignals(False)
            self._stop_lookup()
            if message:
                self.error = tr('The translator could not be installed. Try again.') + ' ' + message
                self.d.add_log('Translator setup: ' + message)
        self.refresh()
        self.changed.emit()

    def _cancel_setup(self):
        worker, self.worker = self.worker, None
        self.progress = ''
        if worker is not None:
            worker.requestInterruption()

    # ------------------------------------------------------------ names

    def _find_names(self):
        if self.lookup is not None or self.names or not self.series or not prefs['search_enrichment']:
            return
        worker = self.lookup = NamesWorker(self.series)
        _JOBS.add(worker)
        worker.found.connect(lambda rows, w=worker: self._found(w, rows))
        worker.failed.connect(lambda message, w=worker: self._found(w, None, message))
        worker.finished.connect(lambda w=worker: _JOBS.discard(w))
        self.d._retain_async_worker(worker)
        self._patience.start()
        worker.start()

    def _found(self, worker, rows, message=''):
        if worker is None or worker is not self.lookup:
            return
        self._stop_lookup()
        if rows is None:
            self.d.add_log('Character names were not found; names may be translated. ' + message)
        else:
            self.names = tuple(dict.fromkeys(name for row in rows for name in row[1]))
            self.minor = tuple(dict.fromkeys(name for row in rows for name in row[2]))
            self.d.add_log(f'Protecting {len(self.names) + len(self.minor)} character names.')
        self.refresh()
        self.changed.emit()

    def _stop_lookup(self):
        worker, self.lookup = self.lookup, None
        self._patience.stop()
        if worker is not None:
            worker.requestInterruption()

    def pause(self):
        """Names must not change once the book is being finalized."""
        self._stop_lookup()

    def detach(self, *_args):
        self._stop_lookup()
        self._cancel_setup()
