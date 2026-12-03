from contextlib import contextmanager
from pathlib import Path
import sqlite3
import time


class GapError(RuntimeError):
    pass


class State:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS posts (
                key TEXT PRIMARY KEY, status TEXT NOT NULL,
                first_seen REAL NOT NULL, updated REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS attempts (key TEXT PRIMARY KEY, started REAL NOT NULL);
        """)

    @property
    def initialized(self):
        return self.db.execute("SELECT 1 FROM meta WHERE key='initialized'").fetchone() is not None

    def keys(self):
        return {row[0] for row in self.db.execute("SELECT key FROM posts")}

    def scan_anchors(self):
        if self.db.execute("SELECT 1 FROM posts WHERE status='pending' LIMIT 1").fetchone():
            return set()  # Keep outstanding work reachable across pages.
        return self.keys()

    def attempts_today(self):
        since = time.time() - 86400
        # Include confirmed clicks from installations predating the attempt ledger.
        return self.db.execute("""
            SELECT count(*) FROM (
              SELECT key FROM attempts WHERE started > ?
              UNION ALL SELECT key FROM posts WHERE status='liked' AND updated > ?
                AND NOT EXISTS (SELECT 1 FROM attempts WHERE attempts.key=posts.key)
            )""", (since, since)).fetchone()[0]

    def reserve(self, key, limit):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.attempts_today() >= limit:
                raise RuntimeError("已达到滚动 24 小时操作上限")
            if self.db.execute("UPDATE posts SET status='unconfirmed', updated=? WHERE key=? AND status='pending'",
                               (time.time(), key)).rowcount != 1:
                raise RuntimeError("该动态已处理或需要人工核对")
            self.db.execute("INSERT INTO attempts VALUES (?, ?)", (key, time.time()))

    def hold_reason(self):
        row = self.db.execute("SELECT value FROM meta WHERE key='hold'").fetchone()
        return row[0] if row else None

    def hold(self, reason):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('hold', ?)", (reason,))

    def resume(self, posts):
        if not posts:
            raise GapError("当前没有可确认的动态，保留暂停")
        now = time.time()
        with self.db:
            self.db.execute("UPDATE posts SET status='skipped', updated=? WHERE status='pending'", (now,))
            self.db.executemany("INSERT OR IGNORE INTO posts VALUES (?, 'baseline', ?, ?)",
                                [(p.key, now, now) for p in posts])
            self.db.execute("INSERT OR IGNORE INTO meta VALUES ('initialized', ?)", (str(now),))
            self.db.execute("DELETE FROM meta WHERE key='hold'")

    def register(self, posts):
        """Only an unknown prefix above an already observed anchor is new."""
        if not posts:
            raise GapError("未读到完整动态；保留原基线")
        known = self.keys()
        now = time.time()
        if not self.initialized:
            with self.db:
                self.db.executemany("INSERT OR IGNORE INTO posts VALUES (?, 'baseline', ?, ?)",
                                    [(p.key, now, now) for p in posts])
                self.db.execute("INSERT INTO meta VALUES ('initialized', ?)", (str(now),))
            return []
        anchor = next((i for i, p in enumerate(posts) if p.key in known), None)
        if anchor is None:
            raise GapError("扫描范围内没有历史锚点，暂停本轮点赞；增加 max_pages 后重试")
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO posts VALUES (?, 'pending', ?, ?)",
                                [(p.key, now, now) for p in posts[:anchor]])
        # Pending survives a crash between discovering a post and clicking it.
        pending = {row[0] for row in self.db.execute("SELECT key FROM posts WHERE status='pending'")}
        return [p for p in posts if p.key in pending]

    def complete(self, key, status):
        if status not in ("liked", "already_liked"):
            raise ValueError("无效完成状态")
        with self.db:
            self.db.execute("UPDATE posts SET status=?, updated=? WHERE key=? AND status IN ('pending', 'unconfirmed')",
                            (status, time.time(), key))

    def summary(self):
        return dict(self.db.execute("SELECT status, count(*) FROM posts GROUP BY status"))

    def close(self):
        self.db.close()


@contextmanager
def exclusive_lock(path):
    """OS lock is released on normal exit and on process death."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if __import__("os").name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("已有进程使用此状态库，请先停止它") from error
        try:
            yield
        finally:
            handle.seek(0)
            if __import__("os").name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)
