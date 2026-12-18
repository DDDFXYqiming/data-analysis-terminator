from terminator.analysis.metrics.standalone.subcategory_regions import Module, scope_proof
from terminator.config.schema import MetricDefinition


def test_subcategory_regions_can_group_by_parent_and_child_without_changing_scope():
    definition = MetricDefinition(id="m", module="subcategory_regions",
                                  params=dict(field="topic", parent_field="category", province_field="location",
                                              top_n=5, province_size=3, size=50))
    context = {"query": {"term": {"month": "2026-10"}}}
    module = Module()
    query = module.build_query(definition, context)
    assert query["query"] == context["query"]
    agg = query["aggs"]["m"]
    assert agg["multi_terms"] == {"terms": [{"field": "category"}, {"field": "topic"}], "size": 50}
    assert agg["aggs"]["by_province"]["terms"] == {"field": "location", "size": 5}
    def bucket(parent, n, provinces):
        return {"key": [parent, "共同"], "doc_count": n,
                "by_province": {"buckets": [{"key": p, "doc_count": c} for p, c in provinces]}}
    result = module.normalize(definition, {"aggregations": {"m": {"buckets": [
        bucket("甲", 6, [("鄂", 3), ("赣", 2)]), bucket("乙", 4, [("皖", 4)]), bucket("丙", 2, []),
    ]}}}, context)
    assert result["total"] == 12
    assert [(r["level1"],r["level2"],r["count"],r["top_provinces"]) for r in result["rows"]] == [
        ("甲", "共同", 6, "鄂、赣"), ("乙", "共同", 4, "皖"), ("丙", "共同", 2, ""),
    ]


def test_left_join_uses_composite_key_and_never_emits_results_from_other_scope():
    from terminator.render.table_provinces import COLUMN, append_column, with_lookup

    module = Module()
    definition = MetricDefinition(id="p", module=module.module,
                                  params=dict(field="topic", parent_field="category"))
    march = {"query": {"term": {"month": "202603"}}}
    april = {"query": {"term": {"month": "202604"}}}
    current = scope_proof(definition, module.build_query(definition, march), march, "mock")
    later = scope_proof(definition, module.build_query(definition, april), april, "mock")
    config = dict(province_column={"metric":"p", "parent":"parent", "child":"child", "top":5})
    rows = [dict(parent="甲",child="同",count=8),dict(parent="乙",child="同",count=4),
            dict(parent="甲",child="无区域",count=1)]
    source = {"rows": [dict(level1="甲",level2="同",count=8,by_province=[{"province": p} for p in "赣湘贵皖粤"]),
                       dict(level1="乙",level2="同",count=4,by_province=[{"province":"川"}])],
              "_province_scope": current, "_province_capacity": 5}
    def values(source):
        data = with_lookup({"_province_scope":current}, config, source)
        columns, enriched = append_column([], rows, config, data)
        assert columns == [{"key":COLUMN,"label":"主要省份"}]
        assert [r["count"] for r in enriched] == [8,4,1]
        assert all(COLUMN not in r for r in rows)
        return [r[COLUMN] for r in enriched]
    assert values(source) == ["赣、湘、贵、皖、粤","川","—"]
    assert values(dict(source,_province_capacity=3)) == ["来源上限不足"] * 3
    assert values(dict(source,_province_scope=later)) == ["范围或分组不一致"] * 3
