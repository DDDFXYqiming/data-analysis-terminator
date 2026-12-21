"""Per-run row delivery under the existing deployment-admin table policy."""
from __future__ import annotations

import json
import math
import re
import shutil
import sqlite3
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.analysis.portable.exact_keys import DISK_RESERVE
from terminator.data.revisions import storage
from terminator.data.source import engine_of

FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z", re.ASCII)
INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,254}\Z", re.ASCII)
MAX_CELLS = 500_000
HARD_MAX_CELLS = 1_000_000
MAX_BYTES = 32 * 1024**2
MAX_DISK = 64 * 1024**2
_DISK_LIMIT = "明细临时盘余量不足或达到存储上限；未发布部分明细。请缩小明细范围"
_BYTES_LIMIT = "明细原始内容达到大小上限；未发布部分明细。请缩小明细范围"


def fields(params):
    names = params.get("detail_fields")
    if (not isinstance(names, list) or not 1 <= len(names) <= 32
            or any(not isinstance(name, str) or not FIELD.fullmatch(name)
                   or name.startswith("_") or name in {"constructor", "prototype"} for name in names)
            or len(set(names)) != len(names)):
        raise ValueError("只允许明确选取 1–32 个已授权、不重复的原字段")
    return tuple(names)


def cell_budget(grant):
    limit = grant.get("max_cells", MAX_CELLS)
    return limit if type(limit) is int and 1 <= limit <= HARD_MAX_CELLS else None


def policy(context, metric, names, *, es=None, numeric_field=None):
    from terminator.api.table_details import read_table_policy

    pd = context.get("data_profile") or {}
    directory = context.get("profile_path")
    if not directory or context.get("start_date") is not None or context.get("end_date") is not None:
        # A deployment grant attests one saved profile scope, not overrides.
        return None
    directory = Path(directory).absolute()
    grant = read_table_policy(directory, metric)
    if not grant or not isinstance(grant.get("fields"), dict) or cell_budget(grant) is None:
        return None
    if any(not isinstance(grant["fields"].get(name), str) or not grant["fields"][name].strip() for name in names):
        return None
    if not set(names) <= set(pd.get("field_types") or {}) or pd.get("history_origin") or pd.get("connected_read_only"):
        return None
    if (grant.get("row_filters", []) != pd.get("row_filters", [])
            or any((grant.get(key) or None) != (pd.get(key) or None)
                   for key in ("date_field", "month_field", "target_month", "timezone"))):
        return None
    if engine_of(pd) == "duckdb":
        snap = context.get("snapshot")
        if (not snap or snap.owner != directory.name or not grant.get("dataset")
                or snap.dataset != grant["dataset"] or pd.get("dataset_id") != snap.dataset
                or any(snap.schema.get(k) != pd["field_types"][k] for k in names)):
            return None
    else:
        # This native exact scan path cannot prove portable row-level predicates
        # through an ES _source query. Keep the existing fail-closed boundary.
        name = pd.get("es_index")
        if (pd.get("row_filters") or not isinstance(name, str) or not INDEX.fullmatch(name)
                or grant.get("index") != name or context.get("es_index") != name
                or not isinstance(grant.get("index_uuid"), str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{22}", grant["index_uuid"]) or es is None):
            return None
        try:
            api = es.options(request_timeout=2, max_retries=0).indices
            proof = api.get_settings(index=name, name="index.uuid", expand_wildcards="none")
            if set(proof) != {name} or proof[name]["settings"]["index"]["uuid"] != grant["index_uuid"]:
                return None
            mapping = api.get_mapping(index=name, expand_wildcards="none")
            if set(mapping) != {name}:
                return None
            schema = mapping[name]["mappings"]
            stored = schema.get("_source") or {}
            if stored.get("enabled") is False or any(stored.get(k) for k in ("includes", "excludes", "mode")):
                return None
            props = schema.get("properties") or {}
            for field in names:
                spec = props.get(field) or {}
                if spec.get("type") in (None, "alias", "object", "nested") or spec.get("script"):
                    return None
            if numeric_field is not None:
                from terminator.analysis.portable.elasticsearch import ES_TYPES

                actual = props[numeric_field]
                kind = pd["field_types"][numeric_field]
                if (actual.get("type") not in ES_TYPES.get(kind, ()) or actual.get("doc_values") is False
                        or any(k in actual for k in ("normalizer", "null_value", "script"))):
                    return None
        except Exception:  # No new privilege or unverified alias as a fallback.
            return None
    return grant


def value(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, Decimal) and value.is_finite():
        # Preserve an exact original value that does not fit Excel's number model.
        if value == value.to_integral_value():
            return int(value)
        if math.isfinite(approx := float(value)) and Decimal(str(approx)) == value and len(value.as_tuple().digits) <= 15:
            return approx
        return str(value)
    raise ValueError("所选源字段含不能作为原始单元格交付的非标量或无效数值")


class Spool:
    def __init__(self, profile, *, max_cells=None):
        self.temp = self.db = None
        self.count = self.bytes = 0
        self.max_cells = MAX_CELLS if max_cells is None else max_cells
        self.limit_reason = ""
        try:
            root = storage(Path(profile)) / "source-detail-scratch"
            if root.resolve() != root:
                raise ValueError("明细临时根目录不能重定向")
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.temp = TemporaryDirectory(prefix="run-", dir=root)
            self.db = sqlite3.connect(Path(self.temp.name) / "rows.sqlite3")
            self.db.execute("PRAGMA cache_size=-2048")
            self.db.execute("PRAGMA journal_mode=OFF")
            self.db.execute("PRAGMA synchronous=OFF")
            self.db.execute("PRAGMA temp_store=FILE")
            page = self.db.execute("PRAGMA page_size").fetchone()[0]
            allowed = min(MAX_DISK, shutil.disk_usage(root).free - DISK_RESERVE)
            if allowed < 3 * page:
                self.limit_reason = _DISK_LIMIT
                return
            self.db.execute(f"PRAGMA max_page_count={allowed // page}")
            self.db.execute("CREATE TABLE rows (ordinal INTEGER PRIMARY KEY, data BLOB NOT NULL)")
        except (OSError, sqlite3.Error):
            self.close()
            self.limit_reason = _DISK_LIMIT
        except BaseException:
            self.close()
            raise

    @property
    def limited(self):
        return bool(self.limit_reason)

    def add(self, hits, names, *, keep=None):
        if not self.limited:
            try:
                if shutil.disk_usage(self.temp.name).free <= DISK_RESERVE:
                    self.limit_reason = _DISK_LIMIT
            except OSError:
                self.limit_reason = _DISK_LIMIT
        for hit in hits:
            self.count += 1
            if self.limited or (keep is not None and self.count > keep):
                continue
            if self.count * len(names) > self.max_cells:
                self.limit_reason = (
                    f"筛选后的明细超出此指标 {self.max_cells:,} 个单元格预算"
                    f"（{len(names)} 列，最多 {self.max_cells // len(names):,} 行）；"
                    "未发布部分明细。请收窄范围、减少列，或由部署管理员评估预算"
                )
                continue
            src = hit.get("_source")
            if not isinstance(src, dict):
                raise ValueError("取数未返回原始行；未用空对象代替")
            packed = json.dumps([value(src.get(field)) for field in names], ensure_ascii=False,
                                separators=(",", ":")).encode()
            self.bytes += len(packed)
            if self.bytes > MAX_BYTES:
                self.limit_reason = _BYTES_LIMIT
                continue
            try:
                self.db.execute("INSERT INTO rows VALUES (?, ?)", (self.count, packed))
            except (OSError, sqlite3.Error):
                self.limit_reason = _DISK_LIMIT

    def read(self, names):
        if self.limited:
            return []
        return [dict(zip(names, json.loads(blob), strict=True))
                for (blob,) in self.db.execute("SELECT data FROM rows ORDER BY ordinal")]

    def close(self):
        try:
            if self.db is not None:
                self.db.close()
                self.db = None
        finally:
            if self.temp is not None:
                self.temp.cleanup()
                self.temp = None
