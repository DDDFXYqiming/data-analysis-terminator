"""Private bounded ordered store for exact similarity grouping."""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_ROWS = 1_000_000
MAX_PARTITIONS = 50_000
DISK_BYTES = 512 * 1024**2
DISK_RESERVE = 64 * 1024**2
_LIMIT = "相似核对临时盘预算或存储不可用，未发布不完整统计"

_KEY = "province,grid,theme,month"
_WHERE = "province=? AND grid=? AND theme=? AND month=?"


class SimilarSpool:
    """Sort/dedupe by full binary keys. No per-partition text list is required."""

    def __init__(self, profile, cache_bytes, *, in_order):
        self.scratch = None
        self.db = None
        self.in_order = in_order
        self.partitions_count = 0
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
            usable = min(DISK_BYTES, shutil.disk_usage(directory).free - DISK_RESERVE)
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
        if seq > MAX_ROWS:
            raise ValueError(f"相似落盘核对超过 {MAX_ROWS} 条授权输入；未发布不完整统计")
        raw_key = (*key[:3], key[3] or "")
        try:
            added = self.db.execute("INSERT OR IGNORE INTO partitions VALUES (?,?,?,?,0)", raw_key).rowcount
            self.partitions_count += added
            if self.partitions_count > MAX_PARTITIONS:
                raise ValueError(f"相似落盘核对超过 {MAX_PARTITIONS} 个可交付分区；未发布不完整统计")
            if text is None:
                self.db.execute(f"UPDATE partitions SET partial=1 WHERE {_WHERE}", raw_key)
                return None
            return bool(self.db.execute("INSERT OR IGNORE INTO texts VALUES (?,?,?,?,?,?,?)",
                                        (*raw_key, text, pos, seq)).rowcount)
        except sqlite3.Error as exc:
            raise ValueError(_LIMIT) from exc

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
        return {"spool_disk_bytes": pages * size, "spool_cache_bytes": self.cache_kib * 1024}

    def close(self):
        try:
            if self.db is not None:
                self.db.close()
                self.db = None
        finally:
            if self.scratch is not None:
                self.scratch.cleanup()
                self.scratch = None
