from __future__ import annotations

from typing import Any

#: 一列的匹配状态。
MATCH_EXACT = "exact"  # 源表头就是目标字段名
MATCH_ALIAS = "alias"  # 通过档案配的别名对上
MATCH_NORMALIZED = "normalized"  # 去空白/下划线/大小写之后同名
MATCH_MANUAL = "manual"  # 用户手动指定的
MATCH_UNMATCHED = "unmatched"  # 没对上，需要人指
MATCH_AMBIGUOUS = "ambiguous"  # 有多个候选，需要人选
MATCH_IGNORED = "ignored"  # 用户明确忽略这一列


def normalize(name: str) -> str:
    """把表头规范化到可比较的形状。

    空格、下划线、连字符**都当同一个分隔符**，连同它们一起去掉，再转小写。
    这样 `Loan Date` / `loan_date` / `loan-date` / `loanDate` 都归到
    `loandate`。

    只做**无损**变换：不做词干、不做同义词、不做翻译。`借阅日期` 永远
    不会变成 `loan_date` —— 那是猜，猜错的代价比让用户点一下高得多。
    """
    text = str(name or "")
    for ch in (" ", "\t", "\u3000", "_", "-", "－", "—"):
        text = text.replace(ch, "")
    return text.casefold()


def guess_type(values: list[str]) -> str:
    """从样例值推断这一列像什么类型。

    返回 `datetime` / `number` / `text` / `empty` / `mixed`。

    **只用于显示，不参与匹配。** 它帮用户判断「这一列该指给哪个字段」，
    但**不会**因此把列自动对到某个字段上 —— 猜错了没人看得出来。
    """
    seen = [v.strip() for v in values if v and v.strip()]
    if not seen:
        return "empty"

    import re

    date_like = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2})?)?$")
    number_like = re.compile(r"^-?\d+(\.\d+)?$")

    dates = sum(1 for v in seen if date_like.match(v))
    numbers = sum(1 for v in seen if number_like.match(v))

    if dates == len(seen):
        return "datetime"
    if numbers == len(seen):
        return "number"
    if dates or numbers:
        return "mixed"
    return "text"


def _field_list(data: dict[str, Any]) -> list[str]:
    """档案里定义了哪些字段。以 `field_types` 为准。

    不以 `required_fields` 为准 —— 那个只说明「导入时必须有」，不是全集
    （`mock_library` 就是 6 个类型、4 个必填）。
    """
    return [str(k) for k in (data.get("field_types") or {})]


def alias_map(data: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for source, target in (data.get("field_aliases") or {}).items():
        if not source or not target:
            continue
        out.setdefault(str(source), []).append(str(target))
    return out


def suggest(
    headers: list[str],
    data: dict[str, Any],
    sample_rows: list[list[str]] | None = None,
) -> dict[str, Any]:
    """给出一份表头到字段的映射建议。

    返回：

        {
          "rows": [ {source, target, status, sampleType, required, candidates} ],
          "missingRequired": [...],   # 必填字段没有任何列对上
          "unusedFields": [...],      # 字段定义里有、但文件里没对应列（非必填）
          "extraColumns": [...],      # 文件里有、没有字段认领
          "ok": bool,                 # 必填都齐了就是 true
        }

    每条都带 `status`，前端按它决定画什么（已匹配 / 待确认 / 待指定）。
    """
    fields = _field_list(data)
    required = {str(x) for x in (data.get("required_fields") or [])}
    aliases = alias_map(data)
    labels = {
        field: f"{source}（{field}）"
        for source, targets in aliases.items()
        for field in targets
        if field in fields and source != field
    }
    normalized_fields = {normalize(f): f for f in fields}
    normalized_aliases: dict[str, list[str]] = {}
    for alias, targets in aliases.items():
        normalized_aliases.setdefault(normalize(alias), []).extend(targets)

    rows: list[dict[str, Any]] = []
    claimed: dict[str, list[str]] = {}  # 目标字段 -> [源表头]

    for source in headers:
        text = str(source)
        candidates: list[str] = []
        status = MATCH_UNMATCHED

        # 1. 精确同名
        if text in fields:
            candidates = [text]
            status = MATCH_EXACT
        # 2. 显式别名
        elif text in aliases:
            candidates = list(dict.fromkeys(aliases[text]))
            status = MATCH_ALIAS if len(candidates) == 1 else MATCH_AMBIGUOUS
        # 3. 规范化后同名（先比字段名，再比别名）
        else:
            norm = normalize(text)
            if norm in normalized_fields:
                candidates = [normalized_fields[norm]]
                status = MATCH_NORMALIZED
            elif norm in normalized_aliases:
                candidates = list(dict.fromkeys(normalized_aliases[norm]))
                status = MATCH_ALIAS if len(candidates) == 1 else MATCH_AMBIGUOUS

        target = candidates[0] if (status not in (MATCH_UNMATCHED, MATCH_AMBIGUOUS) and candidates) else ""
        if target:
            claimed.setdefault(target, []).append(text)

        column_index = len(rows)
        samples = [r[column_index] for r in (sample_rows or []) if column_index < len(r)]
        samples = [str(v) for v in samples if str(v).strip()][:3]

        rows.append(
            {
                "source": text,
                "target": target,
                "status": status,
                "candidates": candidates,
                "required": bool(target and target in required),
                "samples": samples,
                # 只是提示，不参与匹配 —— 别让这个字段影响 target。
                "sampleType": guess_type(samples),
            }
        )

    # 一个目标字段被两个源列认领 —— 文件里有重复列，必须问人。
    for target, sources in claimed.items():
        if len(sources) > 1:
            for row in rows:
                if row["source"] in sources and row["target"] == target:
                    row["status"] = MATCH_AMBIGUOUS
                    row["candidates"] = [target]

    matched_targets = {row["target"] for row in rows if row["target"] and row["status"] != MATCH_AMBIGUOUS}
    missing_required = sorted(required - matched_targets)
    unused = sorted(set(fields) - matched_targets)
    extra = [row["source"] for row in rows if not row["target"]]

    return {
        "rows": rows,
        "missingRequired": missing_required,
        "unusedFields": unused,
        "extraColumns": extra,
        "ok": not missing_required,
        "fields": fields,
        "fieldLabels": labels,
        "required": sorted(required),
    }


def apply(resolution: dict[str, str], headers: list[str], data: dict[str, Any]) -> dict[str, Any]:
    base = dict(data.get("field_aliases") or {})
    fields = set(_field_list(data))
    ignored: list[str] = []

    for source, target in resolution.items():
        if not str(source).strip():
            continue
        wanted = str(target or "").strip()
        if not wanted:
            # 用户说这一列不要。**记下来，不静默丢** —— 调用方要能区分
            # 「用户明确忽略」和「没人管这一列」，前者可以放心导，后者可能
            # 意味着界面上漏了一行。
            ignored.append(str(source))
            # 这一列不参与本次导入：临时别名表里也不该留着它，否则
            # `load_excel_files` 还是会把这一列读进来。
            base.pop(str(source), None)
            continue
        if wanted not in fields:
            raise ValueError(f"「{source}」映射到了不存在的字段「{wanted}」")
        base[str(source)] = wanted

    # 同一列被指给两个字段时，后一个会覆盖前一个 —— Python dict 就是这样。
    # 但「两个不同的源列指向同一个字段」是内容冲突，这里不静默接受。
    seen: dict[str, str] = {}
    for source, target in base.items():
        if source not in {str(h) for h in headers}:
            continue
        if target in seen:
            raise ValueError(f"两个源列都指向「{target}」：{seen[target]} / {source}")
        seen[target] = source

    return {"field_aliases": base, "ignored": ignored}
