import contextlib
import io
import json
import logging
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from lxml import etree
from moments.__main__ import cycle, load_config, main
from moments.android import Android, Restriction
from moments.calibrate import selector
from moments.state import State
from moments.ui import Profile, UIError, tree
from test_moments import FakeDevice, PROFILE, config, post, xml


class ReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.path = self.base / "state.db"
        self.conf = dict(config(), max_attempts_per_24h=1)

    def state(self):
        state = State(self.path)
        self.addCleanup(state.close)
        return state

    def test_dropped_connection_consumes_budget_and_survives_restart(self):
        state = self.state()
        state.register([post("old")])
        driver = Mock()
        driver.scan.return_value = [post("new"), post("old")]
        def lost_connection(key, before_click):
            before_click()
            raise ConnectionError("outcome unknown")
        driver.like.side_effect = lost_connection
        with self.assertRaises(ConnectionError):
            cycle(driver, state, self.conf)
        state.close()
        reopened = self.state()
        self.assertTrue(cycle(driver, reopened, self.conf)["limit_reached"])
        self.assertEqual(driver.scan.call_count, 1)
        self.assertEqual(reopened.summary()["unconfirmed"], 1)
        with patch("moments.state.time.time", return_value=10**10):
            self.assertEqual(cycle(driver, reopened, self.conf)["liked"], 0)
        self.assertEqual(driver.like.call_count, 1)

    def test_already_liked_does_not_use_budget_or_count_as_click(self):
        state = self.state()
        state.register([post("old")])
        driver = Mock()
        driver.scan.return_value = [post("new"), post("old")]
        driver.like.return_value = "already_liked"
        report = cycle(driver, state, self.conf)
        self.assertEqual((report["already_liked"], report["liked"], state.attempts_today()), (1, 0, 0))

    def test_upgrade_counts_recent_successes_without_attempt_table(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE posts(key TEXT PRIMARY KEY,status TEXT,first_seen REAL,updated REAL)")
            db.execute("INSERT INTO posts VALUES('legacy','liked',0,100000)")
        state = self.state()
        with patch("moments.state.time.time", return_value=100001):
            self.assertEqual(state.attempts_today(), 1)
        with patch("moments.state.time.time", return_value=186401):
            self.assertEqual(state.attempts_today(), 0)

    def test_cap_applies_mid_cycle(self):
        state = self.state()
        state.register([post("old")])
        driver = Mock()
        driver.scan.return_value = [post("a"), post("b"), post("old")]
        def perform(key, before_click):
            before_click()
            return "liked"
        driver.like.side_effect = perform
        result = cycle(driver, state, self.conf)
        self.assertEqual((result["liked"], driver.like.call_count, state.attempts_today()), (1, 1, 1))
        self.assertEqual(state.summary()["pending"], 1)

    def test_budget_expires_from_click_time_even_if_verification_was_late(self):
        state = self.state()
        state.register([post("old")])
        state.register([post("new"), post("old")])
        with patch("moments.state.time.time", return_value=100000):
            state.reserve("new", 1)
        with patch("moments.state.time.time", return_value=100100):
            state.complete("new", "liked")
        with patch("moments.state.time.time", return_value=186401):
            self.assertEqual(state.attempts_today(), 0)

    def test_restriction_after_menu_opens_stops_before_like(self):
        class Restricted(FakeDevice):
            def dump_hierarchy(self):
                root = tree(super().dump_hierarchy())
                if self.opened:
                    etree.SubElement(root[0], "node", text="操作过于频繁，请稍后再试")
                return etree.tostring(root, encoding="unicode")
        device = Restricted()
        driver = Android(self.conf, Profile(PROFILE), device)
        reserve = Mock()
        with self.assertRaises(Restriction):
            driver.like(driver.scan()[0].key, before_click=reserve)
        self.assertEqual(device.like_clicks, 0)
        reserve.assert_not_called()

    def test_post_talking_about_verification_does_not_trip_guard(self):
        device = FakeDevice()
        device.dump_hierarchy = lambda: xml(body="微信提示安全验证怎么办？")
        driver = Android(self.conf, Profile(PROFILE), device)
        self.assertEqual(len(driver.scan()), 1)

    def test_warning_during_return_to_top_stops_further_gestures(self):
        device = FakeDevice()
        device.backward = Mock(return_value=True)
        def snapshot():
            root = tree(xml())
            if device.backward.called:
                etree.SubElement(root[0], "node", text="请完成验证")
            return etree.tostring(root, encoding="unicode")
        device.dump_hierarchy = snapshot
        device.swipe = Mock()
        with self.assertRaises(Restriction):
            Android(self.conf, Profile(PROFILE), device).scan()
        device.backward.assert_called_once()
        device.swipe.assert_not_called()

    def test_underlying_post_changed_before_click(self):
        class Reordered(FakeDevice):
            def dump_hierarchy(self):
                return xml(body="另一条动态" if self.opened else "目标动态", popup="赞" if self.opened else None)
        device = Reordered()
        driver = Android(self.conf, Profile(PROFILE), device)
        with self.assertRaises(UIError):
            driver.like(driver.scan()[0].key)
        self.assertEqual(device.like_clicks, 0)

    def test_stop_at_first_anchor_and_keep_pending_discoverable(self):
        device = FakeDevice()
        driver = Android(self.conf, Profile(PROFILE), device)
        key = driver.frame()[1][0].key
        with patch.object(driver, "advance") as advance:
            driver.scan(anchors={key})
            advance.assert_not_called()
        state = self.state()
        state.register([post(key)])
        self.assertIn(key, state.scan_anchors())
        state.register([post("more"), post(key)])
        self.assertFalse(state.scan_anchors())

    def test_cli_restart_honors_hold_and_resume_skips_backlog(self):
        config_path = self.base / "config.json"
        config_path.write_text(json.dumps(dict(self.conf, database=str(self.path), profile="p.json", poll_seconds=120)))
        (self.base / "p.json").write_text(json.dumps(PROFILE))
        state = self.state()
        state.register([post("old")])
        state.register([post("pending"), post("old")])
        device = Mock()
        device.scan.side_effect = Restriction("验证")
        def invoke(cmd):
            with patch.object(sys, "argv", ["moments", "--config", str(config_path), cmd]), \
                 patch("moments.__main__.RotatingFileHandler", return_value=logging.NullHandler()), \
                 patch("moments.__main__.signal.signal"), contextlib.redirect_stdout(io.StringIO()):
                return main()
        with patch("moments.__main__.Android", return_value=device) as connect:
            self.assertEqual(invoke("once"), 3)
            self.assertEqual(invoke("run"), 3)
            self.assertEqual(connect.call_count, 1)
            self.assertEqual(invoke("resume"), 3)
            self.assertTrue(state.hold_reason())
            device.scan.side_effect = None
            device.scan.return_value = [post("during-hold"), post("pending"), post("old")]
            self.assertEqual(invoke("resume"), 0)
            self.assertEqual(invoke("once"), 0)
            device.like.assert_not_called()
            self.assertIsNone(state.hold_reason())
            self.assertEqual(state.summary(), {"baseline": 2, "skipped": 1})

    def test_content_description_does_not_bind_calibration_to_one_author(self):
        first = tree('<node><node content-desc="Alice"/></node>')
        other = tree('<node><node content-desc="Bob"/></node>')
        self.assertEqual(other.xpath(selector(first[0], first))[0].get("content-desc"), "Bob")

    def test_old_config_gets_default_limit_and_rejects_invalid_time(self):
        path = self.base / "config.json"
        data = dict(self.conf, database="s.db", profile="p.json", poll_seconds=120)
        del data["max_attempts_per_24h"]
        path.write_text(json.dumps(data))
        self.assertEqual(load_config(path)["max_attempts_per_24h"], 20)
        data["poll_seconds"] = float("inf")
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            load_config(path)
