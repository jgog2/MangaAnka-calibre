"""Real-window behavior of the mailbox, with an in-memory source."""
from contextlib import nullcontext
import time
import unittest

from calibre_plugins.manganana.app.settings.config import prefs
from calibre_plugins.manganana.discovery import chapter_inbox_ui as ui
from calibre_plugins.manganana.discovery.saved_manga import favorite_key
from tests.rc_ui_behavior import dialog

UUID = 'a1c7c817-4e59-43b7-9365-09675a149a6f'


def bookmark(index=0):
    identity = UUID[:-1] + 'abcdef'[index]
    return dict(source_id='mangadex', source_name='MangaDex', id=identity, title=f'Fixture {index}',
                url=f'https://mangadex.org/title/{identity}')


class Source:
    source_id = 'mangadex'
    content_languages = ()

    def __init__(self, chapters=(), error=None):
        self.chapters, self.error, self.calls = list(chapters), error, []

    def operation_context(self):
        return nullcontext()

    def get_chapters(self, url, language):
        self.calls.append((url, language))
        if self.error:
            raise self.error
        return [dict(id=f'{language}-{n}', chapter=n, volume=None, title='') for n in self.chapters]


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.pause, ui.ChapterCheckWorker.pause = ui.ChapterCheckWorker.pause, 0
        self.addCleanup(setattr, ui.ChapterCheckWorker, 'pause', self.pause)

    def wait(self, inbox, app):
        limit = time.monotonic() + 10
        while inbox.worker is not None and time.monotonic() < limit:
            app.processEvents(); time.sleep(.005)
        self.assertIsNone(inbox.worker)

    def check(self, inbox, app, source, count=1):
        inbox.jobs = lambda force: [dict(key=favorite_key(bookmark(i)), row=bookmark(i), source=source, language='fr')
                                    for i in range(count)]
        inbox.start(force=True)
        self.wait(inbox, app)

    def prepare(self, window, count=1):
        inbox = window.chapter_inbox
        inbox.timer.stop()
        window.saved_manga.store._state.records = {favorite_key(bookmark(i)): bookmark(i) for i in range(count)}
        inbox.tracker.states.clear(); inbox.tracker.notices.clear(); inbox.tracker.languages.clear()
        return inbox

    def test_blue_dot_panel_and_read_state(self):
        with dialog() as (window, app):
            inbox = self.prepare(window)
            source = Source(['1', '2'])
            self.check(inbox, app, source)
            self.assertEqual(0, inbox.button.unread)
            source.chapters += ['3', '4']
            self.check(inbox, app, source)
            self.assertEqual(1, inbox.button.unread)
            image = inbox.button.grab().toImage()
            scale = image.devicePixelRatio()
            self.assertEqual(ui.UNREAD_BLUE.casefold(), image.pixelColor(int(9 * scale), int(9 * scale)).name())
            inbox.toggle_panel(); app.processEvents()
            self.assertEqual(1, len(inbox.panel.rows))
            self.assertIn('3–4', inbox.panel.rows[0].accessibleName())
            inbox.mark_read(); app.processEvents()
            self.assertEqual(0, inbox.button.unread)
            self.assertEqual(1, len(inbox.panel.rows))
            inbox.dismiss(inbox.panel.rows[0].identity); app.processEvents()
            self.assertEqual([], inbox.panel.rows)

    def test_opening_uses_chapter_mode_and_the_tracked_language(self):
        with dialog() as (window, app):
            inbox = self.prepare(window)
            source = Source(['1'])
            self.check(inbox, app, source); source.chapters.append('2'); self.check(inbox, app, source)
            opened = []
            window.saved_manga.open = opened.append
            window._set_workflow_mode('import')
            inbox.open(inbox.tracker.inbox()[0][0])
            self.assertEqual(('chapter', [bookmark()]), (window.workflow_mode, opened))
            self.assertEqual((bookmark()['url'], 'fr'), window._title_language)
            self.assertEqual(0, inbox.button.unread)

    def test_failing_source_is_left_alone_and_nothing_is_reported(self):
        with dialog() as (window, app):
            inbox = self.prepare(window, 5)
            source = Source(error=OSError('offline'))
            self.check(inbox, app, source, 5)
            self.assertEqual((2, 5, 0), (len(source.calls), inbox.problems, inbox.button.unread))

    def test_closing_the_window_stops_a_running_check(self):
        ui.ChapterCheckWorker.pause = 60
        with dialog() as (window, app):
            inbox = self.prepare(window, 3)
            source = Source(['1'])
            inbox.jobs = lambda force: [dict(key=favorite_key(bookmark(i)), row=bookmark(i), source=source, language='fr') for i in range(3)]
            inbox.start(force=True)
            worker = inbox.worker
            limit = time.monotonic() + 10
            while not source.calls and time.monotonic() < limit:
                app.processEvents()
            finished = []
            worker.finished.connect(lambda: finished.append(True))
            window._begin_close(); inbox.detach()
            while not finished and time.monotonic() < limit:
                app.processEvents(); time.sleep(.005)
            self.assertEqual(([True], 1), (finished, len(source.calls)))

    def test_automatic_checks_respect_the_preference_and_disabled_sources(self):
        with dialog() as (window, app):
            inbox = self.prepare(window)
            self.assertEqual(1, len(inbox.jobs(False)))
            previous = prefs['source_enabled']
            try:
                prefs['source_enabled'] = {'mangadex': False}
                self.assertEqual([], inbox.jobs(True))
                prefs['source_enabled'] = previous
                prefs['bookmark_auto_check'] = False
                inbox.start()
                self.assertIsNone(inbox.worker)
            finally:
                prefs['source_enabled'] = previous
                prefs['bookmark_auto_check'] = True


if __name__ == '__main__':
    unittest.main()
