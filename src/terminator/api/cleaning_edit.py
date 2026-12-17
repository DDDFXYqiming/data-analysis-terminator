"""Guard updates to the existing source-cleaning metric and its output contract."""
from __future__ import annotations

import json

from terminator.analysis.metrics.result_contract import validate_links
from terminator.analysis.metrics.standalone.source_cleaning import configuration

def prepare_cleaning_change(previous, metrics, render, definition, expected):
    configuration(definition)
    if expected is None:
        return
    try:
        expected_value=json.loads(expected)
    except (json.JSONDecodeError,RecursionError) as exc:
        raise ValueError("规则原状态不可读取，请刷新编辑器") from exc
    if previous is None or previous.get("module")!="source_cleaning" or expected_value!=previous:
        raise ValueError("清洗规则已变化，请重新加载再编辑")
    old=previous.get("clean_column")
    removes=previous.get("clean_active",True) and (
        not definition.get("clean_active",True) or definition["clean_column"]!=old
    )
    if not removes:
        return
    by_id={m["id"]:m for m in metrics}
    mid=previous["id"]
    by_id[mid]=definition
    affected=[m for m in metrics if mid in (m.get("inputs") or {}).values()]
    try:
        validate_links(affected,by_id)
    except ValueError as exc:
        raise ValueError(f"不能移除或改名清洗列「{old}」：有下游指标引用。{exc}") from exc

    def scans(node, use=False):
        if isinstance(node,list):
            return any(scans(child,use) for child in node)
        if not isinstance(node,dict):
            return use and isinstance(node,str) and (node==old or node.endswith("."+old))
        hint=node.get("metric")
        use=(hint==mid) if isinstance(hint,str) and hint else use
        return any(scans(child,use) for k,child in node.items() if k not in {"metric","text","hint","caption"})
    if scans(render):
        raise ValueError(f"不能移除或改名清洗列「{old}」：报告块或台账已明确引用，请先调整其字段映射")
