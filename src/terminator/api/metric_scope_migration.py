"""Plan explicit report-wide metric rebinding without inferring business semantics."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from math import isfinite
import re
from typing import Any, Literal

from terminator.analysis.metrics.result_contract import composition_coverage
from terminator.config.fact_references import EXPLICIT_FIELDS, FINDING_FIELDS, OVERVIEW_REF, PROSE_SLOTS, parts
from terminator.data.revisions import digest
from terminator.render.authored_claims import manual_claims

Path = tuple[str | int, ...]
PATH = re.compile(r"[A-Za-z][\w-]*(?:\[\])?(?:\.(?:[A-Za-z][\w-]*|[0-9]+))*", re.ASCII)
ID = re.compile(r"[A-Za-z_][\w-]{0,95}", re.ASCII)
_UNKNOWN = object()
_TABLE_TRANSFORM = frozenset({
    "table_view", "pivot_known_columns", "province_column", "business_sample_id", "business_ranking_id",
    "nested", "group_by", "compose", "ledger_route",
})


@dataclass(frozen=True)
class Edit:
    path: Path
    before: Any
    after: Any


@dataclass
class Use:
    id: str
    area: str
    label: str
    detail: str
    edits: list[Edit] = field(default_factory=list)
    metric_index: int | None = None
    section: Path | None = None
    comparable: bool = True

    def public(self, kept):
        return {
            "id": self.id, "area": self.area, "label": self.label, "detail": self.detail,
            "state": "comparison" if self.id in kept else ("ready" if self.edits else "manual"),
            "mayCompare": self.comparable,
        }


def definitions(cfg):
    return {item["id"]: item for item in (cfg.get("metrics") or {}).get("metrics", ())
            if isinstance(item, dict) and isinstance(item.get("id"), str)}


def mapping_pairs(mappings):
    out = {}
    for rule in mappings:
        old, new = rule.old, rule.new
        if old in out or not PATH.fullmatch(old) or not PATH.fullmatch(new):
            raise ValueError("同一旧字段只能映射一次，字段仅支持公开名称、路径及 行集[].列 形式")
        if any(path.split(".")[-1] in {"text", "prompt", "meaning", "reason"} for path in (old, new)):
            raise ValueError("模型正文、提示词和自由说明不是可自动迁移的统计字段")
        out[old] = new
    return out


def _independent(node, depth=0):
    """Separate YAML aliases so edits in two different slots never share a dict."""
    if depth > 80:
        raise ValueError("配置嵌套异常，请先检查循环引用")
    if isinstance(node, dict):
        return {key:_independent(value,depth+1) for key,value in node.items()}
    if isinstance(node, list):
        return [_independent(value,depth+1) for value in node]
    return deepcopy(node)


def _type(value):
    if type(value) is bool:
        return "布尔"
    if type(value) in (int, float) and (type(value) is int or isfinite(value)):
        return "数值"
    if isinstance(value, str):
        return "文本"
    return None


def observations(result):
    """Extract safe shapes and numeric scalar samples, never expose source row text."""
    fields: dict[str, dict] = {}
    blocked = result.get("status") in {"failed", "error", "missing_source", "incomplete"} or bool(result.get("_error"))

    def store(path, values, *, row=False, projection_denied=False):
        types = {_type(v) for v in values if v is not _UNKNOWN and v is not None}
        if len(types) != 1 or None in types or not PATH.fullmatch(path):
            return
        kind, = types
        value = values[0] if not row else None
        fields[path] = {"type": kind, "number": value if kind == "数值" else None}
        if projection_denied:
            # ScopeObservedField omits this server-only guard from the legacy UI response.
            fields[path]["projection_denied"] = True

    def scalars(node, prefix="", depth=0):
        if depth > 3 or not isinstance(node, dict):
            return
        restricted = {"id", "text", "prompt", "reason", "meaning", "duration_rules", "rowset_coverage"}
        for key, value in list(node.items())[:400]:
            if not isinstance(key, str) or key in restricted or key.startswith("_"):
                continue
            full = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                scalars(value, full, depth+1)
            elif isinstance(value, (list, tuple)) and depth == 0:
                sample = [row for row in value[:2000] if isinstance(row, dict)]
                if sample:
                    row_keys = sorted({k for row in sample[:100] for k in row if isinstance(k, str)
                                       and not k.startswith("_") and k not in restricted})
                    denied = composition_coverage(result, key) == "unavailable"
                    for col in row_keys[:120]:
                        store(f"{key}[].{col}", [row.get(col, _UNKNOWN) for row in sample],
                              row=True, projection_denied=denied)
            else:
                store(full, [value])

    if not blocked:
        scalars(result)
    if len(fields) > 700:
        fields = dict(sorted(fields.items())[:700])
    return fields


class Plan:
    def __init__(self, cfg, old, new, concept, old_basis, new_basis, mapping, samples):
        self.cfg, self.old, self.new, self.mapping, self.samples = cfg, old, new, mapping, samples
        self.concept, self.old_basis, self.new_basis = concept, old_basis, new_basis
        self.uses: list[Use] = []
        self.registered = (cfg.get("render") or {}).get("metric_scope_migrations") or {}
        if not isinstance(self.registered, dict):
            raise ValueError("现有口径登记不是对象，请检查原配置")
        self.current = self.registered.get(concept) or {}
        if not isinstance(self.current,dict):
            raise ValueError("当前口径登记无法读取，请先核对")
        if self.current and (self.current.get("old"), self.current.get("official")) != (old, new):
            raise ValueError("此口径名称已登记到另一组指标。请保留旧登记并使用不同口径名称")
        self.kept = set(self.current.get("comparisons") or ())
        self.collect()

    def add(self, path, area, label, detail, edits=(), *, metric_index=None, section=None, comparable=True):
        key = digest([self.old, list(path), area, label])[:24]
        self.uses.append(Use(key, area, label, detail, list(edits), metric_index, section, comparable))

    def lookup(self, old):
        if not (new := self.mapping.get(old)):
            raise ValueError(f"未确认字段映射：{old}")
        a, b = self.samples[0].get(old), self.samples[1].get(new)
        if not a or not b:
            raise ValueError(f"未从真实结果证实字段：{old} → {new}（空结果、未知或类型不稳定）")
        if a["type"] != b["type"]:
            raise ValueError(f"字段类型不同：{old}（{a['type']}）→ {new}（{b['type']}）")
        return new

    def text(self, node, path, area, label, pattern, *, implicit=False, section=None, free_review=False):
        if not isinstance(node, str) or not node.strip():
            return
        explicit_refs = self.old in {parts(m)[0] for m in pattern.finditer(node)}
        if not explicit_refs and not implicit:
            if free_review and manual_claims(node, pattern, scope="overview"):
                self.add(path, "人工待核", label, "手写数字、统计口径或解释未绑定；保留原文，不判断是否仍用旧口径", comparable=False)
            return
        unknown = False
        def rebind(match):
            nonlocal unknown
            mid, key, _ = parts(match)
            if mid != self.old and not (mid is None and implicit):
                return match[0]
            if key == "text":
                unknown = True
                return match[0]
            nkey = self.lookup(key)
            offset = 2 if match[0].startswith("{{") else 1
            stop = offset + (len(mid) + (2 if match[0][offset+len(mid):].startswith("::") else 1) if mid else 0) + len(key)
            return match[0][:offset] + f"{self.new}::{nkey}" + match[0][stop:]

        try:
            replaced = pattern.sub(rebind, node)
            if replaced != node:
                self.add(path, area, label, "替换已映射的结构化字段，原文字样、单位和格式保持",
                         (Edit(path, node, replaced),), section=section)
            elif implicit and not unknown:
                self.add(path, area, label, "旧默认指标无可确认字段，保留原设置")
        except ValueError as exc:
            self.add(path, area, label, str(exc))
        if unknown or (free_review and manual_claims(node, pattern, scope="overview")):
            self.add((*path, "free"), "人工待核", label, "模型解读或手写断言原样保留，需单独核对口径", comparable=False)

    def table(self, node, path, area, label, *, section=None, change_metric=True):
        try:
            if set(node) & _TABLE_TRANSFORM or node.get("ledger_append") or node.get("verify_with_ledger"):
                raise ValueError("组合、透视、带特殊绑定或正在独立回读配对的表，不逐端改绑")
            rows = node.get("rows")
            if not isinstance(rows, str) or not ID.fullmatch(rows):
                raise ValueError("缺少显式行集，不猜默认取数")
            keys = []
            if node.get("type") == "chart":
                for name in ("label", "value"):
                    if not isinstance(node.get(name), str):
                        raise ValueError("图表没有明确写出标签键和数值键")
                    keys.append(((*path,name), node[name]))
                if node.get("chart_options") or node.get("group") or node.get("chart_type", "bar") not in {"bar","barh","line","pie"}:
                    raise ValueError("存在图表专用配置，请在原位置核对")
            else:
                columns = node.get("columns")
                if not isinstance(columns,list) or not columns:
                    raise ValueError("没有显式列定义，不推断隐式列")
                keys.extend(((*path,"columns",i,"key"), column["key"]) for i,column in enumerate(columns)
                            if isinstance(column,dict) and isinstance(column.get("key"),str))
                if len(keys)!=len(columns):
                    raise ValueError("列定义包含不能静态确认的映射")
                for key in ("table_order", "row_filter"):
                    rule = node.get(key)
                    if isinstance(rule,dict) and isinstance(rule.get("key"),str):
                        keys.append(((*path,key,"key"), rule["key"]))
            changes, rowsets = [], set()
            for kpath, key in keys:
                target = self.lookup(f"{rows}[].{key}")
                new_rowset, sep, column = target.partition("[].")
                if not sep or not ID.fullmatch(new_rowset):
                    raise ValueError("列映射必须仍指向同一结果行集")
                rowsets.add(new_rowset)
                if key!=column:
                    changes.append(Edit(kpath,key,column))
            if len(rowsets)!=1:
                raise ValueError("一个表或图不能横跨多个行集")
            target, = rowsets
            if rows!=target:
                changes.append(Edit((*path,"rows"),rows,target))
            if change_metric:
                changes.append(Edit((*path,"metric"),self.old,self.new))
            return changes
        except (ValueError, TypeError) as exc:
            raise ValueError(str(exc)) from exc

    def collect(self):
        render = self.cfg.get("render") or {}
        temp = render.get("content_templates") or {}
        sections, overviews = temp.get("sections") or {}, temp.get("chapter_overviews") or {}
        root = ("render","content_templates")
        report = self.cfg["report"]
        for i, chapter in enumerate(report.get("chapters") or []):
            if not isinstance(chapter,dict):
                continue
            cid = chapter.get("id")
            ctitle = f"第 {i+1} 章 · {chapter.get('title') or cid}"
            self.text(overviews.get(cid),(*root,"chapter_overviews",cid),"章节概要",str(ctitle),OVERVIEW_REF,free_review=True)
            for j, sec in enumerate(chapter.get("sections") or []):
                if not isinstance(sec, dict):
                    continue
                sid, title = sec.get("id"), f"{ctitle} / 第 {j+1} 小节 · {sec.get('title') or sec.get('id')}"
                if sid not in sections:
                    if self.old in (sec.get("metrics") or ()):
                        self.add(("report","chapters",i,"sections",j,"metrics"),"小节专用渲染",title,"原小节按专用逻辑取数，请在原处核对")
                    continue
                self.blocks(sections[sid].get("blocks") or [], (*root,"sections",sid,"blocks"),
                            title,("report","chapters",i,"sections",j))
            summaries=(temp.get("chapter_summaries") or {}).get(cid) or ()
            for j, summary in enumerate(summaries):
                if isinstance(summary, dict) and summary.get("metric")==self.old:
                    self.add((*root,"chapter_summaries",cid,j),"章节模型摘要",str(ctitle),
                             "此位置直接绑定模型结果，请手工核查摘要字样和数据路径")
        for lid, ledger in (render.get("ledgers") or {}).items():
            if not isinstance(ledger,dict) or ledger.get("metric")!=self.old:
                continue
            path = ("render","ledgers",lid)
            label = "台账「"+str(lid)+"」"
            try:
                sheets = ledger.get("sheets") or []
                if not sheets:
                    raise ValueError("无可核对工作表")
                edits = [Edit((*path,"metric"),self.old,self.new)]
                for i,sheet in enumerate(sheets):
                    title = sheet.get("sheet_name") or sheet.get("title") or f"第 {i+1} 张"
                    try:
                        edits+=self.table(sheet,(*path,"sheets",i),"Excel 台账",str(title),change_metric=False)
                    except ValueError as exc:
                        raise ValueError(f"{title}：{exc}") from exc
                self.add(path,"Excel 台账",label,"一起改绑本台账的工作表："+ "、".join(
                    str(s.get("sheet_name") or s.get("title") or f"第 {i+1} 张") for i,s in enumerate(sheets)),edits)
            except (ValueError,AttributeError) as exc:
                self.add(path,"Excel 台账",label,str(exc))
        self.dependents()
        for part in ("report","narrative"):
            node=self.cfg.get(part) or {}
            if self.old in (node.get("metrics") or []):
                self.add((part,"metrics"),"报告或叙事的通用输入",part,"依赖位置没有明确数据路径，不改写")

    def blocks(self, blocks, prefix, title, section):
        for i, block in enumerate(blocks):
            if not isinstance(block,dict):
                continue
            path=(*prefix,i)
            typ=block.get("type","table")
            label=f"{title} / 第 {i+1} 块"+(f" · {block['title']}" if block.get("title") else "")
            if typ=="row":
                self.blocks(block.get("blocks") or [],(*path,"blocks"),label,section)
                continue
            if block.get("metric")==self.old and typ not in {"findings","text","template","scope"}:
                area = "图表" if typ=="chart" else ("章节路由台账" if block.get("ledger_only") else "正文表")
                try:
                    if typ not in {"table","chart"}:
                        raise ValueError("专用结构无法核实字段含义，请手工对照")
                    edits = self.table(block,path,area,label)
                    self.add(path,area,label,"逐列使用已确认的同一新行集；标题和输出去向不变",edits, section=section)
                except ValueError as exc:
                    self.add(path,area,label,str(exc))
            for slot in PROSE_SLOTS.get(typ,()):
                self.text(block.get(slot),(*path,slot),"正文引用",label,EXPLICIT_FIELDS,section=section,free_review=True)
            if typ in {"text","template","scope"} and block.get("metric")==self.old:
                self.add((*path,"metric"),"正文默认绑定",label,"默认取数可能用了非显式字段；使用已定位的显式引用，手工核对其余")
            if typ=="findings":
                for j, item in enumerate(block.get("items") or []):
                    if isinstance(item,dict):
                        self.text(item.get("text"),(*path,"items",j,"text"),"发现",f"{label} / 第 {j+1} 条",FINDING_FIELDS,
                                  implicit=item.get("metric",block.get("metric"))==self.old,section=section,free_review=True)

    def rebind_declared_projection(self, metric, path, metrics):
        from terminator.analysis.metrics.standalone.result_projection import check_binding, declared_projection
        from terminator.api.metric_edit import affected_ids, validate_metric_edit

        known = definitions(self.cfg)
        check_binding(metric, known)
        _, sources = declared_projection(metric)
        rows = metric["row_set"]
        mapped, new_sets = [], set()
        for column in metric["projection_columns"]:
            output = column["key"]
            old = f"{rows}[].{sources[output]}"
            new = self.lookup(old)
            if (self.samples[0][old].get("projection_denied") or self.samples[1][new].get("projection_denied")):
                raise ValueError("明示不可用或未授权的行集不能切换为投影上游")
            row_set, sep, key = new.partition("[].")
            if not sep or not ID.fullmatch(row_set) or not ID.fullmatch(key):
                raise ValueError("声明多列仅支持把实际观察到的列映射到同一新公开行集")
            new_sets.add(row_set)
            mapped.append({k: v for k, v in column.items() if k != "source_key"})
            if key != output:
                mapped[-1]["source_key"] = key
        if len(new_sets) != 1:
            raise ValueError("声明多列仅支持把实际观察到的列映射到同一新公开行集")
        new_set, = new_sets
        revised = {**metric, "inputs": {"source": self.new}, "row_set": new_set, "projection_columns": mapped}
        validate_metric_edit(metrics, revised)
        downstream = sorted(affected_ids(known, metric["id"]) - {metric["id"]})
        labels = [str(known[mid].get("title") or mid) for mid in downstream[:12]]
        detail = "已核对全部粒度和列契约；下游继续使用原输出字段与指标身份"
        if labels:
            detail += f"；受影响下游 {len(downstream)} 个：" + "、".join(labels)
            if len(downstream) > len(labels):
                detail += "等"
        return [Edit((*path,"row_set"),rows,new_set),
                Edit((*path,"projection_columns"),metric["projection_columns"],mapped),
                Edit((*path,"inputs","source"),self.old,self.new)], detail

    def dependents(self):
        metrics=(self.cfg.get("metrics") or {}).get("metrics") or []
        for i, metric in enumerate(metrics):
            if not isinstance(metric,dict) or not isinstance(metric.get("inputs"),dict):
                continue
            aliases=[name for name,target in metric["inputs"].items() if target==self.old]
            if not aliases:
                continue
            path=("metrics","metrics",i)
            label=str(metric.get("title") or metric.get("id"))
            area="模型摘要上游" if metric.get("module")=="chapter_summary" else "派生指标上游"
            changes=[]
            detail="已核对明确取数字段和上游，本指标身份不变"
            try:
                if metric["module"]=="chapter_summary":
                    if definitions(self.cfg).get(self.new,{}).get("module")=="aggregate":
                        raise ValueError("章节摘要不能直接引用通用聚合，请先选摘要可读取的正式结果")
                    pick=metric.get("pick")
                    for name in aliases:
                        paths=pick.get(name) if isinstance(pick,dict) else None
                        if not isinstance(paths,list) or not paths:
                            raise ValueError(f"别名 {name} 未限定取数字段，不推断提示词依赖")
                        mapped=[self.lookup(p) for p in paths]
                        if any("[]" in x for x in mapped):
                            raise ValueError("模型上游必须仍为明确标量")
                        # When a prompt explicitly names an old path, verify it manually rather than changing prose.
                        if any(a!=b and a in str(metric.get("prompt","")) for a,b in zip(paths,mapped)):
                            raise ValueError("提示词仍提到旧路径，先人工改写后再换上游")
                        changes.extend((Edit((*path,"inputs",name),self.old,self.new),
                                        Edit((*path,"pick",name),paths,mapped)))
                elif metric["module"]=="result_projection" and aliases==["source"] and "projection_columns" in metric:
                    changes, detail = self.rebind_declared_projection(metric, path, metrics)
                elif metric["module"]=="result_projection" and aliases==["source"]:
                    rows, key, value=(metric.get(k) for k in ("row_set","key_column","value_column"))
                    kset, a, kname=self.lookup(f"{rows}[].{key}").partition("[].")
                    vset, b, vname=self.lookup(f"{rows}[].{value}").partition("[].")
                    if not a or not b or kset!=vset:
                        raise ValueError("治理投影的标签和数值不在同一新行集")
                    changes.extend(Edit((*path,k),metric[k],target) for k,target in (
                        ("row_set",kset),("key_column",kname),("value_column",vname)))
                    changes.append(Edit((*path,"inputs","source"),self.old,self.new))
                else:
                    raise ValueError("下游依赖的公式或业务语义不能仅凭相同字段类型判断")
                self.add(path,area,label,detail,changes,metric_index=i)
            except (ValueError,KeyError) as exc:
                self.add(path,area,label,str(exc))
            if metric.get("module")=="chapter_summary":
                self.add((*path,"prompt"),"人工待核",label,"模型解读及提示词原样保留；需复核结论是否与正式口径一致",comparable=False)

    def apply(self, chosen, comparisons):
        indexed={item.id:item for item in self.uses}
        if set(chosen)&set(comparisons) or any(ref not in indexed for ref in (*chosen,*comparisons)):
            raise ValueError("请选择当前预览中的不同用途，不能同时替换和保留")
        if any(not indexed[ref].edits for ref in chosen) or any(not indexed[ref].comparable for ref in comparisons):
            raise ValueError("此位置不能自动替换或登记为旧口径")
        draft=_independent(self.cfg)
        touched={"render"}
        changed_metrics=set()
        dependency_sections=set()
        for ref in chosen:
            item=indexed[ref]
            for edit in item.edits:
                parent=draft
                for key in edit.path[:-1]:
                    parent=parent[key]
                last=edit.path[-1]
                if parent[last]!=edit.before:
                    raise ValueError("同一位置绑定发生变化，请刷新后重新预览")
                parent[last]=deepcopy(edit.after)
                touched.add(edit.path[0])
            if item.section:
                dependency_sections.add(item.section)
            if item.metric_index is not None:
                changed_metrics.add(item.metric_index)
        for path in dependency_sections:
            section=draft
            for key in path:
                section=section[key]
            if self.new not in section.get("metrics",[]):
                section["metrics"]=[*section.get("metrics",[]),self.new]
                touched.add("report")
        from terminator.api.metric_edit import validate_metric_edit
        for i in sorted(changed_metrics):
            metrics=draft["metrics"]["metrics"]
            validate_metric_edit(metrics, metrics[i])
        from terminator.render.cross_ledger_route import validate_cross_ledger_layout
        validate_cross_ledger_layout(draft["report"], draft.get("render") or {})
        kept=(self.kept & indexed.keys()) - set(chosen) | set(comparisons)
        draft.setdefault("render",{}).setdefault("metric_scope_migrations",{})[self.concept]={
            "old":self.old,"official":self.new,"old_basis":self.old_basis,"official_basis":self.new_basis,
            "comparisons":sorted(kept),"fields":dict(self.mapping),
        }
        return {key:draft[key] for key in touched}
