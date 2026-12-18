from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from terminator.data.adapters import get_data_adapter
from terminator.data.derived_fields import DerivedFields
from terminator.data.field_pool import selected_fields
from terminator.data.source import local
from terminator.logger import get_logger

logger = get_logger()
SQL_TYPES = {
    "string": "VARCHAR", "keyword": "VARCHAR", "text": "VARCHAR", "integer": "INTEGER",
    "number": "DECIMAL(38,12)", "float": "DECIMAL(38,12)", "boolean": "BOOLEAN",
    "date": "DATE", "datetime": "TIMESTAMP", "string_list": "VARCHAR[]",
}


@dataclass(frozen=True)
class Snapshot:
    dataset: str
    version: int
    path: Path
    schema: dict[str, str]
    rows: int
    created: str
    imported: int
    mode: str
    owner: str

    def info(self) -> dict[str, Any]:
        return {
            "datasetId": self.dataset, "version": self.version, "rowCount": self.rows,
            "createdAt": self.created, "imported": self.imported, "mode": self.mode,
        }


def new_id() -> str:
    return "ds_" + uuid4().hex


def directory(profile: Path, data: dict[str, Any]) -> Path:
    key = data.get("dataset_id")
    if not local(data) or not isinstance(key, str) or not re.fullmatch(r"ds_[a-f0-9]{32}", key):
        raise ValueError("本地数据集标识无效")
    root = profile.resolve().parent.parent / "data" / "datasets" / key
    if root.resolve() != root or (root / "versions.sqlite").resolve() != root / "versions.sqlite":
        raise ValueError("本地数据集目录不能使用链接")
    return root


def connect(path: Path, *, read_only: bool = True):
    try:
        import duckdb
    except ImportError as exc:
        raise ValueError("缺少 DuckDB，请更新 DAT 的 Python 依赖") from exc
    return duckdb.connect(str(path), read_only=read_only, config={
        "enable_external_access": "false", "autoinstall_known_extensions": "false",
        "autoload_known_extensions": "false", "threads": "2",
    })


class DatasetVersionUnavailable(ValueError):
    """A retained version has no usable local snapshot file."""


def _snapshot(root: Path, row: tuple) -> Snapshot:
    version, token, schema, count, created, imported, mode, owner = row
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError("数据版本标识无效")
    path = root / f"v{version}-{token}.duckdb"
    if path.resolve() != path or not path.is_file():
        raise DatasetVersionUnavailable(f"本地数据版本 v{version} 文件缺失或不可用，请恢复数据后重试")
    return Snapshot(root.name, version, path, json.loads(schema), count, created, imported, mode, owner)


_COLUMNS = "version, token, fields, row_count, created, imported, mode, owner"


def versions(profile: Path, data: dict[str, Any], limit: int = 1) -> list[Snapshot]:
    root = directory(profile, data)
    manifest = root / "versions.sqlite"
    if not manifest.exists():
        return []
    try:
        with closing(sqlite3.connect(manifest.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            rows = db.execute(f"SELECT {_COLUMNS} FROM versions ORDER BY version DESC LIMIT ?", (limit,)).fetchall()
            return [_snapshot(root, row) for row in rows]
    except sqlite3.Error as exc:
        raise ValueError("本地版本记录暂时不可用，请稍后重试") from exc


def at_version(profile: Path, data: dict[str, Any], version: int) -> Snapshot:
    """Resolve a retained immutable version; never fall back to the current one."""
    root = directory(profile, data)
    manifest = root / "versions.sqlite"
    if not manifest.exists():
        raise DatasetVersionUnavailable("未留存此数据版本")
    try:
        with closing(sqlite3.connect(manifest.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            row = db.execute(f"SELECT {_COLUMNS} FROM versions WHERE version=?", (version,)).fetchone()
    except sqlite3.Error as exc:
        raise ValueError("本地版本记录暂时不可用，请稍后重试") from exc
    if row is None:
        raise DatasetVersionUnavailable("未留存此数据版本")
    return _snapshot(root, row)


def append_parent(snapshot: Snapshot) -> Path | None:
    if snapshot.mode != "append" or snapshot.imported <= 0:
        return None
    root = snapshot.path.parent
    try:
        with closing(sqlite3.connect((root / "versions.sqlite").as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            rows = db.execute(
                f"SELECT {_COLUMNS} FROM versions WHERE version IN (?, ?) ORDER BY version DESC",
                (snapshot.version, snapshot.version - 1),
            ).fetchall()
        if len(rows) != 2 or _snapshot(root, rows[0]) != snapshot:
            return None
        parent = _snapshot(root, rows[1])
        if (parent.rows + snapshot.imported == snapshot.rows and parent.owner == snapshot.owner
                and list(parent.schema.items()) == list(snapshot.schema.items())):
            return parent.path
    except (OSError, sqlite3.Error, ValueError):
        return None
    return None


def current(profile: Path, data: dict[str, Any]) -> Snapshot:
    items = versions(profile, data)
    if not items:
        raise DatasetVersionUnavailable("这个本地数据集还没有有效版本，请先导入文件")
    return items[0]


@contextmanager
def _writer(root: Path) -> Iterator[sqlite3.Connection]:
    root.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(root / "versions.sqlite", timeout=0)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS versions (
                version INTEGER PRIMARY KEY, token TEXT NOT NULL, fields TEXT NOT NULL, row_count INTEGER NOT NULL,
                created TEXT NOT NULL, imported INTEGER NOT NULL, mode TEXT NOT NULL, owner TEXT NOT NULL,
                digest TEXT NOT NULL, identity_fields TEXT NOT NULL)""")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc) or "busy" in str(exc):
            raise ValueError("这个数据集正在更新，请等待本次导入完成") from exc
        raise ValueError("本地版本目录无法写入，请检查空间与权限") from exc


def _append(conn, records, schema: dict[str, str], identity: list[str]) -> tuple[int, str]:
    import pandas as pd

    count = 0
    digest = hashlib.sha256()
    encode = json.JSONEncoder(separators=(",", ":"), ensure_ascii=False, default=str).encode
    columns = [f"c{i}" for i in range(len(schema))]
    batch = []

    def insert():
        frame = pd.DataFrame(batch, columns=columns, dtype=object)
        conn.register("input_batch", frame)
        try:
            conn.execute("INSERT INTO records SELECT * FROM input_batch")
        except Exception as exc:
            raise ValueError("数据与声明的列类型不符，本次导入未发布") from exc
        finally:
            conn.unregister("input_batch")
        batch.clear()

    def canonical(value):
        return format(value, ".12f") if isinstance(value, Decimal) else value

    for row in records:
        values = tuple(canonical(row.get(k)) for k in schema)
        if identity and any(row.get(key) in (None, "") for key in identity):
            raise ValueError("行标识列存在空值，不能合并")
        digest.update(encode(values).encode())
        batch.append(values)
        count += 1
        if len(batch) >= 4096:
            insert()
    if batch:
        insert()
    if not count:
        raise ValueError("文件没有明细行，保留原有数据版本")
    if identity:
        keys = ", ".join(f"c{list(schema).index(name)}" for name in identity)
        if conn.execute(f"SELECT 1 FROM records GROUP BY {keys} HAVING count(*) > 1 LIMIT 1").fetchone():
            raise ValueError("行标识重复。请核对新增文件或使用完整文件替换，原数据不变")
    return count, digest.hexdigest()


def import_local(
    profile: Path, data: dict[str, Any], source: Path, *, replace: bool, expected: int | None = None,
) -> dict[str, Any]:
    if data.get("adapter") != "field_pool":
        raise ValueError("本地分析需要字段池，请先从文件提取字段")
    adapter = get_data_adapter(profile=data)
    check = adapter.validate_source(source)
    if not check.ok:
        raise ValueError("文件校验失败：" + "；".join(check.errors))
    derived = DerivedFields(data)
    schema = {name: data["field_types"][name] for name in selected_fields(data)}
    schema.update(derived.types)
    if any(kind not in SQL_TYPES for kind in schema.values()):
        raise ValueError("数据集中有不支持的列类型")
    identity = data.get("identity_fields") or []

    def load():
        total, rows = adapter.load(source)
        return total, map(derived.apply, rows) if derived.rules else rows

    return publish_rows(profile, data, schema, load, identity=identity, replace=replace, expected=expected)


def publish_rows(profile: Path, data: dict[str, Any], schema: dict[str, str], load, *,
                 identity=None, replace: bool, expected: int | None = None) -> dict[str, Any]:
    """Publish a validated record stream as a separate immutable version."""
    start = time.monotonic()
    root = directory(profile, data)
    identity = identity if identity is not None else []
    if not schema or any(kind not in SQL_TYPES for kind in schema.values()):
        raise ValueError("数据集中有不支持的列类型")
    if not isinstance(identity, list) or any(not isinstance(k, str) or k not in schema for k in identity):
        raise ValueError("行标识只能使用当前数据集字段")
    identity_text = json.dumps(identity)
    pending = None
    try:
        with _writer(root) as manifest:
            last = manifest.execute(f"SELECT {_COLUMNS}, identity_fields FROM versions ORDER BY version DESC LIMIT 1").fetchone()
            prev = _snapshot(root, last[:-1]) if last else None
            if expected is not None and expected != (prev.version if prev else 0):
                raise ValueError("数据集版本已变化，请重新核对导入")
            if prev and prev.owner != profile.name:
                raise ValueError("此方案只读引用已有数据集，请从原方案更新")
            if prev and not replace:
                if prev.schema != schema or last[-1] != identity_text:
                    raise ValueError("字段或行标识与上一版不一致，请使用完整文件替换")
                schema = prev.schema
            version = prev.version + 1 if prev else 1
            token = uuid4().hex
            pending = root / f"v{version}-{token}.duckdb"
            mode = "replace" if replace and prev else "append" if prev else "initial"
            if mode == "append":
                shutil.copyfile(prev.path, pending)
            total, rows = load()
            with closing(connect(pending, read_only=False)) as conn:
                conn.execute("BEGIN TRANSACTION")
                if mode != "append":
                    ddl = ", ".join(f"c{i} {SQL_TYPES[kind]}" for i, kind in enumerate(schema.values()))
                    conn.execute(f"CREATE TABLE records ({ddl})")
                imported, digest = _append(conn, rows, schema, identity)
                row_count = conn.execute("SELECT count(*) FROM records").fetchone()[0]
                expected_rows = imported + (prev.rows if mode == "append" else 0)
                if row_count != expected_rows or imported != total:
                    raise ValueError("导入行数校验失败，未发布新版本")
                conn.execute("COMMIT")
                conn.execute("CHECKPOINT")
            if mode == "append" and manifest.execute(
                "SELECT 1 FROM versions WHERE digest = ? AND version >= "
                "(SELECT max(version) FROM versions WHERE mode IN ('initial', 'replace'))", (digest,),
            ).fetchone():
                raise ValueError("这一批明细已经导入，无需重复追加")
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            manifest.execute("INSERT INTO versions VALUES (?,?,?,?,?,?,?,?,?,?)", (
                version, token, json.dumps(schema), row_count, now, imported, mode, profile.name, digest, identity_text,
            ))
            snap = Snapshot(root.name, version, pending, schema, row_count, now, imported, mode, profile.name)
    except BaseException:
        if pending:
            pending.unlink(missing_ok=True)
            Path(str(pending) + ".wal").unlink(missing_ok=True)
        raise
    logger.info("local import dataset=%s v=%d mode=%s imported=%d rows=%d ms=%d",
                root.name, version, mode, imported, row_count, (time.monotonic() - start) * 1000)
    return {"total": total, "success": imported, "failed": 0, "index": "", "conversionIssues": None, "dataset": snap.info()}
