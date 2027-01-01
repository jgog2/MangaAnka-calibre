"""Title, description, status and genres of the chosen manga in the reader's language. Display only."""
import hashlib

from qt.core import QObject, QThread, pyqtSignal

from calibre_plugins.manganana.app.settings.reader_language import reader_language, supported
from calibre_plugins.manganana.books.imaging import translator_setup as setup
from calibre_plugins.manganana.books.imaging.local_translation import translate_text
from calibre_plugins.manganana.common.i18n import tr
from calibre_plugins.manganana.discovery.localized_titles import is_same_title, title_in
from calibre_plugins.manganana.metadata.description_text import normalize_description

# Order: Spanish, French, German.
VOCABULARY = {
    'ongoing': ('En curso', 'En cours', 'Laufend'), 'releasing': ('En curso', 'En cours', 'Laufend'),
    'complete': ('Completo', 'Terminé', 'Abgeschlossen'), 'completed': ('Completo', 'Terminé', 'Abgeschlossen'),
    'finished': ('Completo', 'Terminé', 'Abgeschlossen'), 'hiatus': ('En pausa', 'En pause', 'Pausiert'),
    'cancelled': ('Cancelado', 'Abandonné', 'Abgebrochen'), 'canceled': ('Cancelado', 'Abandonné', 'Abgebrochen'),
    'action': ('Acción', 'Action', 'Action'), 'adventure': ('Aventura', 'Aventure', 'Abenteuer'),
    'comedy': ('Comedia', 'Comédie', 'Komödie'), 'drama': ('Drama', 'Drame', 'Drama'),
    'fantasy': ('Fantasía', 'Fantastique', 'Fantasy'), 'historical': ('Histórico', 'Historique', 'Historisch'),
    'horror': ('Terror', 'Horreur', 'Horror'), 'martial arts': ('Artes marciales', 'Arts martiaux', 'Kampfkunst'),
    'mature': ('Adultos', 'Mature', 'Für Erwachsene'), 'adult': ('Adultos', 'Adulte', 'Für Erwachsene'),
    'music': ('Música', 'Musique', 'Musik'), 'mystery': ('Misterio', 'Mystère', 'Mystery'),
    'psychological': ('Psicológico', 'Psychologique', 'Psychologisch'), 'romance': ('Romance', 'Romance', 'Romanze'),
    'school life': ('Vida escolar', 'Vie scolaire', 'Schulleben'), 'sci-fi': ('Ciencia ficción', 'Science-fiction', 'Science-Fiction'),
    'slice of life': ('Vida cotidiana', 'Tranche de vie', 'Alltag'), 'sports': ('Deportes', 'Sport', 'Sport'),
    'supernatural': ('Sobrenatural', 'Surnaturel', 'Übernatürliches'), 'thriller': ('Suspense', 'Thriller', 'Thriller'),
    'tragedy': ('Tragedia', 'Tragédie', 'Tragödie'), 'mahou shoujo': ('Chicas mágicas', 'Magical girl', 'Magical Girl')}
_JOBS = set()


def term(value, language):
    """Genre names without an entry, such as Seinen, are the same everywhere."""
    row = VOCABULARY.get(str(value or '').strip().casefold())
    return row[('es', 'fr', 'de').index(language)] if row and language in ('es', 'fr', 'de') else value


class TextWorker(QThread):
    done = pyqtSignal(str, str)
    failed = pyqtSignal(str, str)

    def __init__(self, key, settings, text):
        super().__init__()
        self.key, self.settings, self.text = key, settings, text

    def check(self):
        if self.isInterruptionRequested():
            raise InterruptedError()

    def run(self):
        try:
            self.done.emit(self.key, translate_text(self.text, self.settings, self.check))
        except InterruptedError:
            pass
        except Exception as exc:
            self.failed.emit(self.key, str(exc)[:200] or type(exc).__name__)


class LocalizedDetails(QObject):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.d = dialog
        self.worker = None
        self.texts, self.problems = {}, set()
        self.installed = False
        dialog.translation_controls.updated.connect(self._translator_changed)
        dialog.finished.connect(self.stop)

    def _siblings(self, md):
        """Search listings of the same manga, whose MangaDex entry may hold local texts."""
        chosen = self.d.workflow_state.selected_provider_record or {}
        titles = [value for value in (md.get('title'), chosen.get('title')) if value]
        return [md, chosen, *(row for row in self.d._search_content_results if any(is_same_title(row, title) for title in titles))]

    def localize(self, md):
        language = reader_language()
        if not md or language == 'en':
            return md
        shown = dict(md)
        rows = self._siblings(md)
        title = next((found for row in rows for found in (
            title_in(dict(structured_titles=row.get('structured_titles') or row.get('titles')), language),) if found), '')
        if title:
            shown['title'] = title
        shown['status'] = term(md.get('status'), language)
        shown['tags'] = [term(tag, language) for tag in md.get('tags') or ()]
        official = next((text for row in rows for code, text in (row.get('descriptions') or {}).items()
                         if supported(code) == language and text), '')
        if official:
            shown['description'] = official
        else:
            original = normalize_description(md.get('description') or md.get('work_description'))
            if original:
                shown['description'] = self._translated(original, language)
        return shown

    def _translated(self, text, language):
        controls = self.d.translation_controls
        key = hashlib.sha1((language + text).encode('utf-8')).hexdigest()
        if key in self.texts:
            return self.texts[key] + '\n\n(' + tr('Machine translation') + ')'
        if setup.installed(controls.root, language) and key not in self.problems and (
                self.worker is None or self.worker.key != key):
            self.stop()
            worker = self.worker = TextWorker(key, (controls.root, language, controls.names, controls.minor), text[:6000])
            _JOBS.add(worker)
            worker.done.connect(self._done)
            worker.failed.connect(self._failed)
            worker.finished.connect(lambda w=worker: self._finished(w))
            self.d._retain_async_worker(worker)
            worker.start()
        return text

    def _done(self, key, text):
        if len(self.texts) > 100:
            self.texts.clear()
        self.texts[key] = text
        if not self.d._closing:
            self.d._refresh_hero()

    def _failed(self, key, message):
        self.problems.add(key)
        self.d.add_log('Description translation: ' + message)

    def _finished(self, worker):
        _JOBS.discard(worker)
        if self.worker is worker:
            self.worker = None

    def _translator_changed(self):
        """A finished download can also translate the description on screen."""
        installed = setup.installed(self.d.translation_controls.root, reader_language())
        if installed and not self.installed and self.d.loaded_metadata and not self.d._closing:
            self.installed = True
            self.d._refresh_hero()
        self.installed = installed

    def stop(self, *_args):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.requestInterruption()
