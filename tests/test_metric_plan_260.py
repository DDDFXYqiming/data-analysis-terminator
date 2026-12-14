from __future__ import annotations

from terminator.api.metric_plan import validate_metric_plan


def kinds(result):
    return [f["kind"] for f in result["findings"]]


def test_valid_plan_passes():
    result = validate_metric_plan([{"id": "total", "module": "count_total"}])
    assert result["ok"] is True
    assert result["findings"] == []
    assert result["order"] == ["total"]


def test_unknown_module_is_named():
    result = validate_metric_plan([{"id": "x", "module": "no_such_module_xyz"}])
    assert result["ok"] is False
    assert kinds(result) == ["unknown_module"]
    assert result["findings"][0]["metric"] == "x"
    assert result["findings"][0]["where"] == "module"


def test_undeclared_param_is_reported():
    """参数名不在 PARAM_KEYS 里会被静默忽略 —— 必须报出来。"""
    result = validate_metric_plan([{"id": "t", "module": "count_total", "bogus_param": 1}])
    assert kinds(result) == ["undeclared_param"]
    assert result["findings"][0]["where"] == "bogus_param"


def test_duplicate_id():
    result = validate_metric_plan([
        {"id": "a", "module": "count_total"},
        {"id": "a", "module": "count_total"},
    ])
    assert "duplicate_id" in kinds(result)
    assert result["metric_count"] == 1


def test_missing_input_target():
    result = validate_metric_plan([
        {"id": "x", "module": "count_total", "inputs": {"facts": "nope"}},
    ])
    assert kinds(result) == ["missing_input"]
    assert result["findings"][0]["where"] == "inputs.facts"
    assert "nope" in result["findings"][0]["hint"]


def test_cycle_reported_once_with_full_path():
    """同一个环从每个点各找一次，只报一条 —— 报三条会像三处独立问题。"""
    result = validate_metric_plan([
        {"id": "a", "module": "count_total", "inputs": {"u": "b"}},
        {"id": "b", "module": "count_total", "inputs": {"u": "c"}},
        {"id": "c", "module": "count_total", "inputs": {"u": "a"}},
    ])
    assert kinds(result) == ["input_cycle"]
    hint = result["findings"][0]["hint"]
    assert "->" in hint
    assert hint.count("->") >= 3, "要给出环上的完整路径"


def test_two_node_cycle():
    result = validate_metric_plan([
        {"id": "x", "module": "count_total", "inputs": {"u": "y"}},
        {"id": "y", "module": "count_total", "inputs": {"u": "x"}},
    ])
    assert kinds(result) == ["input_cycle"]
    assert result["cycle"] == ["x"]


def test_no_cycle_when_dag():
    result = validate_metric_plan([
        {"id": "base", "module": "count_total"},
        {"id": "mid", "module": "count_total", "inputs": {"u": "base"}},
        {"id": "top", "module": "count_total", "inputs": {"u": "mid"}},
    ])
    assert result["ok"] is True
    assert result["order"] == ["base", "mid", "top"], "拓扑序要按依赖先后"


def test_unknown_field_only_when_pool_given():
    metrics = [{"id": "t", "module": "count_total", "required_fields": ["ghost"]}]
    assert validate_metric_plan(metrics)["ok"] is True, "没有字段池不能凭空判死"
    result = validate_metric_plan(metrics, ["real_a", "real_b"])
    assert kinds(result) == ["unknown_field"]


def test_known_field_passes():
    result = validate_metric_plan(
        [{"id": "t", "module": "count_total", "required_fields": ["real_a"]}],
        ["real_a"],
    )
    assert result["ok"] is True


def test_field_param_checked_against_pool():
    """参数里的列名也要能对上（kind: unknown_field）。"""
    result = validate_metric_plan(
        [{"id": "g", "module": "terms_distribution", "field": "ghost_col"}],
        ["real_col"],
    )
    assert kinds(result) == ["unknown_field"]
    assert result["findings"][0]["where"] == "field"


def test_missing_id():
    result = validate_metric_plan([{"module": "count_total"}])
    assert "missing_id" in kinds(result)


def test_bad_payload():
    assert validate_metric_plan(None)["ok"] is False
    assert validate_metric_plan([1, 2])["ok"] is False


def test_every_finding_has_location():
    """判据：每条都必须能指到地方，否则用户不知道改哪儿。"""
    result = validate_metric_plan([
        {"id": "a", "module": "no_such"},
        {"id": "b", "module": "count_total", "bogus": 1},
    ], ["f"])
    assert result["findings"]
    for f in result["findings"]:
        assert f["kind"], "缺 kind"
        assert f["where"], "缺位置"
        assert f["hint"], "缺修法"
