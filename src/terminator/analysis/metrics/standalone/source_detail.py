"""Only the authorized XLSX pipeline gets source-level detail values."""
from __future__ import annotations

from terminator.analysis.metrics.standalone._record_scan import RecordCollector, scan_query
from terminator.analysis.portable.elasticsearch import _filter
from terminator.analysis.portable.query import primary_query
from terminator.data.detail_delivery import Spool, fields, policy, _LIMIT

NAME = "source_detail"
ROWS = "detail_rows"
SCOPE = "detail_scope_rows"
# Set by the trusted formal workbook path; never by a deserialized profile.
WORKBOOK = "_source_detail_workbook"
RECHECK = "_source_detail_recheck"
_GRANT = "_source_detail_grant"
_CLIENT = "_source_detail_es"


def workbook_metrics(profile):
    defined = {m["id"] for m in profile["metrics"].get("metrics", []) if m.get("module") == NAME}
    return frozenset(spec["metric"] for spec in (profile.get("render", {}).get("ledgers") or {}).values()
                     if spec.get("metric") in defined
                     and any(sheet.get("rows") == ROWS for sheet in spec.get("sheets", [])))


def result(definition, status, note, *, matched=None, rows=None):
    rows = [] if rows is None else rows
    coverage = {"complete": "complete", "empty": "complete", "sample": "limited",
                "limited": "limited", "denied": "denied", "preview_only": "unavailable"}
    return {
        "id": definition.id, "status": status, ROWS: rows,
        SCOPE: [{"status": status, "matched": matched, "returned": len(rows), "reason": note}],
        "rowset_coverage": {ROWS: coverage[status], SCOPE: "complete"},
    }


class Module:
    module = NAME
    PREVIEW_WITHOUT_QUERY = True
    PARAM_SCHEMA = {
        "detail_fields": {"type": "array", "itemType": "string", "desc": "明确列出已获准的原始字段", "required": True},
        "detail_sample_size": {"type": "integer", "desc": "可选：仅交付前 1–200 条样本，不作为全量"},
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def scan_fields(self, definition):
        return list(fields(definition.params))

    def required_scan_field(self, definition):
        return self.scan_fields(definition)[0]

    def record_scan_allowed(self, definition, context):
        names = fields(definition.params)
        cap = definition.params.get("detail_sample_size")
        if cap is not None and (type(cap) is not int or not 1 <= cap <= 200):
            raise ValueError("明细样本大小必须为 1–200 的整数")
        if definition.inputs or definition.params.get("scope", "default") != "default":
            raise ValueError("原始明细只读取已授予的当前方案范围")
        if definition.id not in context.get(WORKBOOK, ()):
            return False
        client = context.get("es")
        grant = policy(context, definition.id, names, es=client)
        if not grant:
            return False
        context[_GRANT], context[_CLIENT] = grant, client
        return True

    def build_query(self, definition, context):
        if not context.get(_GRANT):
            return None
        # Exactly the same canonical window as a portable aggregate.
        return scan_query({"query": _filter(primary_query(context))}, self.scan_fields(definition))

    def requires_exact_scan(self, definition):
        return True

    def normalize(self, definition, response, context):
        if definition.id not in context.get(WORKBOOK, ()):
            return result(definition, "preview_only", "普通预览不读取原始值；仅已授权的正式工作簿可交付明细")
        return result(definition, "denied", "没有当前数据源、范围和字段的逐行授权；没有读取原始值")

    def normalize_pages(self, definition, pages, context):
        with self.record_collector(definition, context) as sink:
            for page in pages:
                sink.consume(page)
            return sink.finish()

    def record_collector(self, definition, context):
        if not context.get(_GRANT):
            raise ValueError("未授权逐行读取")
        names = fields(definition.params)
        cap = definition.params.get("detail_sample_size")
        spool = Spool(context["profile_path"])

        def recheck():
            return policy(context, definition.id, names, es=context.get(_CLIENT)) == context[_GRANT]

        def finish():
            if not recheck():
                return result(definition, "denied", "逐行授权已变化；没有发布原始值")
            if spool.limited:
                return result(definition, "limited", _LIMIT, matched=spool.count)
            rows = spool.read(names)
            state = ("empty" if not spool.count else "sample" if cap is not None else "complete")
            note = {"empty": "授权范围实际为空", "sample": "仅交付显式选择的样本，不能代表原始全量",
                    "complete": "授权范围内完整原始行；相同业务键或相同行均原样保留"}[state]
            return {**result(definition, state, note, matched=spool.count, rows=rows),
                    **({RECHECK: recheck} if rows else {})}

        return RecordCollector(lambda page: spool.add(page, names, keep=cap), finish, spool.close)
