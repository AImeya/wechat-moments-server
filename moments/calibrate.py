import json

from .ui import Profile, UIError, tree


def label(node):
    return {k: node.get(k) for k in ("resource-id", "class", "text", "content-desc", "bounds") if node.get(k)}


def choose(nodes, title, optional=False, multiple=False):
    print("\n" + title)
    for i, node in enumerate(nodes, 1):
        info = label(node)
        if not info.get("text") and len(node):
            info["子节点文字摘要"] = [n.get("text") for n in node.iter("node") if n.get("text")][:6]
        print(i, json.dumps(info, ensure_ascii=False))
    answer = input("输入编号" + ("，多个用逗号分隔" if multiple else "") + ("，留空跳过" if optional else "") + ": ").strip()
    if not answer and optional:
        return []
    try:
        indices = [int(x.strip()) for x in answer.split(",")]
        if (not multiple and len(indices) != 1) or not all(1 <= x <= len(nodes) for x in indices):
            raise ValueError()
        return [nodes[x - 1] for x in indices]
    except ValueError as error:
        raise UIError("编号无效，请重新运行校准") from error


def selector(node, within=None, global_scope=False):
    # Use observed IDs, never IDs guessed from another WeChat version.
    prefix = "//" if global_scope else ".//"
    # A field's description often contains the actual author or post body.
    # Only use it as a selector for controls, never to bind changing content.
    for attr in (("resource-id", "content-desc") if within is None or global_scope else ("resource-id",)):
        if node.get(attr):
            value = node.get(attr)
            if "'" in value:
                continue
            expr = f"{prefix}*[@{attr}='{value}']"
            if within is None or within.xpath(expr) == [node]:
                return expr
    if global_scope:
        expr = f"//*[@scrollable='true' and @class='{node.get('class')}']"
        if within is not None and within.xpath(expr) == [node]:
            return expr
        raise UIError("列表缺少可复用的唯一选择器，请在 profile.json 中手动配置")
    if within is None:
        raise UIError("所选控件没有稳定的菜单 ID 或描述，无法自动校准")
    path, cursor = [], node
    while cursor is not within:
        parent = cursor.getparent()
        if parent is None:
            raise UIError("所选字段不在动态卡片内")
        siblings = [child for child in parent if child.tag == cursor.tag]
        path.append(f"{cursor.tag}[{siblings.index(cursor) + 1}]")
        cursor = parent
    return "./" + "/".join(reversed(path))


def popup_selector(node, root):
    # Retain both resource ID and observed label to distinguish like/unlike.
    text_attr = "text" if node.get("text") else "content-desc"
    value = node.get(text_attr, "")
    if not value or "'" in value:
        raise UIError("菜单按钮需要可识别的文字或描述")
    expr = f"//*[@{text_attr}='{value}']"
    rid = node.get("resource-id")
    if rid and "'" not in rid:
        expr = f"//*[@resource-id='{rid}' and @{text_attr}='{value}']"
    if root.xpath(expr) != [node]:
        raise UIError("菜单按钮无法唯一定位")
    return expr


def calibrate(device, path):
    input("请通过 scrcpy 打开朋友圈列表，关闭所有菜单后按回车: ")
    xml = device.dump_hierarchy()
    image = device.screenshot()
    root = tree(xml)
    candidates = [n for n in root.iter("node") if n.get("clickable") == "true"
                  and (n.get("resource-id") or n.get("content-desc"))]
    menu = choose(candidates, "选择一条【完整可见动态】右侧的评论/更多菜单按钮")[0]
    cards = list(menu.iterancestors())
    card = choose(cards[:15], "选择仅包含这一条动态的完整卡片容器（作者、正文、媒体、菜单均在其中）")[0]
    levels = cards.index(card) + 1
    feeds = [n for n in card.iterancestors() if n.get("scrollable") == "true"]
    if not feeds:
        raise UIError("没有找到可滚动的列表容器")
    feed = choose(feeds, "选择朋友圈列表容器")[0]
    fields = [n for n in card.iter("node") if n.get("text") or n.get("content-desc")]
    author = choose(fields, "选择作者昵称控件")[0]
    bodies = choose(fields, "选择正文控件（不要选相对时间、点赞名单、评论内容）", True, True)
    images = [n for n in card.iter("node") if "Image" in n.get("class", "")]
    media = choose(images, "选择静态照片缩略图（不要选头像、菜单、视频画面；纯文字可留空）", True, True)
    data = {
        "feed_xpath": selector(feed, root, global_scope=True),
        "menu_xpath": selector(menu), "card_levels": levels,
        "author_xpath": selector(author, card),
        "body_xpath": " | ".join(selector(n, card) for n in bodies),
        "media_xpath": " | ".join(selector(n, card) for n in media),
        "id_xpath": "",
    }
    input("请手动打开一条【未点赞】动态的操作菜单，保持展开后回车（不要点赞）: ")
    popup = tree(device.dump_hierarchy())
    fields = [n for n in popup.iter("node") if n.get("text") or n.get("content-desc")]
    data["like_xpath"] = popup_selector(choose(fields, "选择【赞】按钮")[0], popup)
    data["comment_xpath"] = popup_selector(choose(fields, "选择同一个菜单内的【评论】按钮")[0], popup)
    input("请关闭菜单，再打开一条【已经点赞】动态的操作菜单，保持展开后回车: ")
    popup = tree(device.dump_hierarchy())
    fields = [n for n in popup.iter("node") if n.get("text") or n.get("content-desc")]
    data["unlike_xpath"] = popup_selector(choose(fields, "选择【取消】或【取消赞】按钮（不会点击它）")[0], popup)
    profile = Profile(data)
    posts = profile.read(xml, image)
    if not posts:
        raise UIError("校准结果没有读到完整动态，未保存")
    if path.exists():
        raise UIError(f"{path} 已存在；请先备份，再指定一个新文件名")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    device.press("back")
    print(f"已保存 {path}，初始样本识别到 {len(posts)} 条完整动态。请继续执行 preview 检查多条动态。")
