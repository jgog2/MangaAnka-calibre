"""Baseline, alternate-release, outage and persistence rules for chapter notices."""
import json
from pathlib import Path
import tempfile
import unittest

from calibre_plugins.manganana.discovery.chapter_tracking import (
    CHECK_INTERVAL, RETRY_INTERVAL, ChapterTracker, summary)

LISTING = dict(source_id='mangadex', source_name='MangaDex', title='Fixture')


def row(number, identity=None, volume=None, **extra):
    return dict(id=identity or f'id-{volume}-{number}', chapter=number, volume=volume, title='', **extra)


class TrackingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tracker = ChapterTracker(self.root)

    def check(self, rows, now=1000, language='en', key='a'):
        return self.tracker.record(key, language, LISTING, rows, now)

    def test_first_check_is_silent_then_only_new_chapters_are_reported(self):
        self.assertEqual(0, self.check([row('1'), row('2')]))
        self.assertEqual(0, self.tracker.unread())
        self.assertEqual(2, self.check([row('1'), row('2'), row('2.5'), row('3')], 2000))
        self.assertEqual(['2.5', '3'], [c['number'] for c in self.tracker.inbox()[0][1]['chapters']])
        self.assertEqual(0, self.check([row('1'), row('2'), row('2.5'), row('3')], 3000))

    def test_alternate_releases_and_later_volume_numbers_are_not_new(self):
        self.check([row('1', 'x', 1), row('2', 'y')])
        self.assertEqual(0, self.check([row('1', 'other', 1), row('2.0', 'z'), row('02', 'y', 1)], 2000))
        self.assertEqual(1, self.check([row('3', 'p'), row('3', 'q')], 3000))

    def test_numbering_that_restarts_each_volume(self):
        first = [row('1', volume=1), row('2', volume=1), row('1', volume=2)]
        self.check(first)
        self.assertEqual(1, self.check(first + [row('2', volume=2)], 2000))
        self.assertEqual(0, self.check(first + [row('2', 'again', volume=2)], 3000))

    def test_unnumbered_specials_use_their_identity(self):
        self.check([row('1'), row('', 'extra-1')])
        self.assertEqual(1, self.check([row('1'), row('', 'extra-1'), row('', 'extra-2')], 2000))

    def test_empty_and_partial_responses_never_cause_a_flood(self):
        self.assertEqual(0, self.check([]))
        self.assertEqual(0, self.check([row(str(i)) for i in range(50)], 2000))
        self.assertEqual(0, self.check([], 3000))
        self.assertEqual(0, self.check([row('1')], 4000))
        self.assertEqual(0, self.check([row(str(i)) for i in range(50)], 5000))

    def test_languages_are_independent(self):
        self.check([row('1')])
        self.assertEqual(0, self.check([row('1', 'fr1'), row('2', 'fr2')], 2000, 'fr'))
        self.assertEqual(1, self.check([row('1'), row('2')], 3000))
        self.assertEqual('en', self.tracker.inbox()[0][1]['language'])

    def test_unread_notices_accumulate_and_read_notices_are_replaced(self):
        self.check([row('1')])
        self.check([row('1'), row('2')], 2000)
        self.check([row('1'), row('2'), row('3')], 3000)
        identity, notice = self.tracker.inbox()[0]
        self.assertEqual((2, True), (notice['count'], notice['unread']))
        self.tracker.mark_read(identity)
        self.check([row('4')], 4000)
        self.assertEqual(['4'], [c['number'] for c in self.tracker.inbox()[0][1]['chapters']])

    def test_state_survives_restart_and_removed_bookmarks_are_forgotten(self):
        self.check([row('1')]); self.check([row('1'), row('2')], 2000)
        self.check([row('1')], 2000, key='b')
        self.tracker.set_language('a', 'fr')
        self.tracker.save()
        again = ChapterTracker(self.root)
        self.assertEqual((1, 'fr'), (again.unread(), again.language('a', 'en')))
        self.assertEqual(0, again.record('a', 'en', LISTING, [row('1'), row('2')], 3000))
        again.keep_only({'b'}); again.save()
        final = ChapterTracker(self.root)
        self.assertEqual((0, ['b|en']), (final.unread(), list(final.states)))

    def test_schedule(self):
        due = self.tracker.due
        self.assertTrue(due('a', 'en', 1000))
        self.tracker.attempted('a', 'en', 1000)
        self.assertFalse(due('a', 'en', 1001))
        self.assertTrue(due('a', 'en', 1000 + RETRY_INTERVAL))
        self.check([row('1')], 5000)
        self.assertFalse(due('a', 'en', 5000 + CHECK_INTERVAL - 1))
        self.assertTrue(due('a', 'en', 5000 + CHECK_INTERVAL))
        self.assertTrue(due('a', 'en', 5001, force=True))
        self.assertTrue(due('a', 'en', 10))

    def test_damaged_file_is_set_aside_and_newer_file_is_untouched(self):
        self.tracker.path.parent.mkdir(parents=True, exist_ok=True)
        self.tracker.path.write_text('{broken')
        self.assertTrue(ChapterTracker(self.root).warning)
        self.assertEqual('{broken', self.tracker.path.with_suffix('.damaged.json').read_text())
        newer = json.dumps(dict(version=99))
        self.tracker.path.write_text(newer)
        tracker = ChapterTracker(self.root)
        tracker.attempted('a', 'en', 1); tracker.save()
        self.assertEqual(newer, self.tracker.path.read_text())

    def test_summary(self):
        chapters = [dict(number=n, title=t) for n, t in (('101', ''), ('102', ''), ('103', ''), ('104.5', ''), ('106', ''), ('', 'Extra'))]
        self.assertEqual('101–103, 104.5, 106, Extra', summary(chapters))


if __name__ == '__main__':
    unittest.main()
