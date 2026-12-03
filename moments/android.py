import time

from .ui import UIError, bounds, center, one, tree, values
from lxml import etree


class Restriction(UIError):
    pass


class Android:
    def __init__(self, config, profile, device=None):
        self.config, self.profile = config, profile
        if device is None:
            import uiautomator2 as u2
            device = u2.connect(config["serial"])
        self.d = device

    def root(self):
        if self.d.app_current().get("package") != self.config["package"]:
            raise UIError("微信不在前台；请登录并打开朋友圈后重新启动")
        root = tree(self.d.dump_hierarchy())
        # Match notices outside the timeline, never a friend's post or comment.
        cards = set()
        for feed in root.xpath(self.profile.data["feed_xpath"]):
            for menu in feed.xpath(self.profile.data["menu_xpath"]):
                lineage = list(menu.iterancestors())
                level = self.profile.data["card_levels"]
                if feed in lineage[level:]:
                    cards.add(lineage[level - 1])
        for node in root.iter("node"):
            if node in cards or cards.intersection(node.iterancestors()):
                continue
            message = " ".join((node.get("text", ""), node.get("content-desc", ""))).casefold()
            if any(term in message for term in ("操作过于频繁", "操作太频繁", "操作频繁", "频繁操作",
                       "安全验证", "安全校验", "请完成验证", "帐号受限", "账号受限", "功能被限制", "功能已被限制",
                       "操作环境存在异常", "当前账号存在异常", "当前帐号存在异常",
                       "too many requests", "too many attempts", "security verification", "account restricted")):
                raise Restriction("微信界面出现频率限制、功能限制或验证提示")
        return root

    def frame(self):
        root = self.root()
        if self.popup(root, required=False):
            raise UIError("有展开的点赞菜单，请先关闭菜单")
        image = self.d.screenshot() if self.profile.data.get("media_xpath") else None
        posts = self.profile.read(etree.tostring(root, encoding="unicode"), image)
        return root, posts

    def feed(self, root):
        return one(root, self.profile.data["feed_xpath"])

    def to_top(self, refresh=False):
        root, _ = self.frame()
        feed = self.feed(root)
        selector = {"scrollable": True}
        if feed.get("resource-id"):
            selector["resourceId"] = feed.get("resource-id")
        else:
            selector["className"] = feed.get("class")
        obj = self.d(**selector)
        if obj.count != 1:
            raise UIError("不能唯一定位可滚动的朋友圈列表")
        for _ in range(self.config["max_pages"] * 3 + 10):
            if not obj.scroll.backward(steps=30):
                break
            self.frame()  # Check for a changed page or a warning between gestures.
        else:
            raise UIError("列表未能返回顶部，保留原基线并停止操作")
        time.sleep(self.config["settle_seconds"])
        if refresh:
            root, _ = self.frame()
            x1, y1, x2, y2 = bounds(self.feed(root))
            self.d.swipe((x1 + x2) // 2, int(y1 + (y2 - y1) * .22),
                         (x1 + x2) // 2, int(y1 + (y2 - y1) * .82), duration=.6)
            time.sleep(self.config["settle_seconds"])

    def advance(self, root):
        x1, y1, x2, y2 = bounds(self.feed(root))
        self.d.swipe((x1 + x2) // 2, int(y1 + (y2 - y1) * .78),
                     (x1 + x2) // 2, int(y1 + (y2 - y1) * .32), duration=.5)
        time.sleep(self.config["settle_seconds"])

    def scan(self, refresh=True, anchors=()):
        self.to_top(refresh)
        result, seen, previous = [], set(), None
        for page in range(self.config["max_pages"]):
            root, posts = self.frame()
            signature = tuple(p.key for p in posts)
            if signature and signature == previous:
                break
            previous = signature
            for post in posts:
                if post.key not in seen:
                    result.append(post)
                    seen.add(post.key)
            if any(p.key in anchors for p in posts):
                break
            if page + 1 < self.config["max_pages"]:
                self.advance(root)
        return result

    def locate(self, key):
        _, current = self.frame()
        for post in current:
            if post.key == key:
                return post
        self.to_top()
        for page in range(self.config["max_pages"]):
            root, posts = self.frame()
            matches = [p for p in posts if p.key == key]
            if len(matches) == 1:
                # Re-read immediately before using a coordinate from the UI tree.
                _, fresh = self.frame()
                found = [p for p in fresh if p.key == key]
                if len(found) != 1:
                    raise UIError("点击前动态发生变化")
                return found[0]
            if page + 1 < self.config["max_pages"]:
                self.advance(root)
        raise UIError("待处理动态已不在扫描范围；保留 pending，未执行点赞")

    def popup(self, root, required=True):
        like = root.xpath(self.profile.data["like_xpath"])
        unlike = root.xpath(self.profile.data["unlike_xpath"])
        comments = root.xpath(self.profile.data["comment_xpath"])
        if not like and not unlike:
            if required:
                raise UIError("没有识别到赞/取消赞菜单")
            return None
        if len(like) + len(unlike) != 1 or len(comments) != 1:
            raise UIError("点赞菜单选择器存在歧义，请检查是否有遮挡或校准错误")
        action = (like or unlike)[0]
        expected = {"取消", "取消赞", "unlike"} if unlike else {"赞", "like"}
        if (action is comments[0] or not set(v.lower() for v in values(action, ".")) & expected
                or not set(v.lower() for v in values(comments[0], ".")) & {"评论", "comment"}):
            if required:
                raise UIError("按钮文字与赞/取消赞/评论语义不符")
            return None
        # The two controls must share a small popup container, not the whole feed.
        ancestors = set(comments[0].iterancestors())
        shared = next((n for n in action.iterancestors() if n in ancestors), None)
        if (shared is None or shared.tag == "hierarchy"
                or shared.xpath(self.profile.data["menu_xpath"])):
            if required:
                raise UIError("赞和评论不属于可确认的同一个弹出菜单")
            return None
        return ("already_liked" if unlike else "like", action)

    def open_menu(self, key):
        post = self.locate(key)
        self.d.click(*post.menu)
        time.sleep(self.config["settle_seconds"])
        state, action = self.popup(self.root())
        root = self.root()
        fresh_state, fresh = self.popup(root)
        if fresh_state != state or bounds(fresh) != bounds(action):
            raise UIError("菜单状态或位置已变化")
        image = self.d.screenshot() if self.profile.data.get("media_xpath") else None
        posts = self.profile.read(etree.tostring(root, encoding="unicode"), image)
        if not any(p.key == key and p.menu == post.menu for p in posts):
            raise UIError("菜单展开后无法确认仍对应目标动态")
        return fresh_state, fresh

    def like(self, key, before_click=None):
        state, action = self.open_menu(key)
        if state == "already_liked":
            self.d.press("back")
            self.frame()
            return "already_liked"
        if before_click is not None:
            before_click()
        self.d.click(*center(action))
        time.sleep(self.config["settle_seconds"])
        # A crash here leaves the committed attempt unconfirmed.
        self.frame()
        state, _ = self.open_menu(key)
        self.d.press("back")
        self.frame()
        if state != "already_liked":
            raise UIError("点赞结果未确认，请人工核对")
        return "liked"
