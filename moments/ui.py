from dataclasses import dataclass
import hashlib
import json
import re

from lxml import etree


class UIError(RuntimeError):
    """A page or an action could not be identified unambiguously."""


def tree(xml):
    try:
        return etree.fromstring(xml.encode(), etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as error:
        raise UIError("设备界面 XML 无效，未执行操作") from error


def bounds(node):
    match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
    if not match:
        raise UIError("控件缺少有效 bounds")
    rect = tuple(map(int, match.groups()))
    if rect[0] >= rect[2] or rect[1] >= rect[3]:
        raise UIError("控件大小为零")
    return rect


def center(node):
    x1, y1, x2, y2 = bounds(node)
    return (x1 + x2) // 2, (y1 + y2) // 2


def values(node, xpath):
    if not xpath:
        return []
    result = node.xpath(xpath)
    if not isinstance(result, list):
        result = [result]
    texts = []
    for item in result:
        value = (item.get("text") or item.get("content-desc") or "") if isinstance(item, etree._Element) else str(item)
        value = " ".join(value.split())
        if value:
            texts.append(value)
    return texts


def one(root, xpath):
    result = root.xpath(xpath)
    if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], etree._Element):
        raise UIError(f"选择器必须唯一匹配一个控件: {xpath}")
    return result[0]


def image_hash(image, rect):
    """Size-independent thumbnail dHash; no screenshot is persisted in state."""
    from PIL import Image

    sample = image.crop(rect).convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(sample.tobytes())
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (pixels[y * 9 + x] > pixels[y * 9 + x + 1])
    return f"{bits:016x}"


@dataclass(frozen=True)
class Post:
    key: str
    author: str
    body: str
    menu: tuple


class Profile:
    def __init__(self, data):
        self.data = data
        for field in ("feed_xpath", "menu_xpath", "author_xpath", "like_xpath", "unlike_xpath", "comment_xpath"):
            if not data.get(field):
                raise UIError(f"界面配置缺少 {field}; 先运行 calibrate")
            self.validate_xpath(data[field])
        for field in ("body_xpath", "media_xpath", "id_xpath"):
            if data.get(field):
                self.validate_xpath(data[field])
        if len({data[k] for k in ("like_xpath", "unlike_xpath", "comment_xpath")}) != 3:
            raise UIError("赞、取消赞和评论选择器必须不同")
        if not isinstance(data.get("card_levels"), int) or not 1 <= data["card_levels"] <= 15:
            raise UIError("card_levels 必须在 1..15")
        if not any(data.get(k) for k in ("body_xpath", "media_xpath", "id_xpath")):
            raise UIError("必须配置正文、媒体或稳定动态标识")

    @classmethod
    def load(cls, path):
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @staticmethod
    def validate_xpath(expression):
        try:
            etree.XPath(expression)
        except (etree.XPathError, TypeError) as error:
            raise UIError(f"无效的界面选择器: {expression}") from error

    def read(self, xml, image=None):
        root = tree(xml)
        feed = one(root, self.data["feed_xpath"])
        if not values(root, '//*[@text="朋友圈" or @content-desc="朋友圈" or @text="Moments" or @content-desc="Moments"]'):
            raise UIError("没有识别到朋友圈标题，请手动登录并打开朋友圈")
        viewport = bounds(feed)
        menus = feed.xpath(self.data["menu_xpath"])
        if not menus:
            raise UIError("没有识别到动态菜单；页面尚未加载或需要重新校准")
        posts = []
        for menu in menus:
            card = menu
            for _ in range(self.data["card_levels"]):
                card = card.getparent()
                if card is None or card is feed:
                    raise UIError("动态卡片层级包含整个列表，请重新校准")
            if len(card.xpath(self.data["menu_xpath"])) != 1:
                raise UIError("一张动态卡片匹配到多个菜单，请重新校准")
            rect = bounds(card)
            if not (viewport[0] <= rect[0] < rect[2] <= viewport[2]
                    and viewport[1] <= rect[1] < rect[3] <= viewport[3]):
                continue  # Partial cards cannot produce a reliable fingerprint.
            authors = values(card, self.data["author_xpath"])
            if len(authors) != 1:
                raise UIError("作者选择器必须在每张卡片内唯一匹配")
            body = "\n".join(values(card, self.data.get("body_xpath")))
            stable_ids = values(card, self.data.get("id_xpath"))
            media = []
            for node in card.xpath(self.data.get("media_xpath") or "./nonexistent"):
                if image is None:
                    raise UIError("媒体指纹需要当前截图")
                media_rect = bounds(node)
                if not (rect[0] <= media_rect[0] < media_rect[2] <= rect[2]
                        and rect[1] <= media_rect[1] < media_rect[3] <= rect[3]):
                    raise UIError("媒体边界超出动态卡片")
                media.append(image_hash(image, media_rect))
            if not body and not media and not stable_ids:
                continue
            identity = ["id", stable_ids] if stable_ids else ["content", authors[0], body, media]
            key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
            posts.append(Post(key, authors[0], body, center(menu)))
        keys = [p.key for p in posts]
        if len(keys) != len(set(keys)):
            raise UIError("同屏存在无法区分的动态；需要更稳定的标识或媒体选择器")
        return posts
