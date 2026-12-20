"""Versioned, profile-local business evidence; only declared fields are retained."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from calendar import monthrange
from pathlib import Path
from urllib.parse import urlsplit

from terminator.data.revisions import digest
from terminator.data.source import engine_of

MAX_ROWS = 200
MAX_TEXT = 400
ID = re.compile(r"ev_[a-f0-9]{32}")
MONTH = re.compile(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])")
INTEGER = re.compile(r"[0-9]{1,10}")


@dataclass(frozen=True)
class Schema:
    title: str
    keys: tuple[str, ...]
    required: tuple[str, ...]
    fields: dict[str, str]


# Canonical meanings, not source header spellings. User-provided identifying
# columns and raw attachments are never retained or read by a metric.
SCHEMAS = {
    "personnel": Schema("人员底表", ("period", "region"), ("people",),
                        {"period": "账期", "region": "地区编码", "people": "人数"}),
    "feedback": Schema("反馈与回执", ("period", "region", "ref"), ("state",),
                       {"period": "账期", "region": "地区编码", "ref": "业务回执键",
                        "state": "回执状态（已收到/待回复/无反馈）", "feedback": "已脱敏反馈事实",
                        "reply": "已脱敏回复记录"}),
    "history": Schema("历史问题", ("ref",), ("phrase", "province"),
                      {"ref": "历史记录键", "phrase": "完整标签", "province": "原地区范围",
                       "year": "历史期", "category": "旧分类", "problem": "已脱敏历史问题",
                       "resolved": "历史状态"}),
    "classification": Schema("两级分类", ("period", "parent", "child"), ("definition",),
                             {"period": "账期", "parent": "父级键", "child": "子级键",
                              "definition": "标准定义", "aliases": "实际别名"}),
    "review": Schema("人工复核", ("period", "kind", "ref"), (),
                     {"period": "账期", "kind": "证据类别", "ref": "证据对象键",
                      "meaning": "含义", "cause": "原因假设", "review": "待核",
                      "owner": "责任角色（非个人）", "advice": "人工建议", "priority": "优先级",
                      "baseline": "基线", "indicator": "观察指标", "gap": "缺少什么",
                      "verify": "怎么核实", "locked": "已核实锁定", "evidence_ref": "核对依据标记"}),
}


class EvidenceUnavailable(ValueError):
    """Missing or no longer authorized; never replace a fixed version silently."""


class EvidenceChanged(ValueError):
    """Review receipt is no longer the state that is about to be saved."""


@dataclass(frozen=True)
class Snapshot:
    source: str
    version: int
    mode: str
    title: str
    created_at: str
    content_digest: str
    fields: tuple[str, ...]
    rows: tuple[dict, ...]
    complete_receipts: bool = False

    def info(self):
        return {"id": self.source, "version": self.version, "mode": self.mode, "title": self.title,
                "createdAt": self.created_at, "fields": self.fields, "rowCount": len(self.rows),
                "completeReceipts": self.complete_receipts}


def connection_stamp(settings=None) -> str | None:
    if settings is None:
        from terminator.config.settings import get_settings

        settings = get_settings()
    try:
        base = urlsplit(settings.es_url)
        if base.scheme not in ("http", "https") or not base.hostname:
            return None
        port = base.port or (443 if base.scheme == "https" else 80)
        # Keep both possible account selectors in the grant; do not even
        # inspect credential values to determine which selector is active.
        return digest([base.scheme, base.hostname, port, base.path.rstrip("/"),
                       settings.es_user or "", base.username or ""])
    except (TypeError, ValueError):
        return None


def scope(data: dict, *, origin: str | None = None) -> str:
    """Use existing profile scope. Never treat a restricted group as a whole denominator."""
    engine = engine_of(data)
    if data.get("row_filters") not in (None, []):
        raise EvidenceUnavailable("当前方案有行级限制，无法确认辅助资料适用相同权限，未读取资料")
    target = data.get("dataset_id") if engine == "duckdb" else data.get("es_index")
    if (engine not in {"duckdb", "elasticsearch"} or not isinstance(target, str)
            or not target or target == "_all" or len(target) > 255 or any(c.isspace() or c in "*?,/:\\[]" for c in target)):
        raise EvidenceUnavailable("需在当前方案明确绑定单个数据源，不能沿用全局默认源或不明确范围")
    if engine == "elasticsearch":
        actual = origin or connection_stamp()
        if actual is None:
            raise EvidenceUnavailable("不能确认当前 Elasticsearch 的连接身份，未读取辅助资料")
        return digest([engine, target, data.get("connected_read_only") is True, actual])
    return digest([engine, target, data.get("connected_read_only") is True])


def path_for(profile: Path) -> Path:
    profile = profile.resolve()
    path = profile.parent.parent / "data" / "auxiliary-evidence" / digest(str(profile)) / "versions.sqlite"
    if path.resolve() != path:
        raise EvidenceUnavailable("辅助资料目录不能转向其它位置")
    return path


def spec(mode: str) -> Schema:
    if not isinstance(mode, str) or mode not in SCHEMAS:
        raise ValueError("请选择要导入或维护的业务资料类型")
    return SCHEMAS[mode]


def source_ref(source, version=None):
    if not isinstance(source, str) or not ID.fullmatch(source):
        raise ValueError("请选择当前方案的辅助资料")
    if version is not None and (type(version) is not int or not 1 <= version <= 2147483647):
        raise ValueError("请从当前方案选择有效资料版本，不填表示随本次快照")
    return source, version


def _text(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("文字资料须按原文本读取")
    value = value.strip()
    if not value:
        return None
    if len(value) > MAX_TEXT or not value.isprintable():
        raise ValueError(f"每个业务文本不超过 {MAX_TEXT} 字，不含控制字符")
    if value.startswith(("=", "+", "-", "@")):
        raise ValueError("不接受公式形态的文本，请提供已脱敏的普通业务文字")
    return value


def _value(key, value):
    if isinstance(value, str) and not value.strip() or value is None:
        return None
    if key == "people":
        if type(value) is int and 0 <= value <= 2147483647:
            return value
        if isinstance(value, str) and INTEGER.fullmatch(value.strip()) and int(value) <= 2147483647:
            return int(value)
        raise ValueError("人数应为非负整数；未知请留空，不要填 0")
    if key == "locked":
        if type(value) is bool:
            return value
        if value in ("是", "否"):
            return value == "是"
        raise ValueError("人工锁定列只接受是或否")
    value = _text(value)
    if key == "period" and value and not MONTH.fullmatch(value):
        raise ValueError("资料账期使用 YYYY-MM")
    if key == "state" and value not in {"已收到", "待回复", "无反馈"}:
        raise ValueError("回执状态选已收到、待回复或无反馈；未接入不填成无反馈")
    return value


def prepare(data, *, mode, title, fields, rows, duplicate="reject", source=None, expected=0,
            complete_receipts=False):
    schema = spec(mode)
    if type(complete_receipts) is not bool or complete_receipts and mode != "feedback":
        raise ValueError("只有已核定完整范围的回执资料可以声明为完整")
    if (not isinstance(fields, (list, tuple)) or not fields or any(not isinstance(v, str) for v in fields)
            or len(fields) != len(set(fields)) or not set(fields) <= schema.fields.keys()
            or not set(schema.keys + schema.required) <= set(fields)):
        raise ValueError("请选择业务键、必要列及确需保留的公开列")
    if duplicate not in ("reject", "identical"):
        raise ValueError("重复键只允许拒绝或折叠全部值一致的记录")
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise ValueError(f"每份资料最多 {MAX_ROWS} 条记录；可用只有表头的资料登记真空")
    title = _text(title)
    if not title or len(title) > 80:
        raise ValueError("请填写不超过 80 字的资料名称")
    if type(expected) is not int or not 0 <= expected < 2147483647:
        raise ValueError("需要当前资料版本才能确认替换")
    if source is None:
        if expected:
            raise ValueError("新资料请不要填写替换版本")
    else:
        source_ref(source)
        if not expected:
            raise ValueError("替换资料必须选择它的当前版本")

    normalized = {}
    fixed_fields = tuple(key for key in schema.fields if key in fields)
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not set(row) <= set(fixed_fields):
            raise ValueError(f"第 {i} 条资料包含未选择的业务列")
        try:
            item = {key: _value(key, row.get(key)) for key in fixed_fields}
            grain = tuple(item[k] for k in schema.keys)
            if any(v is None for v in grain):
                raise ValueError("业务键未填全")
            if mode != "personnel" and any(item[k] is None for k in schema.required):
                raise ValueError("必需的业务值为空")
            if mode == "feedback" and item["state"] == "无反馈" and any(item.get(k) for k in ("feedback", "reply")):
                raise ValueError("无反馈回执不能同时含反馈或回复内容")
            if mode == "review" and item.get("locked") and not item.get("evidence_ref"):
                raise ValueError("已锁定说明须注明核对依据")
            if mode == "history":
                from terminator.analysis.metrics.standalone.history_list import parse_source
                parse_source({"rows": [{k: value for k, value in item.items() if k != "ref" and value is not None}]})
            if grain in normalized and (duplicate != "identical" or normalized[grain] != item):
                raise ValueError("业务键重复，未选择任意一条")
            normalized[grain] = item
        except ValueError as exc:
            raise ValueError(f"第 {i} 条资料：{exc}") from None

    if mode == "history":
        from terminator.analysis.metrics.standalone.history_list import parse_source

        parse_source({"rows": [{k: v for k, v in row.items() if k != "ref" and v is not None}
                               for row in normalized.values()]})
    payload = {
        "grant": scope(data), "mode": mode, "title": title, "fields": fixed_fields,
        "rows": list(normalized.values()), "source": source, "expected": expected,
        "complete_receipts": complete_receipts,
    }
    return payload, {"token": digest(payload), "nextVersion": expected + 1,
                     "rowCount": len(normalized), "duplicateRows": len(rows) - len(normalized),
                     "fields": fixed_fields, "completeReceipts": complete_receipts}


@contextmanager
def _reader(profile: Path):
    path = path_for(profile)
    if not path.is_file():
        yield None
        return
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            yield db
    except sqlite3.Error as exc:
        raise EvidenceUnavailable("辅助资料版本记录暂不可读取") from exc


def _make_snapshot(row):
    source, version, mode, title, stamp, token, encoded = row
    content = json.loads(encoded)
    if digest(content) != token:
        raise EvidenceUnavailable("资料内容与留存版本不一致")
    return Snapshot(source, version, mode, title, stamp, token, tuple(content["fields"]), tuple(content["rows"]), bool(content.get("complete_receipts")))


_SELECT = "source, version, mode, title, created_at, token, body"


def inventory(profile: Path, data: dict):
    grant = scope(data)
    with _reader(profile) as db:
        if db is None:
            return []
        # Header-only query: source selection will not expose anyone's evidence cells.
        rows = db.execute("""SELECT source, version, mode, title, created_at, row_count
                            FROM versions WHERE grant = ? ORDER BY source, version DESC""", (grant,)).fetchall()
    return [{"id": i, "version": v, "mode": m, "title": t, "createdAt": stamp, "rowCount": n}
            for i, v, m, t, stamp, n in rows]


def load(profile: Path, data: dict, source: str, version: int | None, *, mode: str):
    grant = scope(data)
    source_ref(source, version)
    spec(mode)
    with _reader(profile) as db:
        row = None
        if db is not None:
            condition = " AND version = ?" if version is not None else ""
            args = (source, grant, mode) if version is None else (source, grant, mode, version)
            row = db.execute(f"SELECT {_SELECT} FROM versions WHERE source = ? AND grant = ? AND mode = ?"
                             f"{condition} ORDER BY version DESC LIMIT 1", args).fetchone()
    if row is None:
        raise EvidenceUnavailable("当前方案所选资料或版本未接入、已换源或不可用")
    return _make_snapshot(row)


def review_replacement(profile: Path, data: dict, payload: dict, review: dict):
    if payload["source"] is None:
        return {**review, "previousRows": 0, "newKeys": len(payload["rows"]), "missingKeys": 0}
    previous = load(profile, data, payload["source"], None, mode=payload["mode"])
    if previous.version != payload["expected"]:
        raise EvidenceChanged("资料已更新，请重新预览")
    if not set(previous.fields) <= set(payload["fields"]):
        raise ValueError("替换版本不能删除原公开列，请保留旧引用或另建资料")
    keys = spec(payload["mode"]).keys
    old = {tuple(row[k] for k in keys) for row in previous.rows}
    new = {tuple(row[k] for k in keys) for row in payload["rows"]}
    return {**review, "previousRows": len(previous.rows), "newKeys": len(new - old), "missingKeys": len(old - new)}


def publish(profile: Path, data: dict, payload: dict, reviewed: str):
    if payload["grant"] != scope(data) or reviewed != digest(payload):
        raise EvidenceChanged("资料、映射或授权与预览不一致，请重新预览")
    review_replacement(profile, data, payload, {})
    source = payload["source"] or "ev_" + reviewed[:32]
    body = {"fields": payload["fields"], "rows": payload["rows"], "complete_receipts": payload["complete_receipts"]}
    encoded, token = json.dumps(body, ensure_ascii=False, separators=(",", ":")), digest(body)
    if len(encoded.encode()) > 2 * 1024**2:
        raise ValueError("选中的业务字段过多，请减少保留列")
    destination = path_for(profile)
    try:
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(destination, timeout=2)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS versions (
                source TEXT NOT NULL, version INTEGER NOT NULL, grant TEXT NOT NULL, mode TEXT NOT NULL,
                title TEXT NOT NULL, created_at TEXT NOT NULL, token TEXT NOT NULL, row_count INTEGER NOT NULL,
                body TEXT NOT NULL, PRIMARY KEY(source, version))""")
            db.execute("BEGIN IMMEDIATE")
            prev = db.execute("SELECT max(version) FROM versions WHERE source = ?", (source,)).fetchone()[0] or 0
            if prev != payload["expected"]:
                raise EvidenceChanged("资料已更新，请重新预览")
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            db.execute("INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (source, prev+1, payload["grant"], payload["mode"], payload["title"], stamp, token,
                        len(payload["rows"]), encoded))
    except sqlite3.Error as exc:
        raise EvidenceUnavailable("辅助资料版本暂不能保存，原版本未改变") from exc
    return Snapshot(source, prev+1, payload["mode"], payload["title"], stamp, token,
                    tuple(payload["fields"]), tuple(payload["rows"]), payload["complete_receipts"])


def window_rows(snap: Snapshot, context: dict):
    """A whole-period material never serves a partially observed month's denominator."""
    if "period" not in spec(snap.mode).keys:
        return list(snap.rows)
    data = context.get("data_profile") or {}
    target = str(data.get("target_month") or "").strip()
    if re.fullmatch(r"[1-9][0-9]{3}(?:0[1-9]|1[0-2])", target):
        target = target[:4] + "-" + target[4:]
    if target and not MONTH.fullmatch(target):
        raise EvidenceUnavailable("方案目标月不能与辅助资料账期对齐")
    dates = []
    for key in ("start_date", "end_date"):
        raw = context.get(key)
        try:
            parsed = date.fromisoformat(raw) if raw else None
        except (TypeError, ValueError):
            raise EvidenceUnavailable("辅助资料需使用按月对齐的日期范围") from None
        if parsed:
            boundary = 1 if key == "start_date" else monthrange(parsed.year, parsed.month)[1]
            if parsed.day != boundary:
                raise EvidenceUnavailable("辅助资料只能与完整月份使用，部分月份不能套用整月资料")
        dates.append(parsed.isoformat()[:7] if parsed else None)
    start, end = dates
    return [row for row in snap.rows if (not target or row["period"] == target)
            and (not start or row["period"] >= start) and (not end or row["period"] <= end)]


def binding(item: dict):
    module = item.get("module")
    if module == "auxiliary_evidence":
        mode, source, version = item.get("evidence_mode"), item.get("evidence_source"), item.get("evidence_version")
        spec(mode)
        return (*source_ref(source, version), mode) if source else None
    if module == "history_compare" and item.get("history_evidence_source"):
        return (*source_ref(item["history_evidence_source"], item.get("history_evidence_version")), "history")
    return None


def freeze(profile: Path, data: dict, items, *, origin: str | None = None) -> dict:
    """Pin one immutable version per selected binding; explicit unavailable is not a fallback."""
    snapshots = {}
    references = set(filter(None, (binding(item) for item in items)))
    if not references:
        return snapshots
    try:
        grant = scope(data, origin=origin)
        # The manifest and the selected immutable rows are read within one
        # SQLite read transaction, so all 'current' selections see one state.
        with _reader(profile) as db:
            if db is None:
                return dict.fromkeys(references)
            db.execute("BEGIN")
            for source, version, mode in references:
                condition = " AND version = ?" if version is not None else ""
                arguments = (source, grant, mode) if version is None else (source, grant, mode, version)
                row = db.execute(f"SELECT {_SELECT} FROM versions WHERE source = ? AND grant = ? AND mode = ?"
                                 f"{condition} ORDER BY version DESC LIMIT 1", arguments).fetchone()
                snapshots[source, version, mode] = _make_snapshot(row) if row else None
    except EvidenceUnavailable:
        return dict.fromkeys(references)
    return snapshots


def stamp(snapshots: dict) -> str:
    return digest(sorted(
        (key[0], key[1] or 0, key[2], s.version if s else 0, s.content_digest if s else None)
        for key, s in snapshots.items()
    ))


def snapshot_for(definition, context, *, module=None):
    item = {**definition.params, "module": module or definition.module}
    ref = binding(item)
    if ref is None:
        return None
    captured = context.get("auxiliary_evidence")
    if captured is None and context.get("profile_path"):
        captured = freeze(Path(context["profile_path"]), context.get("data_profile") or {}, [item],
                          origin=context.get("auxiliary_evidence_origin"))
    return (captured or {}).get(ref)
