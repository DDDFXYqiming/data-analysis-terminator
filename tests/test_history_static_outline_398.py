from terminator.api.report_reading import HandoffRequest, profile_plan, static_heading_markers


FIELDS = {"order": "订单号", "status": "取消状态", "complaint": "投诉标记", "cancelled": "取消", "flagged": "是"}


def block(i, text, level=0, kind="正文", image=""):
    return {"position": f"正文 · 对象 {i}", "kind": kind, "text": text, "original": text,
            "rows": [], "image": image, "level": level, "note": ""}


def plan(blocks, confirmed):
    req = HandoffRequest(title="历史静态层级", revision=1, month="2026-06",
                         date_field="订单日期", keep_static=True)
    return profile_plan(req, FIELDS, blocks, confirmed, "example", source_month="2026-05")


def body(result, key):
    return "\n".join(b["text"] for b in result["sections"][key]["blocks"])


def test_handoff_uses_actual_chapters_and_sections_with_marked_deeper_titles_and_figure_captions():
    source = [
        block(1, "不在标题里的引言"),
        block(2, "门店总览", 1),
        block(3, "网点分析", 2),
        block(4, "历史小结", 3),
        block(5, "临港走势", kind="图题"),
        block(6, "原文插图", kind="图片", image="data:image/jpeg;base64,fixture"),
        block(7, "核对结论", 2),
        block(8, "结论还原"),
        block(9, "后续事项", 1),
    ]
    result = plan(source, reversed(range(len(source))))
    live, intro, stores, later = result["chapters"]
    assert [item["number"] for item in result["chapters"]] == [1, 2, 3, 4]
    assert live["id"] == "current"
    assert intro["title"] == "历史静态参考"
    assert "引言" in body(result, "source_intro")
    assert stores["title"] == "历史静态参考｜门店总览"
    assert static_heading_markers(result["chapters"]) == {stores["id"]: [], later["id"]: []}
    assert [s["title"] for s in stores["sections"]] == ["网点分析", "核对结论"]
    marked = body(result, stores["sections"][0]["id"])
    assert "原 3 级标题：** 历史小结" in marked
    assert "历史图题：** 临港走势" in marked
    assert "原图留在历史核对草稿" in marked and "base64" not in marked
    assert "历史静态资料 · 2026-05 · 正文 · 对象 5（不是本期结果）" in marked
    assert "结论还原" in body(result, stores["sections"][1]["id"])
    assert later["title"] == "历史静态参考｜后续事项"
    assert "没有已确认的正文" in body(result, later["sections"][0]["id"])


def test_unconfirmed_headings_split_sections_and_do_not_leak_or_reassign_their_body():
    source = [
        block(1, "可见章", 2),
        block(2, "可见节", 3),
        block(3, "略去原第二节标题", 3),
        block(4, "只确认了该段"),
        block(5, "略去原第二章标题", 2),
        block(6, "只确认了新章的该段"),
        block(7, "跨级标题不提升", 4),
    ]
    result = plan(source, [0, 1, 3, 5, 6])
    first, fallback = result["chapters"][1:]
    assert first["title"] == "历史静态参考｜可见章"
    main, later = first["sections"]
    assert main["title"] == "可见节"
    assert "只确认了该段" not in body(result, main["id"])
    assert "只确认了该段" in body(result, later["id"])
    assert fallback["title"] == "历史静态参考"
    text = body(result, fallback["sections"][0]["id"])
    assert "只确认了新章的该段" in text and "原 4 级标题：** 跨级标题不提升" in text
    assert "略去原" not in str(result)
