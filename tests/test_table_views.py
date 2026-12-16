import pytest

from terminator.render.table_views import grouped, period, present, targets


def test_filtered_group_keeps_original_scope():
    original = [
        dict(region="东", row_kind="detail", store="甲", amount=10),
        dict(region="东", row_kind="detail", store="小计", amount=20),
        dict(region="东", row_kind="subtotal", amount=30),
        dict(row_kind="total", amount=37),
    ]
    expected = [["东", "小计", "20"], ["东", "小计（全组）", "30"], ["全部", "总计（全量）", "37"]]
    assert grouped(original, original, {}, 1)[1] == expected
    assert grouped(original[1:2], original, dict(subtotal=False), 1)[1] == expected[::2]
    assert grouped([], original, {}, 1)[1] == []
    with pytest.raises(ValueError, match="重复总计"):
        grouped(original, original + original[-1:], {}, 1)


def test_period_pairs_survive_reordering_and_zero_base():
    row = dict(period="2026-01", value=25, coverage="未完结",
               prev_value=20, prev_delta=5, prev_pct=25, prev_state="可比",
               year_value=0, year_delta=25, year_pct=None, year_state="基期为零")
    labels, rows = period([row], dict(year_first=True, format="percent"))
    line = dict(zip(labels, rows[0], strict=True))
    assert line["本期值"] == "25%（未完结）"
    assert line["同比差值（百分点）"] == "+25"
    assert line["同比增幅"] == "—（基期为零）"
    assert line["环比差值（百分点）"] == "+5"
    assert line["环比增幅"] == "+25%"


def test_upper_target_and_missing_target():
    data = dict(direction="upper", totals={}, rows=[
        dict(actual=12, target=10, gap=2), dict(actual=12), dict(actual=12, target=0, gap=12),
    ])
    labels, rows = targets(data["rows"], data, dict(total=False))
    assert labels[5] == "待降低"
    assert rows[0][3:7] == ["+2", "不适用", "2", "未达"]
    assert rows[1][1:3] == ["12", "—"]
    assert rows[1][6] == "缺目标"
    assert rows[2][6] == "零目标·未达"
    assert present(data, {}, [], []) is None
