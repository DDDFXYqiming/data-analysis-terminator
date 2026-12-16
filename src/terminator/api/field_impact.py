from __future__ import annotations

from typing import Any

#: `data` 里属于「字段定义本身」的键 —— 扫引用时要跳过，否则每个字段都自己引用自己。
DEFINITION_KEYS = (
    "field_types",
    "field_roles",
    "required_fields",
    "field_aliases",
    "field_formats",
    "field_keys",
    "field_samples",
    "field_defaults",
    "no_empty_fields",
)

SCAN_PARTS = ("data", "metrics", "render", "report", "narrative")


def _walk(
    node: Any,
    path: str,
    names: set[str],
    out: list[dict[str, str]],
    skip_keys: tuple[str, ...] = (),
    depth: int = 0,
) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if depth == 0 and key in skip_keys:
                continue
            child = f"{path}.{key}" if path else str(key)
            if isinstance(value, str):
                if value in names:
                    out.append({"path": child, "field": value})
            elif isinstance(value, list):
                # 字符串列表（`metrics: ["a", "b"]`、`columns: [...]` 里的 key）也要看，
                # 否则「章节里挂了哪些指标」这类引用会整片漏掉。
                _walk(value, child, names, out, depth=depth + 1)
            elif isinstance(value, dict):
                _walk(value, child, names, out, depth=depth + 1)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            child = f"{path}[{index}]"
            if isinstance(item, str):
                if item in names:
                    out.append({"path": child, "field": item})
            else:
                _walk(item, child, names, out, depth=depth + 1)


def field_references(cfg: dict[str, Any], names: list[str] | None = None) -> list[dict[str, str]]:
    """列出这份方案里所有引用字段的位置。

    返回按 part 分组前的扁平列表：`[{path, field}, ...]`，path 形如
    `metrics.metrics[3].sub_agg.field`。顺序按遍历顺序，稳定可复现。
    """
    if names is None:
        names = list((cfg.get("data") or {}).get("field_types") or {})
    targets = {n for n in names if isinstance(n, str) and n.strip()}
    if not targets:
        return []

    out: list[dict[str, str]] = []
    for part in SCAN_PARTS:
        body = cfg.get(part)
        if body:
            skip = DEFINITION_KEYS if part == "data" else ()
            _walk(body, part, targets, out, skip_keys=skip)
    return out


def _part_of(path: str) -> str:
    return path.split(".", 1)[0].split("[", 1)[0]


def _owner_label(path: str) -> str:
    """把引用路径翻成一句人话，说明「谁在用这个字段」。

    为什么值得做：`metrics.metrics[3].sub_agg.field` 对用户是噪音。他要知道的是
    「第 4 个指标用它做子分组」。指标有 `id` 就用 id —— 那是他在界面上看到的名字。
    """
    if path.startswith("metrics.metrics["):
        return "指标"
    if path.startswith("report."):
        return "报告章节"
    if path.startswith("render."):
        return "渲染配置"
    if path.startswith("narrative."):
        return "叙述"
    return _part_of(path)


def describe_impact(
    cfg: dict[str, Any], field: str, change: str = "delete", new_type: str | None = None
) -> dict[str, Any]:
    """分析「删掉 / 改名 / 改类型」会对哪些地方产生影响。

    `change` 取 `delete` / `rename` / `retype`。**不做任何写入** —— 这个函数的
    唯一职责是让用户在动手前看到代价；改不改由调用方决定。
    """
    refs = [r for r in field_references(cfg) if r["field"] == field]
    types = (cfg.get("data") or {}).get("field_types") or {}
    current_type = str(types.get(field) or "")

    blockers: list[str] = []
    if change == "delete" and refs:
        blockers.append(f"还有 {len(refs)} 处在引用这个字段，删掉会让它们取数失效")
    if change == "rename" and refs:
        blockers.append(f"改名要同步 {len(refs)} 处引用，否则它们还指向旧名")
    if change == "retype" and current_type and new_type and new_type != current_type:
        # 只有「改成不兼容的类型」才值得拦。文本→文本（string→keyword）不算。
        groups = {
            "text": {"string", "keyword", "text"},
            "number": {"number", "integer"},
            "date": {"date", "datetime"},
            "bool": {"boolean"},
        }
        old_group = next((g for g, s in groups.items() if current_type in s), current_type)
        new_group = next((g for g, s in groups.items() if new_type in s), new_type)
        if old_group != new_group and refs:
            blockers.append(
                f"类型从 {current_type} 改成 {new_type} 会改变 {len(refs)} 处引用的取数语义"
            )

    by_owner: dict[str, list[str]] = {}
    for ref in refs:
        by_owner.setdefault(_owner_label(ref["path"]), []).append(ref["path"])

    return {
        "field": field,
        "change": change,
        "currentType": current_type,
        "references": refs,
        "count": len(refs),
        "byOwner": [{"owner": k, "paths": v, "count": len(v)} for k, v in by_owner.items()],
        "blockers": blockers,
    }


def delete_blockers(cfg: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    """批量分析：删掉这批字段前，各自有多少引用。

    给「在数据结构页删掉一行」用。返回每个字段的计数与总引用数，
    前端据此决定拦不拦、说什么。
    """
    result = {}
    total = 0
    for name in fields:
        impact = describe_impact(cfg, name, change="delete")
        result[name] = impact["count"]
        total += impact["count"]
    return {"blocked": total > 0, "total": total, "byField": result}


def rename_references(cfg: dict[str, Any], renames: dict[str, str]) -> tuple[list[str], int]:
    if not renames:
        return [], 0

    changed_parts: set[str] = set()
    count = 0

    def walk(node: Any, part: str, top: bool = False) -> None:
        nonlocal count
        if isinstance(node, dict):
            for key, value in list(node.items()):
                if top and key in DEFINITION_KEYS:
                    continue
                if isinstance(value, str) and value in renames:
                    node[key] = renames[value]
                    changed_parts.add(part)
                    count += 1
                elif isinstance(value, list):
                    for i, item in enumerate(value):
                        if isinstance(item, str) and item in renames:
                            value[i] = renames[item]
                            changed_parts.add(part)
                            count += 1
                        else:
                            walk(item, part)
                elif isinstance(value, dict):
                    walk(value, part)
        elif isinstance(node, list):
            for i, item in enumerate(node):
                if isinstance(item, str) and item in renames:
                    node[i] = renames[item]
                    changed_parts.add(part)
                    count += 1
                else:
                    walk(item, part)

    for part in SCAN_PARTS:
        body = cfg.get(part)
        if body:
            walk(body, part, top=True)
    return sorted(changed_parts), count
