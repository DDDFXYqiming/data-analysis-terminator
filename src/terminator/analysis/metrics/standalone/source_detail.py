"""Only the authorized XLSX pipeline gets source-level detail values."""
from __future__ import annotations

from decimal import Decimal

from terminator.analysis.metrics.standalone._record_scan import RecordCollector, scan_query
from terminator.analysis.portable.elasticsearch import _filter
from terminator.analysis.portable.definition import AnalysisSpec, Condition, Measure, NUMERIC, literal
from terminator.analysis.portable.query import bind
from terminator.data.detail_delivery import FIELD, Spool, cell_budget, fields, policy

NAME = "source_detail"
ROWS = "detail_rows"
SCOPE = "detail_scope_rows"
# Set by the trusted formal workbook path; never by a deserialized profile.
WORKBOOK = "_source_detail_workbook"
RECHECK = "_source_detail_recheck"
_GRANT = "_source_detail_grant"
_CLIENT = "_source_detail_es"



def _range(params, data):
    field = params.get("detail_range_field")
    low, high = params.get("detail_min"), params.get("detail_max")
    if field in (None, "") and low is None and high is None:
        return None, []
    types = data.get("field_types") or {}
    if not isinstance(field, str) or not FIELD.fullmatch(field) or field.startswith("_") or types.get(field) not in NUMERIC:
        raise ValueError("请选择当前方案已声明的数值筛选列")
    if low is None and high is None:
        raise ValueError("数值筛选须填写下限或上限")
    bounds = [Condition(field=field, op=op, value=v)
              for op, v in (("gte", low), ("lte", high)) if v is not None]
    values = [literal(item.value, types[field]) for item in bounds]
    if len(values) == 2 and values[0] > values[1]:
        raise ValueError("明细筛选下限不能大于上限")
    return field, bounds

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
        "detail_range_field": {"type": "string", "fieldType": "numeric",
                               "desc": "可选：收窄本工作表的已授权数值列（无需输出该列）"},
        "detail_min": {"type": "number", "desc": "可选：至少此值，含端点；空值不匹配"},
        "detail_max": {"type": "number", "desc": "可选：至多此值，含端点；空值不匹配"},
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def scan_fields(self, definition):
        selected = list(fields(definition.params))
        filter_field = definition.params.get("detail_range_field")
        if filter_field and filter_field not in selected:
            selected.append(filter_field)
        return selected

    def record_query(self, definition, context):
        _, bounds = _range(definition.params, context["data_profile"])
        return bind(AnalysisSpec(measures=[Measure(key="records", op="count")], filters=bounds), context)

    def required_scan_field(self, definition):
        return self.scan_fields(definition)[0]

    def record_scan_allowed(self, definition, context):
        fields(definition.params)
        cap = definition.params.get("detail_sample_size")
        if cap is not None and (type(cap) is not int or not 1 <= cap <= 200):
            raise ValueError("明细样本大小必须为 1–200 的整数")
        if definition.inputs or definition.params.get("scope", "default") != "default":
            raise ValueError("原始明细只读取已授予的当前方案范围")
        filter_field, _ = _range(definition.params, context.get("data_profile") or {})
        if definition.id not in context.get(WORKBOOK, ()):
            return False
        client = context.get("es")
        grant = policy(context, definition.id, self.scan_fields(definition), es=client, numeric_field=filter_field)
        if not grant:
            return False
        context[_GRANT], context[_CLIENT] = grant, client
        return True

    def build_query(self, definition, context):
        if not context.get(_GRANT):
            return None
        # Exactly the same canonical window as a portable aggregate.
        return scan_query({"query": _filter(self.record_query(definition, context))}, self.scan_fields(definition))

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
        selected = self.scan_fields(definition)
        filter_field, bounds = _range(definition.params, context["data_profile"])
        limits = [(item.op, Decimal(str(item.value))) for item in bounds]
        spool = Spool(context["profile_path"], max_cells=cell_budget(context[_GRANT]))

        def recheck():
            return policy(context, definition.id, selected, es=context.get(_CLIENT),
                          numeric_field=filter_field) == context[_GRANT]

        def consume(page):
            if filter_field is not None:
                # ES mappings can coerce a source string or index multiple
                # values. Confirm these originals really satisfy the same
                # scalar range before handing any of the permitted cells out.
                for hit in page:
                    raw = (hit.get("_source") or {}).get(filter_field)
                    if type(raw) not in (int, float, Decimal):
                        raise ValueError("明细筛选列含不能证明的原始数值；没有发布局部明细")
                    number = Decimal(str(raw))
                    if (not number.is_finite() or any(
                            number < edge if op == "gte" else number > edge
                            for op, edge in limits)):
                        raise ValueError("原始数值与明细筛选条件不一致；没有发布局部明细")
            spool.add(page, names, keep=cap)

        def finish():
            if not recheck():
                return result(definition, "denied", "逐行授权已变化；没有发布原始值")
            if spool.limited:
                return result(definition, "limited", spool.limit_reason, matched=spool.count)
            rows = spool.read(names)
            state = ("empty" if not spool.count else "sample" if cap is not None else "complete")
            note = {"empty": "授权范围实际为空", "sample": "仅交付显式选择的样本，不能代表原始全量",
                    "complete": "授权范围内完整原始行；相同业务键或相同行均原样保留"}[state]
            if filter_field is not None:
                note += "；已先应用授权数值筛选（含端点，排除空值）"
            return {**result(definition, state, note, matched=spool.count, rows=rows),
                    **({RECHECK: recheck} if rows else {})}

        return RecordCollector(consume, finish, spool.close)
