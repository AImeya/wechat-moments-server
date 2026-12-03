import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from moments.linux import Linux, map_point, post_key
from moments.linux_cli import load_config
from moments.ui import UIError


class NativeIdentityTests(unittest.TestCase):
    def test_aging_does_not_create_another_post(self):
        a = "author test\n\u200bcaption Contain 1 image(s) 1 hour(s) ago "
        b = "author test\ncaption Contain 1 image(s) 2 hour(s) ago "
        self.assertEqual(post_key(a), post_key(b))
        self.assertEqual(post_key(a), post_key("author test caption Contain 1 image(s) Yesterday "))

    def test_footer_and_comment_rows_are_not_posts(self):
        for label in ("", "Comments", "余下0条", "This content is no longer visible"):
            self.assertIsNone(post_key(label))

    def test_time_words_inside_body_are_preserved(self):
        a = "author remember 1 hour(s) ago Just now"
        b = "author remember 2 hour(s) ago Just now"
        self.assertNotEqual(post_key(a), post_key(b))

    def test_real_fractional_dpi_coordinates(self):
        self.assertEqual(map_point((174, 64, 880, 640), (181, 67, 917, 667), (205, 323)), (213, 337))

    def test_inconsistent_window_geometry_is_rejected(self):
        with self.assertRaises(UIError):
            map_point((0, 0, 880, 640), (0, 0, 1280, 720), (205, 323))

    def test_real_cancel_label_requires_comment_in_same_menu(self):
        class Button:
            def __init__(self, name, parent):
                self.name, self.parent = name, parent
            def getRoleName(self):
                return "push button"
        driver = Linux.__new__(Linux)
        driver.walk = lambda nodes: iter(nodes)
        driver.visible = lambda node: True
        parent = object()
        cancel, comment = Button("Cancel", parent), Button("Comment", parent)
        self.assertIs(driver.popup([cancel, comment]), cancel)
        comment.parent = object()
        with self.assertRaises(UIError):
            driver.popup([cancel, comment])

    def test_native_account_directories_cannot_be_mixed(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory) / "one", Path(directory) / "two"
            (a / ".xwechat" / "wxid_test_one").mkdir(parents=True)
            (b / ".xwechat" / "wxid_test_two").mkdir(parents=True)
            with patch("moments.linux.Path.home", return_value=a):
                first = Linux.identity()
            with patch("moments.linux.Path.home", return_value=b):
                second = Linux.identity()
            self.assertNotEqual(first, second)
            (a / ".xwechat" / "wxid_test_two").mkdir()
            with patch("moments.linux.Path.home", return_value=a):
                with self.assertRaises(UIError):
                    Linux.identity()

    def test_invalid_native_budgets_and_timing_are_rejected(self):
        config = json.loads((Path(__file__).parents[1] / "native/config.example.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            for name, value in (("max_attempts_per_24h", True), ("max_pages", 1.5),
                                ("poll_seconds", float("nan")), ("settle_seconds", -1),
                                ("dry_run", "false")):
                with self.subTest(name=name, value=value):
                    path.write_text(json.dumps(dict(config, **{name: value})), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        load_config(path)

    def test_comment_footer_does_not_end_the_timeline_scan(self):
        driver = Linux.__new__(Linux)
        driver.config = {"max_pages": 3}
        driver.refresh = Mock()
        driver.popup = Mock(return_value=None)
        driver.rect = lambda node: (0, node.y, 400, 100)
        footer = SimpleNamespace(name="余下0条")
        first, second = SimpleNamespace(y=200), SimpleNamespace(y=100)
        driver.page = Mock(side_effect=[
            (object(), [footer], [("new", first)]),
            (object(), [], [("anchor", second)])
        ])
        driver.wheel = Mock()
        self.assertEqual([p.key for p in driver.scan(anchors={"anchor"})], ["new", "anchor"])
        driver.wheel.assert_called_once()


if __name__ == "__main__":
    unittest.main()
