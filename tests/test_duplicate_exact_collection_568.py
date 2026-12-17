from terminator.analysis.metrics.standalone.duplicate_groups import Module
from terminator.config.schema import MetricDefinition


def _hit(text, *, day, record, region, grid="北组", theme="主题", obj="对象"):
    return {"_source": {"content": text, "entity_id": grid, "topic": theme, "object": obj,
                        "region": region, "record_id": record, "created_at": day}}


def test_exact_scan_promotes_first_evidence_once_across_pages_then_counts_in_place():
    definition = MetricDefinition(id="exact", module="duplicate_groups")
    pages = [
        [_hit("虚构 重复工单", day="2026-06-01T10:00", record="一", region="甲", theme="首次"),
         _hit("只是单条", day="2026-06-02", record="单", region="甲"),
         _hit("虚构重复工单", day="2026-06-02", record="异", region="乙", grid="南组")],
        [_hit("虚构重复工单", day="2026-06-03", record="二", region="乙", theme="二次", obj="二次对象"),
         _hit("****", day="2026-06-01", record="掩一", region="甲")],
        [_hit("虚构\t重复工单", day="2026-06-04", record="二", region="甲", theme="三次"),
         _hit("****", day="2026-06-04", record="掩二", region="甲"),
         _hit("虚构重复工单", day="2026-06-02", record="三", region="乙", grid="南组")],
    ]
    context = {"data_profile": {"labels": {"duplicate_judgements": {
        "same_day": "同日", "cross_day": "跨%d日",
    }}}}
    module = Module()
    result = module.normalize_pages(definition, iter(pages), context)
    assert result == module.normalize(definition, {"hits": {"hits": sum(pages, [])}}, context)
    rows = [r for r in result["rows"] if r["type_id"] == "exact"]
    assert result["sample_size"] == 8
    assert result["group_count"] == 2 and result["exact_reducible"] == 3
    assert [(r["grid"], r["count"], r["order_count"], r["provinces"], r["judgement"],
             r["theme"], r["business_object"], r["sample"]) for r in rows] == [
        ("北组", 3, 2, "乙、甲", "跨3日", "二次", "二次对象", "虚构重复工单"),
        ("南组", 2, 2, "乙", "同日", "主题", "对象", "虚构重复工单"),
    ]


def test_equal_count_exact_groups_preserve_stable_promotion_order():
    definition = MetricDefinition(id="exact", module="duplicate_groups")
    names = ["只存在一次", "组一编号", "组二编号", "组二编号", "组一编号"]
    hits = [_hit(s, day="2026-06-01", record=str(i), region="甲", theme="") for i, s in enumerate(names)]
    rows = Module().normalize_pages(definition, [hits[:3], hits[3:]], {})["rows"]
    assert [r["sample"] for r in rows] == ["组二编号", "组一编号"]
