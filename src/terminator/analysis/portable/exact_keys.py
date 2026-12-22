"""Bounded, exact key counts with disposable local storage and no exported keys."""
from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.logger import get_logger
from terminator.progress import PreviewCancelled, cleanup_observer, job_stop_checkpoint

MAX_OBSERVATIONS = 4_000_000
MAX_UTF8_BYTES = 1024**3
MAX_DISK_BYTES = 2 * 1024**3
MAX_GROUP_LABEL_BYTES = 32 * 1024**2
DISK_RESERVE = 64 * 1024**2
_RUN_CAP = "精确计数超出运行资源预算，请缩小统计范围；未返回部分结果"


def packed(value) -> bytes:
    def typed(item):
        if isinstance(item, tuple):
            return ["tuple", [typed(part) for part in item]]
        if type(item) in (int, float, Decimal):
            value = Decimal(str(item))
            if not value.is_finite():
                raise ValueError("精确键不能包含非有限数值")
            sign, digits, exponent = value.as_tuple()
            while len(digits) > 1 and digits[-1] == 0:
                digits = digits[:-1]
                exponent += 1
            return ["number", sign, digits, exponent] if value else ["number", 0, [0], 0]
        if isinstance(item, (date, datetime)):
            return [type(item).__name__, item.isoformat()]
        return item

    return json.dumps(typed(value), ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def profile_scratch(profile):
    if profile is None:
        return None
    from terminator.data.revisions import storage

    return storage(Path(profile)) / "exact-key-scratch"


class ExactKeys:
    def __init__(self, *, root: Path | None = None, disk_bytes: int | None = None):
        # Each run gets its own private directory. No externally named user
        # file is opened, and failed/cancelled runs leave no reusable state.
        self.db = None
        self.scratch = None
        try:
            if root is not None:
                root = root.absolute()
                if root.resolve() != root:
                    raise ValueError("计数临时根目录不能重定向")
                root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.scratch = TemporaryDirectory(prefix="terminator-exact-", dir=root)
            self.workdir = Path(self.scratch.name)
            self.db = sqlite3.connect(self.workdir / "keys.sqlite3")
            self.db.execute("PRAGMA temp_store=FILE")
            self.db.execute("PRAGMA cache_size=-8192")
            self.db.execute("PRAGMA journal_mode=OFF")
            self.db.execute("PRAGMA synchronous=OFF")
            page_size = self.db.execute("PRAGMA page_size").fetchone()[0]
            budget = MAX_DISK_BYTES if disk_bytes is None else disk_bytes
            budget = min(budget, shutil.disk_usage(self.workdir).free - DISK_RESERVE)
            if budget < 2 * page_size:
                raise ValueError(_RUN_CAP)
            self.db.execute(f"PRAGMA max_page_count={budget // page_size}")
            self.db.execute("""CREATE TABLE keys(
                grp INTEGER, family INTEGER, value BLOB, n INTEGER NOT NULL,
                PRIMARY KEY(grp, family, value)
            ) WITHOUT ROWID""")
        except (sqlite3.Error, OSError) as exc:
            self.cleanup_after_error()
            raise ValueError(_RUN_CAP) from exc
        except BaseException:
            self.cleanup_after_error()
            raise

    def add(self, records):
        try:
            self.db.executemany("""INSERT INTO keys VALUES (?, ?, ?, ?)
                ON CONFLICT(grp, family, value) DO UPDATE SET n = n + excluded.n""", records)
        except sqlite3.Error as exc:
            raise ValueError(_RUN_CAP) from exc

    def totals(self):
        # GROUP BY is the primary-key prefix; no additional key-sized sort.
        check = job_stop_checkpoint.get()
        cancelled = None

        def interrupt():
            nonlocal cancelled
            try:
                check()
            except PreviewCancelled as exc:
                cancelled = exc
                return 1
            return 0

        if check is not None:
            check()
            self.db.set_progress_handler(interrupt, 4096)
        try:
            yield from self.db.execute("""SELECT grp, family, COUNT(*), SUM(n), SUM(n>1)
                                         FROM keys GROUP BY grp, family""")
        except sqlite3.Error as exc:
            if cancelled is not None and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                raise cancelled from None
            raise ValueError(_RUN_CAP) from exc
        finally:
            if check is not None:
                self.db.set_progress_handler(None, 0)

    def close(self):
        try:
            if self.db is not None:
                self.db.close()
                self.db = None
        finally:
            if self.scratch is not None:
                self.scratch.cleanup()

    def cleanup_after_error(self):
        try:
            self.close()
        except Exception as exc:
            category = type(exc).__name__
            get_logger().warning("精确计数临时资源清理失败：%s", category)
            if (observe := cleanup_observer.get()) is not None:
                observe("精确计数临时资源", category)

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        if kind is None:
            self.close()
        else:
            self.cleanup_after_error()
