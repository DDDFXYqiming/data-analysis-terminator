"""Private bounded ordered store for exact similarity grouping."""
from __future__ import annotations

import os
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

ROW_WINDOW = 50_000
DIMENSION_WINDOW = 50_000
MIB = 1024**2
DISK_RESERVE = 64 * 1024**2
DEFAULT_WORK = 1_000_000_000
MAX_WORK = 5_000_000_000
_LIMIT = "相似核对临时盘预算或存储不可用，未发布不完整统计"

_KEY = "province,grid,theme,month"
_WHERE = "province=? AND grid=? AND theme=? AND month=?"


@dataclass(frozen=True)
class Limits:
    scan_rows: int
    distinct_texts: int
    disk_bytes: int
    work_units: int = DEFAULT_WORK

    @classmethod
    def deployment(cls):
        def bounded(name, default, maximum):
            raw = os.environ.get(name, str(default))
            if not raw.isascii() or not raw.isdecimal() or len(raw) > len(str(maximum)):
                raise ValueError(f"部署配置 {name} 须在 1 至 {maximum} 之间")
            value = int(raw)
            if not 1 <= value <= maximum:
                raise ValueError(f"部署配置 {name} 须在 1 至 {maximum} 之间")
            return value

        return cls(bounded("DAT_SIMILAR_MAX_SCAN_ROWS", 1_000_000, 10_000_000),
                   bounded("DAT_SIMILAR_MAX_DISTINCT_TEXTS", 1_000_000, 2_000_000),
                   bounded("DAT_SIMILAR_MAX_SPOOL_MIB", 512, 2048) * MIB,
                   bounded("DAT_SIMILAR_MAX_WORK_UNITS", DEFAULT_WORK, MAX_WORK))

    def check_scan(self, count, *, trusted=False):
        if count > self.scan_rows:
            scope = "来源已确认" if trusted else "目前已读取至少"
            raise ValueError(f"相似落盘扫描上限 {self.scan_rows:,} 行，{scope} {count:,} 行；"
                             "请由部署方调整 DAT_SIMILAR_MAX_SCAN_ROWS 或缩小授权范围，未发布不完整统计")


class SimilarSpool:
    """Sort/dedupe by full binary keys. No per-partition text list is required."""

    def __init__(self, profile, cache_bytes, *, in_order, limits=None):
        self.scratch = None
        self.db = None
        self.in_order = in_order
        self.limits = limits or Limits.deployment()
        self.partitions_count = self.text_count = 0
        self.cache_kib = cache_bytes // 1024
        try:
            root = None
            if profile is not None:
                from terminator.data.revisions import storage

                root = (storage(Path(profile)) / "similar-scratch").absolute()
                if root.resolve() != root:
                    raise ValueError("相似核对临时目录不能重定向")
                root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.scratch = TemporaryDirectory(prefix="terminator-similar-", dir=root)
            directory = Path(self.scratch.name)
            self.db = sqlite3.connect(directory / "ordered.sqlite")
            page = self.db.execute("PRAGMA page_size").fetchone()[0]
            usable = min(self.limits.disk_bytes, shutil.disk_usage(directory).free - DISK_RESERVE)
            self.disk_limit = usable // page * page
            if usable < page * 10:
                raise ValueError(_LIMIT)
            self.db.execute(f"PRAGMA max_page_count={usable // page}")
            self.db.execute(f"PRAGMA cache_size={-self.cache_kib}")
            self.db.executescript("""
                PRAGMA temp_store=FILE;
                PRAGMA journal_mode=OFF;
                PRAGMA synchronous=OFF;
                CREATE TABLE partitions (
                    province TEXT, grid TEXT, theme TEXT, month TEXT, partial INTEGER NOT NULL,
                    PRIMARY KEY (province,grid,theme,month)
                ) WITHOUT ROWID;
                CREATE TABLE texts (
                    province TEXT, grid TEXT, theme TEXT, month TEXT, text TEXT, pos INTEGER, seq INTEGER NOT NULL,
                    PRIMARY KEY (province,grid,theme,month,text)
                ) WITHOUT ROWID;
                CREATE TABLE representatives (id INTEGER PRIMARY KEY, text TEXT NOT NULL, pos INTEGER, used INTEGER NOT NULL);
                CREATE TABLE dimensions (
                    province TEXT, theme TEXT, month TEXT,
                    groups INTEGER, involved INTEGER, excess INTEGER, pairs INTEGER, best REAL,
                    PRIMARY KEY (province,theme,month)
                ) WITHOUT ROWID;
            """)
            if in_order:
                self.db.execute(f"CREATE INDEX first_seen ON texts ({_KEY},seq)")
        except (sqlite3.Error, OSError) as exc:
            self.close()
            raise ValueError(_LIMIT) from exc
        except BaseException:
            self.close()
            raise

    def add(self, key, text, pos, seq):
        raw_key = (*key[:3], key[3] or "")
        try:
            if text is None:
                added = self.db.execute("INSERT OR IGNORE INTO partitions VALUES (?,?,?,?,1)", raw_key).rowcount
                self.partitions_count += added
                if not added:
                    self.db.execute(f"UPDATE partitions SET partial=1 WHERE {_WHERE}", raw_key)
                return None
            added = self.db.execute("INSERT OR IGNORE INTO texts VALUES (?,?,?,?,?,?,?)",
                                    (*raw_key, text, pos, seq)).rowcount
            if added:
                self.text_count += 1
                if self.text_count > self.limits.distinct_texts:
                    raise ValueError(f"相似落盘不同文本上限 {self.limits.distinct_texts:,} 个"
                                     f"（分区内去重，来源已读取 {seq:,} 行）；请由部署方调整 "
                                     "DAT_SIMILAR_MAX_DISTINCT_TEXTS 或缩小授权范围，未发布不完整统计")
                self.partitions_count += self.db.execute(
                    "INSERT OR IGNORE INTO partitions VALUES (?,?,?,?,0)", raw_key).rowcount
            return bool(added)
        except sqlite3.Error as exc:
            raise self.disk_error(seq) from exc

    def disk_error(self, processed):
        return ValueError(f"{_LIMIT}（有效临时盘上限 {self.disk_limit:,} 字节，已处理或读到 {processed:,} 行）；"
                          "请核对可用磁盘与部署 DAT_SIMILAR_MAX_SPOOL_MIB，未完成的覆盖未知")

    def add_dimension(self, scope, result):
        self.db.execute("""
            INSERT INTO dimensions VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(province,theme,month) DO UPDATE SET
                groups=groups+excluded.groups, involved=involved+excluded.involved,
                excess=excess+excluded.excess, pairs=pairs+excluded.pairs,
                best=COALESCE(MAX(best,excluded.best),best,excluded.best)
        """, (*scope[:2], scope[2] or "", *result))

    def dimensions(self):
        total = self.db.execute("SELECT count(*) FROM dimensions").fetchone()[0]
        rows = [(province, theme, month or None, *values)
                for province, theme, month, *values in self.db.execute(
                    "SELECT * FROM dimensions ORDER BY province,theme,month LIMIT ?", (DIMENSION_WINDOW,))]
        return total, rows

    def partitions(self):
        for province, grid, theme, month, partial in self.db.execute(
                f"SELECT {_KEY},partial FROM partitions ORDER BY {_KEY}"):
            yield (province, grid, theme, month or None), bool(partial)

    def items(self, key):
        order = "seq" if self.in_order else "text"
        return self.db.execute(
            f"SELECT text,pos FROM texts WHERE {_WHERE} ORDER BY {order}", (*key[:3], key[3] or ""))

    def representatives(self):
        return self.db.execute("SELECT id,text,pos,used FROM representatives ORDER BY id")

    def clear_representatives(self):
        self.db.execute("DELETE FROM representatives")

    def add_representative(self, text, pos):
        self.db.execute("INSERT INTO representatives VALUES (NULL,?,?,0)", (text, pos))

    def mark_representative(self, idx):
        self.db.execute("UPDATE representatives SET used=1 WHERE id=?", (idx,))

    def metrics(self):
        pages = self.db.execute("PRAGMA page_count").fetchone()[0]
        size = self.db.execute("PRAGMA page_size").fetchone()[0]
        return {"spool_disk_bytes": pages * size, "spool_cache_bytes": self.cache_kib * 1024,
                "spool_disk_limit_bytes": self.disk_limit, "scan_row_limit": self.limits.scan_rows,
                "distinct_text_limit": self.limits.distinct_texts}

    def close(self):
        try:
            if self.db is not None:
                self.db.close()
                self.db = None
        finally:
            if self.scratch is not None:
                self.scratch.cleanup()
                self.scratch = None
