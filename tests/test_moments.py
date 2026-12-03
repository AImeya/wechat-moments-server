"""Synthetic Android UI fixtures; these are NOT captured WeChat screenshots."""
import json
from pathlib import Path
import tempfile
import unittest

from lxml import etree
from PIL import Image

from moments.android import Android
from moments.__main__ import bind_profile, cycle, load_config
from moments.state import GapError, State, exclusive_lock
from moments.ui import Post, Profile, UIError, tree


PROFILE = {
    "feed_xpath": "//*[@resource-id='feed']",
    "menu_xpath": ".//*[@content-desc='评论']",
    "card_levels": 1,
    "author_xpath": ".//*[@resource-id='author']",
    "body_xpath": ".//*[@resource-id='body']",
    "media_xpath": "",
    "id_xpath": "",
    "like_xpath": "//*[@resource-id='action' and @text='赞']",
    "unlike_xpath": "//*[@resource-id='action' and @text='取消']",
    "comment_xpath": "//*[@resource-id='comment' and @text='评论']",
}


def xml(body="动态内容", age="1分钟前", likes="甲", popup=None, partial=False):
    root = etree.Element("hierarchy")
    window = etree.SubElement(root, "node", bounds="[0,0][720,1280]")
    etree.SubElement(window, "node", text="朋友圈")
    feed = etree.SubElement(window, "node", attrib={"resource-id": "feed", "scrollable": "true",
                                                   "class": "android.widget.ListView", "bounds": "[0,100][720,1280]"})
    card = etree.SubElement(feed, "node", bounds="[0,50][720,500]" if partial else "[0,150][720,500]")
    for rid, text in (("author", "张三"), ("body", body), ("time", age), ("likes", likes)):
        etree.SubElement(card, "node", attrib={"resource-id": rid, "text": text})
    etree.SubElement(card, "node", attrib={"content-desc": "评论", "bounds": "[620,350][680,390]"})
    if popup:
        menu = etree.SubElement(window, "node", bounds="[300,300][700,450]")
        etree.SubElement(menu, "node", attrib={"resource-id": "action", "text": popup, "bounds": "[400,350][500,390]"})
        etree.SubElement(menu, "node", attrib={"resource-id": "comment", "text": "评论", "bounds": "[500,350][600,390]"})
    return etree.tostring(root, encoding="unicode")


def post(key):
    return Post(key, "测试作者", "测试正文", (10, 10))


def config():
    return {"serial": "fake", "package": "com.tencent.mm", "max_pages": 3,
            "settle_seconds": 0, "action_delay_seconds": 0,
            "max_likes_per_cycle": 20, "max_attempts_per_24h": 20, "dry_run": False}


class ParsingTests(unittest.TestCase):
    def test_fingerprint_ignores_relative_time_likes_and_coordinates(self):
        profile = Profile(PROFILE)
        a = profile.read(xml())
        b = profile.read(xml(age="昨天", likes="甲乙丙").replace("[0,150][720,500]", "[0,200][720,550]"))
        self.assertEqual(a[0].key, b[0].key)

    def test_changed_content_is_a_different_post(self):
        profile = Profile(PROFILE)
        self.assertNotEqual(profile.read(xml())[0].key, profile.read(xml(body="新动态"))[0].key)

    def test_partial_cards_are_skipped(self):
        self.assertEqual(Profile(PROFILE).read(xml(partial=True)), [])

    def test_wrong_page_fails_closed(self):
        with self.assertRaises(UIError):
            Profile(PROFILE).read(xml().replace('text="朋友圈"', 'text="登录"'))

    def test_missing_menu_fails_closed(self):
        with self.assertRaises(UIError):
            Profile(PROFILE).read(xml().replace('content-desc="评论"', 'content-desc="其他"'))

    def test_ambiguous_author_fails_closed(self):
        with self.assertRaises(UIError):
            Profile(dict(PROFILE, author_xpath=".//*[@text]" )).read(xml())

    def test_oversized_card_ancestor_is_rejected(self):
        with self.assertRaises(UIError):
            Profile(dict(PROFILE, card_levels=2)).read(xml())

    def test_static_image_content_is_part_of_identity(self):
        root = tree(xml(body=""))
        card = root.xpath("//*[@resource-id='author']")[0].getparent()
        etree.SubElement(card, "node", attrib={"resource-id": "photo", "bounds": "[50,200][300,300]"})
        text = etree.tostring(root, encoding="unicode")
        image = Image.new("RGB", (720, 1280), "white")
        for x in range(50, 300):
            for y in range(200, 300):
                image.putpixel((x, y), (x % 256, x % 256, x % 256))
        profile = Profile(dict(PROFILE, media_xpath=".//*[@resource-id='photo']"))
        a = profile.read(text, image)[0]
        b = profile.read(text, Image.new("RGB", (720, 1280), "white"))[0]
        self.assertNotEqual(a.key, b.key)

    def test_empty_identity_skips_card(self):
        self.assertEqual(Profile(PROFILE).read(xml(body="")), [])


class StateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "state.db"
        self.state = State(self.path)

    def tearDown(self):
        self.state.close()
        self.directory.cleanup()

    def test_first_cycle_is_baseline_only(self):
        self.assertEqual(self.state.register([post("old")]), [])
        self.assertEqual(self.state.summary(), {"baseline": 1})

    def test_only_prefix_above_known_anchor_is_new(self):
        self.state.register([post("old")])
        pending = self.state.register([post("new"), post("old"), post("older-unseen")])
        self.assertEqual([p.key for p in pending], ["new"])
        self.assertNotIn("older-unseen", self.state.keys())

    def test_no_anchor_does_not_rebaseline_or_insert(self):
        self.state.register([post("old")])
        with self.assertRaises(GapError):
            self.state.register([post("maybe-new")])
        self.assertEqual(self.state.keys(), {"old"})

    def test_restart_preserves_pending(self):
        self.state.register([post("old")])
        self.state.register([post("new"), post("old")])
        self.state.close()
        self.state = State(self.path)
        self.assertEqual([p.key for p in self.state.register([post("new"), post("old")])], ["new"])

    def test_completed_post_is_never_queued_again(self):
        self.state.register([post("old")])
        self.state.register([post("new"), post("old")])
        self.state.complete("new", "liked")
        self.assertEqual(self.state.register([post("new"), post("old")]), [])

    def test_empty_scan_cannot_create_baseline(self):
        with self.assertRaises(GapError):
            self.state.register([])
        self.assertFalse(self.state.initialized)

    def test_duplicate_process_lock(self):
        path = Path(self.directory.name) / "worker.lock"
        with exclusive_lock(path):
            with self.assertRaises(RuntimeError):
                with exclusive_lock(path):
                    pass
        with exclusive_lock(path):
            pass

    def test_changed_profile_preserves_state_and_requires_intervention(self):
        path = Path(self.directory.name) / "profile.json"
        path.write_text(json.dumps(PROFILE))
        conf = dict(config(), profile=str(path))
        bind_profile(self.state, conf)
        self.state.register([post("old")])
        path.write_text(json.dumps(dict(PROFILE, body_xpath=".//*[@text]")))
        with self.assertRaises(UIError):
            bind_profile(self.state, conf)
        self.assertEqual(self.state.keys(), {"old"})


class FakeDevice:
    def __init__(self, liked=False):
        self.liked, self.opened, self.like_clicks, self.unlike_clicks = liked, False, 0, 0
        self.package = "com.tencent.mm"
        self.count = 1
        self.scroll = self

    def app_current(self):
        return {"package": self.package}

    def dump_hierarchy(self):
        return xml(popup=("取消" if self.liked else "赞") if self.opened else None)

    def __call__(self, **_kwargs):
        return self

    def toBeginning(self, **_kwargs):
        return True

    def backward(self, **_kwargs):
        return False

    def swipe(self, *_args, **_kwargs):
        pass

    def click(self, x, y):
        if (x, y) == (650, 370):
            self.opened = True
        elif self.opened and (x, y) == (450, 370):
            if self.liked:
                self.unlike_clicks += 1
            else:
                self.like_clicks += 1
            self.liked = not self.liked
            self.opened = False
        else:
            raise AssertionError(f"Unexpected click {(x, y)}")

    def press(self, key):
        assert key == "back"
        self.opened = False


class ActionTests(unittest.TestCase):
    def test_like_is_verified_and_menu_is_closed(self):
        device = FakeDevice()
        driver = Android(config(), Profile(PROFILE), device)
        key = driver.scan()[0].key
        self.assertEqual(driver.like(key), "liked")
        self.assertEqual(device.like_clicks, 1)
        self.assertFalse(device.opened)

    def test_already_liked_is_never_toggled(self):
        device = FakeDevice(liked=True)
        driver = Android(config(), Profile(PROFILE), device)
        key = driver.scan()[0].key
        self.assertEqual(driver.like(key), "already_liked")
        self.assertEqual(device.unlike_clicks, 0)
        self.assertTrue(device.liked)

    def test_wrong_foreground_app_prevents_clicks(self):
        device = FakeDevice()
        device.package = "other.app"
        with self.assertRaises(UIError):
            Android(config(), Profile(PROFILE), device).scan()
        self.assertEqual(device.like_clicks, 0)

    def test_menu_cannot_use_controls_from_the_whole_feed(self):
        root = tree(xml(popup="赞"))
        action = root.xpath("//*[@resource-id='action']")[0]
        feed = root.xpath("//*[@resource-id='feed']")[0]
        feed.append(action)
        with self.assertRaises(UIError):
            Android(config(), Profile(PROFILE), FakeDevice()).popup(root)

    def test_destructive_label_cannot_be_configured_as_like(self):
        root = tree(xml(popup="删除"))
        profile = Profile(dict(PROFILE, like_xpath="//*[@resource-id='action' and @text='删除']"))
        with self.assertRaises(UIError):
            Android(config(), profile, FakeDevice()).popup(root)

    def test_failed_like_does_not_report_success(self):
        class NoEffect(FakeDevice):
            def click(self, x, y):
                if self.opened and (x, y) == (450, 370):
                    self.opened = False
                else:
                    super().click(x, y)
        device = NoEffect()
        driver = Android(config(), Profile(PROFILE), device)
        key = driver.scan()[0].key
        with self.assertRaises(UIError):
            driver.like(key)
        self.assertFalse(device.liked)


class CycleTests(unittest.TestCase):
    def test_action_failure_preserves_pending_for_restart(self):
        class Driver:
            def scan(self, anchors=()):
                return [post("new"), post("old")]

            def like(self, key, before_click=None):
                raise UIError("verification failed after possible click")
        with tempfile.TemporaryDirectory() as directory:
            state = State(Path(directory) / "s.db")
            state.register([post("old")])
            with self.assertRaises(UIError):
                cycle(Driver(), state, config())
            self.assertEqual(state.summary(), {"baseline": 1, "pending": 1})
            state.close()

    def test_three_cycles_and_restart_do_not_repeat_likes(self):
        class Driver:
            posts = [post("old")]
            calls = []

            def scan(self, anchors=()):
                return self.posts

            def like(self, key, before_click=None):
                before_click()
                self.calls.append(key)
                return "liked"

        with tempfile.TemporaryDirectory() as directory:
            state = State(Path(directory) / "s.db")
            driver = Driver()
            self.assertEqual(cycle(driver, state, config())["liked"], 0)
            driver.posts = [post("new"), post("old")]
            self.assertEqual(cycle(driver, state, config())["liked"], 1)
            self.assertEqual(cycle(driver, state, config())["liked"], 0)
            state.close()
            state = State(Path(directory) / "s.db")
            self.assertEqual(cycle(driver, state, config())["liked"], 0)
            self.assertEqual(driver.calls, ["new"])
            state.close()

    def test_dry_run_does_not_consume_pending(self):
        class Driver:
            def scan(self, anchors=()):
                return [post("new"), post("old")]

            def like(self, key, before_click=None):
                raise AssertionError("dry_run must not click")

        with tempfile.TemporaryDirectory() as directory:
            state = State(Path(directory) / "s.db")
            state.register([post("old")])
            cycle(Driver(), state, dict(config(), dry_run=True))
            self.assertEqual(state.summary(), {"baseline": 1, "pending": 1})
            state.close()

    def test_config_rejects_string_false(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            conf = dict(config(), profile="p.json", database="d.sqlite", poll_seconds=120, dry_run="false")
            path.write_text(json.dumps(conf))
            with self.assertRaises(ValueError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()
