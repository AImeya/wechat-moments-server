"""AT-SPI adapter verified against native Linux Weixin 4.1.13.29."""
import hashlib
from pathlib import Path
import re
import subprocess
import time

from .android import Restriction
from .linux_identity import PostInstances, publication_window
from .ui import Post, UIError


TIME_SUFFIX = re.compile(
    r"\s+(?:Just now|\d+ (?:second|minute|hour|day)\(s\) ago|"
    r"Yesterday(?: \d{1,2}:\d{2})?|\d{1,2}-\d{1,2}(?: \d{1,2}:\d{2})?|"
    r"\d{4}-\d{1,2}-\d{1,2}(?: \d{1,2}:\d{2})?)\s*$", re.I)
UNLIKE_LABELS = {"Unlike", "Cancel"}


def post_key(label):
    match = TIME_SUFFIX.search(label)
    if not match:
        return None
    content = " ".join(label[:match.start()].replace("\u200b", "").split())
    return hashlib.sha256(content.encode()).hexdigest() if content else None


def map_point(logical, physical, point):
    x, y, width, height = logical
    px, py, pw, ph = physical
    if min(width, height, pw, ph) <= 0 or abs(pw / width - ph / height) > .03:
        raise UIError("窗口坐标比例不一致，停止操作")
    return round(px + (point[0] - x) * pw / width), round(py + (point[1] - y) * ph / height)


class Linux:
    def __init__(self, config):
        import pyatspi
        self.a = pyatspi
        self.config = config
        version = subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", "wechat"], text=True)
        if version.strip() != config["expected_version"]:
            raise UIError("微信版本与已验证版本不同，需要重新验证界面")
        self.account_hash = self.identity()
        self.instances = PostInstances(config["database"])

    def instance_key(self, label):
        content_key = post_key(label)
        if content_key is None:
            return None
        suffix = TIME_SUFFIX.search(label)
        window = publication_window(suffix[0], time.time())
        return self.instances.resolve(content_key, window) if window is not None else None

    @staticmethod
    def identity():
        accounts = sorted(p.name for p in (Path.home() / ".xwechat").glob("wxid_*") if p.is_dir())
        if len(accounts) != 1:
            raise UIError("每个 Linux 用户必须只登录一个微信账号；换号请使用新的独立实例")
        return hashlib.sha256(accounts[0].encode()).hexdigest()

    @staticmethod
    def walk(node):
        yield node
        for child in node:
            yield from Linux.walk(child)

    def rect(self, node):
        return tuple(node.queryComponent().getExtents(self.a.DESKTOP_COORDS))

    def visible(self, node):
        rect = self.rect(node)
        return rect[2] > 0 and rect[3] > 0 and node.getState().contains(self.a.STATE_SHOWING)

    def unique(self, nodes, description):
        nodes = list(nodes)
        if len(nodes) != 1:
            raise UIError(f"无法唯一定位{description}，停止操作")
        return nodes[0]

    def app(self):
        if self.identity() != self.account_hash:
            raise UIError("登录账号发生变化，保留原状态库并停止")
        return self.unique((a for a in self.a.Registry.getDesktop(0) if a.name == "wechat"), "微信进程")

    def button(self, root, names):
        return self.unique((n for n in self.walk(root) if n.getRoleName() == "push button"
                            and n.name in names and self.visible(n)), "按钮 " + "/".join(names))

    def point(self, point):
        main = self.unique((w for w in self.app() if w.name == "Weixin" and self.visible(w)), "微信主窗口")
        ids = subprocess.check_output(["xdotool", "search", "--onlyvisible", "--name", "^Weixin$"], text=True).split()
        window = self.unique(ids, "X11 微信窗口")
        raw = subprocess.check_output(["xdotool", "getwindowgeometry", "--shell", window], text=True)
        geometry = dict(line.split("=", 1) for line in raw.splitlines())
        physical = tuple(int(geometry[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
        result = map_point(self.rect(main), physical, point)
        screen = tuple(map(int, subprocess.check_output(["xdotool", "getdisplaygeometry"], text=True).split()))
        if not (0 <= result[0] < screen[0] and 0 <= result[1] < screen[1]):
            raise UIError("目标不在屏幕内，停止操作")
        return result

    def click_point(self, point):
        x, y = self.point(point)
        subprocess.run(["xdotool", "mousemove", "--sync", str(x), str(y), "click", "1"], check=True)
        time.sleep(self.config["settle_seconds"])

    def click(self, node):
        if not self.visible(node):
            raise UIError("目标控件不可见，停止操作")
        x, y, w, h = self.rect(node)
        self.click_point((x + w / 2, y + h / 2))

    def frame(self):
        app = self.app()
        frames = [w for w in app if self.visible(w)]
        if any(w.name not in ("Weixin", "Moments") for w in frames):
            raise UIError("微信存在其他窗口或验证弹窗，请人工处理")
        moments = [w for w in frames if w.name == "Moments"]
        if not moments:
            main = self.unique((w for w in frames if w.name == "Weixin"), "已登录主窗口")
            self.click(self.button(main, ("Moments",)))
            moments = [w for w in self.app() if w.name == "Moments" and self.visible(w)]
        frame = self.unique(moments, "朋友圈窗口")
        feed = self.unique((n for n in self.walk(frame) if n.getRoleName() == "list"
                            and n.name == "Moments" and self.visible(n)), "朋友圈列表")
        terms = ("操作过于频繁", "操作频繁", "安全验证", "账号受限", "帐号受限", "功能被限制",
                 "too many requests", "too many attempts", "security verification", "account restricted")
        def warnings(node):
            if node == feed:
                return
            if self.visible(node) and any(t in (node.name or "").casefold() for t in terms):
                raise Restriction("微信出现操作限制或验证提示")
            for child in node:
                warnings(child)
        warnings(frame)
        return frame, feed

    def popup(self, frame):
        buttons = [n for n in self.walk(frame) if n.getRoleName() == "push button" and self.visible(n)]
        likes = [n for n in buttons if n.name == "Like" or n.name in UNLIKE_LABELS]
        comments = [n for n in buttons if n.name == "Comment"]
        if not likes and not comments:
            return None
        like = self.unique(likes, "赞/取消赞")
        comment = self.unique(comments, "评论")
        if like.parent != comment.parent:
            raise UIError("点赞与评论不属于同一个菜单")
        return like

    def page(self):
        frame, feed = self.frame()
        rows = []
        for node in feed:
            if node.getRoleName() == "list item":
                key = self.instance_key(node.name or "")
                if key is not None:
                    rows.append((key, node))
        return frame, feed, rows

    def wheel(self, feed, direction, count=3):
        x, y, w, h = self.rect(feed)
        px, py = self.point((x + w * .7, y + h * .6))
        subprocess.run(["xdotool", "mousemove", "--sync", str(px), str(py), "click",
                        "--repeat", str(count), "--delay", "100", str(direction)], check=True)
        time.sleep(self.config["settle_seconds"])

    def refresh(self):
        frame, _ = self.frame()
        if self.popup(frame):
            raise UIError("存在展开的菜单，请先人工关闭")
        self.click(self.button(frame, ("Refresh",)))

    def scan(self, refresh=True, anchors=()):
        if refresh:
            self.refresh()
        result, seen, previous = [], set(), None
        for page in range(self.config["max_pages"]):
            frame, feed, rows = self.page()
            if self.popup(frame):
                raise UIError("存在展开的菜单，停止扫描")
            signature = tuple((key, self.rect(node)[1]) for key, node in rows)
            if signature == previous:
                break
            previous = signature
            for key, _ in rows:
                if key not in seen:
                    result.append(Post(key, "", "", ()))
                    seen.add(key)
            if seen.intersection(anchors):
                break
            if page + 1 < self.config["max_pages"]:
                self.wheel(feed, 5)
        return result

    def locate(self, key):
        for attempt in range(self.config["max_pages"] * 2):
            _, feed, rows = self.page()
            matches = [n for found, n in rows if found == key]
            if matches:
                node = self.unique(matches, "目标动态")
                x, y, w, h = self.rect(node)
                fx, fy, fw, fh = self.rect(feed)
                if h > fh - 8:
                    raise UIError("动态过长，无法完整确认点赞位置")
                if fy + 2 <= y and y + h <= fy + fh - 2:
                    return node
                self.wheel(feed, 4 if y < fy + 2 else 5, count=1)
            elif attempt == 0:
                self.refresh()
            else:
                self.wheel(feed, 5)
        raise UIError("未能定位并完整显示目标动态")

    def close_popup(self):
        frame, _ = self.frame()
        x, y, w, _ = self.rect(frame)
        self.click_point((x + w * .6, y + 24))
        frame, _ = self.frame()
        if self.popup(frame):
            raise UIError("点赞菜单未关闭")

    def open_popup(self, key):
        node = self.locate(key)
        rect = self.rect(node)
        x, y, w, h = rect
        # Measured relative to the actual 4.1.13.29 card, never screen coordinates.
        self.click_point((x + w - 40, y + h - 11))
        frame, _, rows = self.page()
        current = self.unique((n for found, n in rows if found == key), "菜单下方动态")
        like = self.popup(frame)
        if like is None or self.rect(current) != rect:
            raise UIError("菜单或其下方动态发生变化，未执行点赞")
        lx, ly, lw, lh = self.rect(like)
        if not (x <= lx + lw / 2 <= x + w and y <= ly + lh / 2 <= y + h + 18):
            raise UIError("菜单位置与目标动态不一致")
        return like

    def like(self, key, before_click):
        button = self.open_popup(key)
        if button.name in UNLIKE_LABELS:
            self.close_popup()
            return "already_liked"
        before_click()
        self.click(button)
        frame, _ = self.frame()
        if self.popup(frame):
            self.close_popup()
        confirmation = self.open_popup(key)
        if confirmation.name not in UNLIKE_LABELS:
            raise UIError("未确认点赞结果，保留 unconfirmed，禁止重复点击")
        self.close_popup()
        return "liked"
