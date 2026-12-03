import argparse
import hashlib
import json
import logging
import math
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import sys
import threading
import time

from .android import Android, Restriction
from .calibrate import calibrate
from .state import GapError, State, exclusive_lock
from .ui import Profile, UIError, tree


LOG = logging.getLogger("moments")


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    config.setdefault("max_attempts_per_24h", 20)
    for name in ("profile", "database"):
        config[name] = str((path.parent / config[name]).resolve())
    for name, minimum in (("poll_seconds", 10), ("max_pages", 1), ("max_likes_per_cycle", 1),
                          ("max_attempts_per_24h", 1), ("settle_seconds", 0), ("action_delay_seconds", 0)):
        if type(config.get(name)) not in (int, float) or not math.isfinite(config[name]) or config[name] < minimum:
            raise ValueError(f"配置项 {name} 必须 >= {minimum}")
    for name in ("max_pages", "max_likes_per_cycle", "max_attempts_per_24h"):
        if type(config[name]) is not int:
            raise ValueError(f"配置项 {name} 必须是整数")
    if type(config.get("dry_run")) is not bool:
        raise ValueError("dry_run 必须是 JSON 布尔值")
    if not config.get("serial") or config.get("package") != "com.tencent.mm":
        raise ValueError("需要指定设备 serial 和微信 package=com.tencent.mm")
    return config


def bind_profile(state, config):
    identity = json.dumps([config["serial"], config["package"],
                           json.loads(Path(config["profile"]).read_text(encoding="utf-8"))],
                          sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(identity.encode()).hexdigest()
    row = state.db.execute("SELECT value FROM meta WHERE key='profile_hash'").fetchone()
    if row and row[0] != digest:
        raise UIError("设备或界面配置发生变化；原状态库不会被覆盖。请验证新配置并使用单独的 database 建立新基线")
    with state.db:
        state.db.execute("INSERT OR IGNORE INTO meta VALUES ('profile_hash', ?)", (digest,))


def cycle(driver, state, config, stop=None):
    if state.hold_reason():
        raise UIError("服务已暂停；处理微信提示后执行 manage.sh resume")
    limit = config["max_attempts_per_24h"]
    if not config["dry_run"] and state.attempts_today() >= limit:
        return {"limit_reached": True, "liked": 0}
    posts = driver.scan(anchors=state.scan_anchors())
    was_initialized = state.initialized
    pending = state.register(posts)
    if not was_initialized:
        LOG.info("已建立基线: %s 条；本轮不点赞", len(posts))
        return {"baseline": len(posts), "new": 0, "liked": 0}
    LOG.info("扫描 %s 条，待处理 %s 条，dry_run=%s", len(posts), len(pending), config["dry_run"])
    liked = already_liked = 0
    for post in pending[:config["max_likes_per_cycle"]]:
        if stop and stop.is_set():
            break
        if config["dry_run"]:
            LOG.info("待点赞动态 %s（预演，保留 pending）", post.key[:12])
            continue
        if state.attempts_today() >= limit:
            break
        def before_click():
            if stop and stop.is_set():
                raise UIError("服务正在停止")
            state.reserve(post.key, limit)
        result = driver.like(post.key, before_click=before_click)
        state.complete(post.key, result)
        if result == "liked":
            liked += 1
        else:
            already_liked += 1
        LOG.info("动态 %s: %s", post.key[:12], result)
        if stop:
            stop.wait(config["action_delay_seconds"])
        else:
            time.sleep(config["action_delay_seconds"])
    return {"baseline": 0, "pending_at_start": len(pending), "liked": liked, "already_liked": already_liked}


def inspect(device, directory):
    directory.mkdir(parents=True, exist_ok=True)
    xml = device.dump_hierarchy()
    (directory / "inspect.xml").write_text(xml, encoding="utf-8")
    device.screenshot(str(directory / "inspect.png"))
    root = tree(xml)
    lines = []
    for node in root.iter("node"):
        if any(node.get(k) for k in ("text", "content-desc", "resource-id")):
            lines.append(json.dumps(dict(node.attrib), ensure_ascii=False))
    (directory / "inspect-nodes.txt").write_text("\n".join(lines), encoding="utf-8")
    print(f"已保存当前界面到 {directory}；文件可能包含朋友圈内容，请仅在需要时分享。")


def main():
    parser = argparse.ArgumentParser(description="Linux/Android 微信朋友圈自动点赞")
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("command", choices=["doctor", "inspect", "calibrate", "preview", "once", "run", "status", "enable-live", "resume"])
    args = parser.parse_args()
    config_path = args.config.resolve()
    base = config_path.parent
    (base / "logs").mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(base / "logs" / "moments.log", maxBytes=2 * 1024 * 1024,
                                  backupCount=4, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()],
                        format="%(asctime)s %(levelname)s %(message)s")
    stop = threading.Event()
    if args.command in ("run", "once"):
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
    try:
        config = load_config(config_path)
        if args.command == "status":
            state = State(config["database"])
            try:
                print(json.dumps({"initialized": state.initialized, "dry_run": config["dry_run"],
                                  "counts": state.summary(), "hold": state.hold_reason(),
                                  "attempts_24h": state.attempts_today(), "limit_24h": config["max_attempts_per_24h"]}, ensure_ascii=False, indent=2))
            finally:
                state.close()
            return 0
        # UI inspection/calibration and the worker must never control the device together.
        with exclusive_lock(base / "data" / "worker.lock"):
            if args.command in ("doctor", "inspect", "calibrate"):
                import uiautomator2 as u2
                device = u2.connect(config["serial"])
                if args.command == "doctor":
                    print(json.dumps({"serial": config["serial"], "device": device.info,
                                      "current_app": device.app_current()}, ensure_ascii=False, indent=2))
                elif args.command == "inspect":
                    inspect(device, base / "artifacts")
                else:
                    calibrate(device, Path(config["profile"]))
                return 0
            profile = Profile.load(Path(config["profile"]))
            state = State(config["database"])
            try:
                if args.command != "resume" and state.hold_reason():
                    raise UIError(f"服务已暂停：{state.hold_reason()}；处理后执行 manage.sh resume")
                if args.command == "preview":
                    posts = Android(config, profile).scan(refresh=False)
                    print(json.dumps([{"key": p.key, "author": p.author, "body": p.body} for p in posts],
                                     ensure_ascii=False, indent=2))
                    return 0
                bind_profile(state, config)
                if args.command == "resume":
                    if not state.hold_reason():
                        print("未处于限制暂停状态。")
                        return 0
                    state.resume(Android(config, profile).scan())
                    print("限制暂停已解除，已跳过积压动态。可启动服务。")
                    return 0
                if args.command == "enable-live":
                    if not state.initialized:
                        raise UIError("先执行 once 建立基线，再启用真实点赞")
                    Android(config, profile).scan(refresh=False)
                    raw = json.loads(config_path.read_text(encoding="utf-8"))
                    raw["dry_run"] = False
                    temporary = config_path.with_suffix(".json.tmp")
                    temporary.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    os.replace(temporary, config_path)
                    print("已启用真实点赞；使用 manage.sh start 启动常驻服务。")
                    return 0
                failures = 0
                driver = None
                while not stop.is_set():
                    try:
                        if driver is None:
                            driver = Android(config, profile)
                        report = cycle(driver, state, config, stop)
                        LOG.info("本轮完成: %s", report)
                        failures = 0
                    except GapError as error:
                        LOG.warning("本轮跳过: %s", error)
                        if args.command == "once":
                            return 4
                    except UIError:
                        raise
                    except Exception as error:
                        failures += 1
                        LOG.error("设备通信/运行错误 (%s/3): %s: %s", failures, type(error).__name__, error)
                        if failures >= 3 or args.command == "once":
                            raise UIError("操作未完成，请检查设备并通过 status 核对 pending 和 unconfirmed") from error
                        if stop.wait(min(60, 5 * 2 ** failures)):
                            break
                        driver = None
                        continue
                    if args.command == "once":
                        break
                    stop.wait(config["poll_seconds"])
                return 0
            except Restriction as error:
                state.hold(str(error))
                raise
            finally:
                state.close()
    except (UIError, ValueError, FileNotFoundError, RuntimeError) as error:
        LOG.error("需要处理: %s", error)
        return 3


if __name__ == "__main__":
    sys.exit(main())
