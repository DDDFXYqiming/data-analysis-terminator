"""Keep versioned material, deterministic upstream checks and suggestions separate."""
from __future__ import annotations

import json
from math import isfinite

from terminator.analysis.metrics.result_contract import column, composition_coverage, composition_fields, describe
from terminator.data import auxiliary_evidence as sources
from terminator.data.revisions import digest
from terminator.logger import get_logger

TYPE = "auxiliary_evidence"
LOGGER = get_logger()
FACT_FIELDS = {"value": "当前量", "numerator": "分子", "denominator": "分母", "intersection": "交集"}


def doc(kind, desc, **options):
    return {"type": kind, "desc": desc, **options}


def declared(params=None):
    mode = (params or {}).get("evidence_mode")
    if mode is None:
        return {}
    schema = sources.spec(mode)
    result = {key: column("string", nullable=key not in schema.keys, group=key in schema.keys)
              for key in schema.fields}
    if mode == "personnel":
        result["people"] = column("integer", "人", nullable=True)
    if mode in ("classification", "review"):
        result.update({f"fact_{name}": column("number", nullable=True) for name in FACT_FIELDS})
        result["fact_basis"] = column("string", nullable=True)
        result["evidence_state"] = column("string")
    if mode == "review":
        result["locked"] = column("boolean", nullable=True)
        result["model_hypothesis"] = column("string", nullable=True)
        result["model_verify"] = column("string", nullable=True)
        result["model_state"] = column("string")
    if mode == "feedback":
        result["feedback_count"] = column("integer", "条")
    result["source_version"] = column("integer", nullable=True)
    return result


def binding(item, definitions):
    mode = item.get("evidence_mode")
    schema = sources.spec(mode)
    if mode == "history":
        raise ValueError("历史问题请使用已有历史标签核对")
    ref = sources.binding(item)
    if ref is None:
        raise ValueError("请先选择该资料的授权版本")
    if item.get("scope", "default") != "default":
        raise ValueError("辅助资料只能使用当前方案的报告范围")
    inputs = item.get("inputs") or {}
    fact_keys = {k: item.get("evidence_fact_"+k) for k in schema.keys}
    values = {k: item["evidence_fact_"+k] for k in FACT_FIELDS if item.get("evidence_fact_"+k)}
    if not inputs:
        if item.get("evidence_fact_rows") or any(fact_keys.values()) or values or item.get("evidence_model") is True:
            raise ValueError("请先选已保存的完整统计行集")
        return None
    if mode not in ("classification", "review") or not isinstance(inputs, dict) or set(inputs) != {"facts"}:
        raise ValueError("只有分类资料和人工复核可绑定一个已声明的事实行集")
    upstream = definitions.get(inputs["facts"])
    if not upstream or inputs["facts"] == item.get("id"):
        raise ValueError("请选择同方案另一个已保存统计指标")
    rows = item.get("evidence_fact_rows")
    if not isinstance(rows, str):
        raise ValueError("请选择公开的完整事实行集")
    public = composition_fields(describe(upstream["module"], upstream), rows)
    keys = {name: public.get(name, {}) for name in fact_keys.values() if isinstance(name, str)}
    if (len(keys) != len(fact_keys) or set(keys) != {key for key, col in public.items() if col.get("group")}
            or not all(keys.values()) or any(s.get("type") not in ("string", "scalar") for s in keys.values())):
        raise ValueError("业务键须与公开事实行集的完整文字粒度一一对应；不能仅按行号或裁掉键")
    if ("value" not in values or len(set(values.values())) != len(values) or any(
            not isinstance(name, str) or public.get(name, {}).get("type") not in {"integer", "number"}
            for name in values.values())):
        raise ValueError("请选择不同且公开的数值列")
    if mode == "review" and ("numerator" in values) != ("denominator" in values):
        raise ValueError("分子和分母须成对选择，不能用一个数替另一项")
    return rows, fact_keys, values, public


def _facts(cfg, result):
    if not cfg or not result:
        return None
    rowset, keys, values, public = cfg
    if composition_coverage(result, rowset) != "complete":
        return None
    records = result.get(rowset)
    if not isinstance(records, list):
        return None
    output = {}
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("事实行集出现非业务记录")
        key = tuple(row.get(name) for name in keys.values())
        data = {out: row.get(source) for out, source in values.items()}
        if any(not isinstance(v, str) or not v.strip() for v in key):
            raise ValueError("事实表缺少明确业务键，不能把缺键和真零混合")
        if key in output or any(v is not None and (type(v) not in (int, float) or not isfinite(v))
                                for v in data.values()):
            raise ValueError("事实表存在重复业务键或非数值字段，未按顺序猜测")
        output[key] = data
    units = result.get("units") or {}
    if any(public[name].get("unit") and units.get(name) and public[name]["unit"] != units[name]
           for name in values.values()):
        raise ValueError("事实口径单位已变化，不能和本资料联读")
    return output, {f"fact_{out}": public[name].get("unit") or units.get(name, "") for out, name in values.items()}


def _advice(facts):
    """Input only numeric, structured evidence. Never send attachments, keys or free-form notes."""
    from terminator.llm_client import get_llm_client

    llm = get_llm_client()
    if not llm.is_available:
        return {}
    request = [{"row": i, "facts": {key: value for key, value in row.items() if value is not None}}
               for i, row in facts[:25]]
    try:
        answer = llm.chat(json.dumps(request, ensure_ascii=False),
                          "只能据给出的数字写待核假设和怎么核实，不补数值、责任人、结论或来源。"
                          "仅回 JSON 数组，每项包含 row（保持所给数字编号）、hypothesis、verify。")
        predictions = json.loads(answer) if isinstance(answer, str) and len(answer) <= 20000 else None
        if not isinstance(predictions, list) or len(predictions) > len(request):
            return {}
        accepted = {}
        allow = {row["row"] for row in request}
        for item in predictions:
            if (not isinstance(item, dict) or set(item) != {"row", "hypothesis", "verify"}
                    or type(item["row"]) is not int or item["row"] not in allow or item["row"] in accepted):
                return {}
            hypothesis, verify = (sources._text(item[k]) for k in ("hypothesis", "verify"))
            if hypothesis and verify:
                accepted[item["row"]] = (hypothesis, verify)
        return accepted
    except Exception:
        LOGGER.info("辅助材料模型建议不可用，确定性事实不变")
        return {}


class Module:
    module = TYPE
    CONSTANT_EXPRESSION = True
    PREVIEW_WITHOUT_QUERY = True
    PARAM_SCHEMA = {
        "evidence_mode": doc("enum", "资料类型", options=["personnel", "feedback", "classification", "review"],
                             required=True, formOmit="由资料绑定面板选择"),
        "evidence_source": doc("string", "当前方案资料", required=True, formOmit="由资料绑定面板选择"),
        "evidence_version": doc("integer", "固定资料版本", formOmit="由资料绑定面板选择"),
        "evidence_fact_rows": doc("string", "公开事实行集", formOmit="由资料绑定面板选择"),
        **{f"evidence_fact_{key}": doc("string", f"事实列：{key}", formOmit="由资料绑定面板选择")
           for key in ("period", "parent", "child", "kind", "ref", *FACT_FIELDS)},
        "evidence_model": doc("boolean", "生成单独的待核建议，不修改事实", formOmit="由资料绑定面板选择"),
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_query(self, definition, context):
        return None

    def normalize(self, definition, response, context):
        item = {**definition.params, "module": TYPE, "id": definition.id, "inputs": definition.inputs}
        cfg = binding(item, context.get("evidence_definitions") or {})
        snapshot = sources.snapshot_for(definition, context)
        if snapshot is None:
            return {"rows": [], "source_version": None, "status": "missing_source",
                    "note": "所选辅助资料未接入或此版本不可用，未把缺失记作零",
                    "rowset_coverage": {"rows": "unavailable"}}
        mode = item["evidence_mode"]
        try:
            rows = [dict(row, source_version=snapshot.version) for row in sources.window_rows(snapshot, context)]
        except sources.EvidenceUnavailable as exc:
            return {"rows": [], "source_version": snapshot.version, "status": "unavailable",
                    "note": str(exc), "rowset_coverage": {"rows": "unavailable"}}
        raw_facts = (context.get("metric_inputs") or {}).get("facts") or {}
        observed = cfg and _facts(cfg, raw_facts)
        fact_source = (context.get("evidence_definitions") or {}).get(definition.inputs.get("facts"))
        basis_source = [fact_source, raw_facts.get("version"), raw_facts.get("units")]
        units = {"people": "人"} if mode == "personnel" else {}
        coverage = {"rows": "complete"}
        if mode == "feedback":
            units = dict.fromkeys(("feedback_count", "receipts", "pending"), "条")
            coverage["receipt_rows"] = "complete" if snapshot.complete_receipts else "unknown"
        out = {}
        if mode == "feedback":
            groups = {}
            for row in rows:
                row["feedback_count"] = int(row["state"] != "无反馈")
                key = row["period"], row["region"]
                counts = groups.setdefault(key, {"period": key[0], "region": key[1], "feedback_count": 0,
                                                 "receipts": 0, "pending": 0, "source_version": snapshot.version})
                counts["feedback_count"] += row["feedback_count"]
                counts["receipts"] += 1
                counts["pending"] += int(row["state"] == "待回复")
            out["receipt_rows"] = list(groups.values())
        if mode in ("classification", "review"):
            facts, reality = observed or ({}, {})
            units.update(reality)
            keys = sources.spec(mode).keys
            model_inputs = []
            seen = set()
            for i, row in enumerate(rows):
                key = tuple(row[k] for k in keys)
                seen.add(key)
                data = facts.get(key)
                basis = digest([basis_source, key, data])[:16] if data is not None else None
                valid_review = mode == "review" and row.get("locked") is True and row.get("evidence_ref") == basis
                row.update({f"fact_{name}": (data or {}).get(name) for name in FACT_FIELDS})
                row["fact_basis"] = basis
                row["evidence_state"] = ("已核定" if valid_review else "已锁定内容待重新核对" if row.get("locked") is True
                                         else "有本期事实" if data is not None else "未观察到该键" if observed
                                         else "未接入事实" if not cfg else "事实不可确认")
                if mode == "review":
                    if data is not None and not row.get("locked") and any(v is not None for v in data.values()):
                        model_inputs.append((i, data))
                    row["model_state"] = "锁定人工说明，不生成" if row.get("locked") else "无可用建议"
            # Expose facts without corresponding manual notes as separate rows.
            for key, values in facts.items():
                if key in seen:
                    continue
                row = {**dict(zip(keys, key, strict=True)),
                       **{f"fact_{name}": values.get(name) for name in FACT_FIELDS},
                       "fact_basis": digest([basis_source, key, values])[:16], "source_version": snapshot.version,
                       "evidence_state": "未维护字典" if mode == "classification" else "未有人工作答"}
                if mode == "review":
                    if any(v is not None for v in values.values()):
                        model_inputs.append((len(rows), values))
                    row["model_state"] = "无可用建议"
                rows.append(row)
            if mode == "review":
                # These public nullable columns must exist even if models are
                # disabled, omit a row, or fail before producing any suggestion.
                for row in rows:
                    row.update(model_hypothesis=None, model_verify=None)
                if item.get("evidence_model") is True and not context.get("skip_llm"):
                    for index, (hypothesis, verify) in _advice(model_inputs).items():
                        rows[index].update(model_hypothesis=hypothesis, model_verify=verify, model_state="模型待核建议")
        note = f"{sources.spec(mode).title} v{snapshot.version} · 同方案、同账期；缺项不补零"
        if mode == "feedback" and not snapshot.complete_receipts:
            note += "；回执完整范围未确认，只作已收到资料查看"
        return {**out, "rows": rows, "source_version": snapshot.version, "status": "ok" if rows else "empty",
                "note": note, "units": units, "rowset_coverage": coverage}
