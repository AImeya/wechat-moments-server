import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import signal
import threading

from .__main__ import cycle
from .android import Restriction
from .linux import Linux
from .state import GapError, State, exclusive_lock
from .ui import UIError


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    for name, minimum in (("poll_seconds", 10), ("max_pages", 1), ("max_likes_per_cycle", 1),
                          ("max_attempts_per_24h", 1), ("settle_seconds", .2), ("action_delay_seconds", 0)):
        value = config.get(name)
        if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
            raise ValueError(f"配置项 {name} 必须 >= {minimum}")
    for name in ("max_pages", "max_likes_per_cycle", "max_attempts_per_24h"):
        if type(config[name]) is not int:
            raise ValueError(f"配置项 {name} 必须为整数")
    if type(config.get("dry_run")) is not bool or config.get("expected_version") != "4.1.13.29":
        raise ValueError("需要布尔值 dry_run；当前适配仅验证微信 4.1.13.29 英文界面")
    database = config.get("database")
    if not isinstance(database, str) or not database:
        raise ValueError("需要独立的 database 路径")
    config["database"] = str((path.parent / database).resolve())
    return config


def main():
    parser = argparse.ArgumentParser(description="Native Linux Weixin Moments worker")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("command", choices=("status", "preview", "check-menu", "once", "run", "enable-live", "resume"))
    args = parser.parse_args()
    path = args.config.resolve()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        config = load_config(path)
        logs = path.parent / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(logs / "moments.log", maxBytes=1024 * 1024, backupCount=2, encoding="utf-8")
        logging.basicConfig(level=logging.INFO, handlers=(handler, logging.StreamHandler()),
                            format="%(asctime)s %(levelname)s %(message)s")
        if args.command == "status":
            state = State(config["database"])
            try:
                print(json.dumps({"initialized": state.initialized, "dry_run": config["dry_run"],
                                  "counts": state.summary(), "hold": state.hold_reason(),
                                  "attempts_24h": state.attempts_today()}, ensure_ascii=False))
            finally:
                state.close()
            return 0
        with exclusive_lock(Path(config["database"]).with_suffix(".lock")):
            state = State(config["database"])
            try:
                driver = Linux(config)
                previous = state.db.execute("SELECT value FROM meta WHERE key='native_account'").fetchone()
                if previous and previous[0] != driver.account_hash:
                    raise UIError("账号与状态库不匹配，禁止复用其他账号的记录")
                with state.db:
                    state.db.execute("INSERT OR IGNORE INTO meta VALUES ('native_account', ?)", (driver.account_hash,))
                if args.command == "resume":
                    state.resume(driver.scan())
                    print("已保留历史记录并跳过积压任务，解除暂停")
                    return 0
                if state.hold_reason():
                    raise UIError("服务处于暂停状态，请先处理原因，再执行 resume")
                if args.command in ("preview", "check-menu"):
                    posts = driver.scan()
                    report = {"posts": [p.key for p in posts]}
                    if args.command == "check-menu":
                        if not posts:
                            raise UIError("没有可校验的动态")
                        report["menu_state"] = driver.open_popup(posts[0].key).name
                        driver.close_popup()
                    print(json.dumps(report))
                    return 0
                if args.command == "enable-live":
                    if not state.initialized:
                        raise UIError("必须先执行 once 建立历史基线")
                    driver.scan(refresh=False)
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    raw["dry_run"] = False
                    temporary = path.with_suffix(".json.tmp")
                    temporary.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
                    os.replace(temporary, path)
                    print("已启用真实点赞；常驻进程尚未启动")
                    return 0
                while not stop.is_set():
                    try:
                        print(json.dumps(cycle(driver, state, config, stop)), flush=True)
                    except GapError as error:
                        logging.warning("本轮跳过：%s", error)
                        if args.command == "once":
                            return 4
                    if args.command == "once":
                        return 0
                    stop.wait(config["poll_seconds"])
                return 0
            except Restriction as error:
                state.hold(str(error))
                raise
            finally:
                state.close()
    except (UIError, ValueError, OSError, RuntimeError) as error:
        logging.error("需要人工处理：%s", error)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
