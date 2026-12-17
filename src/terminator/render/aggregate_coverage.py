from terminator.render.share_charts import label_text


def aggregate_coverage(data):
    group=data.get("groupCoverage")
    values=data.get("fullMeasureTotals")
    if not isinstance(group,dict) or not isinstance(values,dict):
        return ""
    all_groups,listed=group.get("all"),group.get("listed")
    if type(all_groups) is not int or type(listed) is not int:
        return ""
    labels=data.get("labels") or {}
    units=data.get("units") or {}
    out=[]
    for k,v in values.items():
        value="无有效值" if v is None else str(v)
        if type(v) is float and v.is_integer():
            value=str(int(v))
        out.append(f"{label_text(labels.get(k) or k)} {value}{label_text(units.get(k) or '') if v is not None else ''}")
    return (f"完整分组 {all_groups} · 指标返回 {listed} 组"
            + ("（仅限制展示，非来源截断）" if listed<all_groups else "")
            + " · 空维度保留为独立分组"
            + (" · 全量可加度量："+"、".join(out) if out else ""))
