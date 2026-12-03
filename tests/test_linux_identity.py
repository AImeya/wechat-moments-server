from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from moments.linux import post_key
from moments.linux_identity import PostInstances, publication_window
from moments.state import State
from moments.ui import Post


class NativePublicationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "state.sqlite3"
        self.state = State(self.path)
        self.addCleanup(self.state.close)
        self.ids = PostInstances(self.path)
        self.old = datetime(2026, 11, 26, 19, 59).timestamp()
        self.now = datetime(2026, 11, 27, 10, 28).timestamp()
        clock = patch("moments.state.time.time", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.content = post_key("author repeated caption Just now")
        self.anchor = Post("other-older-post", "", "", ())

    def seed_old_like(self):
        with patch("moments.state.time.time", return_value=self.old):
            self.state.register([self.anchor])
            self.state.register([Post(self.content, "", "", ()), self.anchor])
            self.state.reserve(self.content, 20)
            self.state.complete(self.content, "liked")

    def test_same_caption_next_morning_is_new_without_resetting_old_like(self):
        self.seed_old_like()
        key = self.ids.resolve(self.content, publication_window("58 minute(s) ago", self.now))
        self.assertNotEqual(key, self.content)
        pending = self.state.register([Post(key, "", "", ()), self.anchor])
        self.assertEqual([p.key for p in pending], [key])
        self.assertEqual(self.state.summary(), {"baseline": 1, "liked": 1, "pending": 1})
        self.assertEqual(self.state.attempts_today(), 1)

    def test_minute_hour_and_calendar_aging_preserve_the_instance(self):
        self.seed_old_like()
        key = self.ids.resolve(self.content, publication_window("Just now", self.now))
        for observed, label in ((self.now + 120, "2 minute(s) ago"),
                                (self.now + 3900, "1 hour(s) ago"),
                                (datetime(2026, 11, 28, 11).timestamp(), "Yesterday")):
            with self.subTest(label=label):
                self.assertEqual(self.ids.resolve(self.content, publication_window(label, observed)), key)

    def test_restart_keeps_instance_and_does_not_create_pending_again(self):
        self.seed_old_like()
        key = self.ids.resolve(self.content, publication_window("Just now", self.now))
        self.state.register([Post(key, "", "", ()), self.anchor])
        self.state.reserve(key, 20)
        self.state.complete(key, "liked")
        reopened = PostInstances(self.path)
        later = reopened.resolve(self.content, publication_window("3 minute(s) ago", self.now + 180))
        self.assertEqual(later, key)
        self.assertEqual(self.state.register([Post(later, "", "", ()), self.anchor]), [])
        self.assertEqual(self.state.attempts_today(), 2)

    def test_two_clear_publication_windows_have_different_ids(self):
        first = self.ids.resolve(self.content, publication_window("Just now", self.now))
        second = self.ids.resolve(self.content, publication_window("Just now", self.now + 3600))
        self.assertNotEqual(first, second)

    def test_legacy_old_post_does_not_get_a_new_identity(self):
        self.seed_old_like()
        key = self.ids.resolve(self.content, publication_window("Yesterday", self.now))
        self.assertEqual(key, self.content)
        self.assertEqual(self.state.register([Post(key, "", "", ()), self.anchor]), [])

    def test_ambiguous_day_label_is_skipped_instead_of_reassigned(self):
        self.ids.resolve(self.content, publication_window("Just now", self.now))
        self.ids.resolve(self.content, publication_window("Just now", self.now + 600))
        tomorrow = datetime(2026, 11, 28, 11).timestamp()
        self.assertIsNone(self.ids.resolve(self.content, publication_window("Yesterday", tomorrow)))
        with self.state.db:
            self.assertEqual(self.state.db.execute("SELECT count(*) FROM native_post_instances").fetchone()[0], 2)

    def test_calendar_year_and_invalid_dates(self):
        new_year = datetime(2027, 1, 1, 12).timestamp()
        low, high = publication_window("12-31", new_year)
        self.assertEqual(datetime.fromtimestamp(low).date(), datetime(2026, 12, 31).date())
        self.assertLess(high, new_year)
        self.assertIsNone(publication_window("2027-02-31", new_year))
        self.assertIsNone(publication_window("2027-01-02", new_year))
        self.assertIsNone(publication_window("unrecognized", new_year))

    def test_yesterday_with_time_is_a_bounded_interval(self):
        low, high = publication_window("Yesterday 09:30", self.now)
        actual = datetime(2026, 11, 26, 9, 30).timestamp()
        self.assertLessEqual(low, actual)
        self.assertGreaterEqual(high, actual)
        self.assertLess(high - low, 300)


if __name__ == "__main__":
    unittest.main()
