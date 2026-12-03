"""Persistent instances of equal-content posts, using UI publication windows."""
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import logging
import re
import sqlite3
import time
import uuid


def publication_window(text, now):
    """Return an interval, never a rounded timestamp used as an identifier."""
    text = text.strip()
    if text.casefold() == "just now":
        return now - 150, now
    match = re.fullmatch(r"(\d+) (second|minute|hour|day)\(s\) ago", text, re.I)
    if match:
        amount = int(match[1])
        unit = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}[match[2].lower()]
        # Labels can lag their minute timer while a frame is being observed.
        return now - (amount + 1) * unit - 90, min(now, now - amount * unit + 90)
    today = datetime.fromtimestamp(now).date()
    parts = text.split()
    try:
        if parts[0].casefold() == "yesterday":
            day = today - timedelta(days=1)
        else:
            numbers = [int(n) for n in parts[0].split("-")]
            if len(numbers) == 2:
                day = today.replace(month=numbers[0], day=numbers[1])
                if day > today:
                    day = day.replace(year=day.year - 1)
            elif len(numbers) == 3:
                day = today.replace(year=numbers[0], month=numbers[1], day=numbers[2])
            else:
                return None
        start = datetime.combine(day, datetime.min.time())
        if len(parts) == 2:
            hour, minute = map(int, parts[1].split(":"))
            start = start.replace(hour=hour, minute=minute)
            if start.timestamp() > now:
                return None
            return start.timestamp() - 90, min(now, start.timestamp() + 150)
        if start.timestamp() > now:
            return None
        return start.timestamp(), min(now, (start + timedelta(days=1)).timestamp())
    except (ValueError, IndexError):
        return None


class PostInstances:
    def __init__(self, database):
        self.database = database
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS native_post_instances (
                key TEXT PRIMARY KEY, content_key TEXT NOT NULL,
                earliest REAL, latest REAL NOT NULL
            )""")

    def resolve(self, content_key, window):
        earliest, latest = window
        with closing(sqlite3.connect(self.database)) as db, db:
            # Existing records retain their IDs. First observation bounds the
            # publication of a legacy post from above; it is not its publish time.
            legacy = db.execute("SELECT first_seen FROM posts WHERE key=?", (content_key,)).fetchone()
            if legacy:
                db.execute("INSERT OR IGNORE INTO native_post_instances VALUES (?, ?, NULL, ?)",
                           (content_key, content_key, legacy[0]))
            rows = db.execute("SELECT key,earliest,latest FROM native_post_instances WHERE content_key=?",
                              (content_key,)).fetchall()
            matches = [(key, low, high) for key, low, high in rows
                       if (low is None or low <= latest) and high >= earliest]
            if len(matches) > 1:
                logging.warning("同文动态的发布时间范围重叠，跳过无法唯一识别的条目 %s", content_key[:12])
                return None
            if matches:
                key, low, high = matches[0]
                db.execute("UPDATE native_post_instances SET earliest=?, latest=? WHERE key=?",
                           (max(low, earliest) if low is not None else earliest, min(high, latest), key))
                return key
            key = content_key if not rows else hashlib.sha256(
                (content_key + ":" + uuid.uuid4().hex).encode()).hexdigest()
            db.execute("INSERT INTO native_post_instances VALUES (?, ?, ?, ?)",
                       (key, content_key, earliest, latest))
            return key
