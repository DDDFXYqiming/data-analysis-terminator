from pathlib import Path

import pytest

from terminator.api.mock_data import profile_metrics, story_matches
from terminator.api.story_signatures import SIGNATURES
from terminator.config.profile import load_profile


@pytest.mark.parametrize("name", sorted(SIGNATURES))
def test_story_layout_and_data(name):
    from copy import deepcopy
    from terminator.api.metric_check import check_profile

    cfg = deepcopy(load_profile(str(Path(__file__).resolve().parents[1] / "profiles" / name)))
    assert story_matches(cfg, name)
    assert not check_profile(str(cfg["_dir"]))["findings"]
    sections = cfg["render"]["content_templates"]["sections"]
    rows = [b for section in sections.values() for b in section["blocks"] if b["type"] == "row"]
    assert rows and all(len(row["blocks"]) == len(row["ratios"]) >= 2 for row in rows)
    blocks = [child for s in sections.values() for b in s["blocks"] for child in b.get("blocks", [b])]
    assert sum(b["type"] == "chart" for b in blocks) >= 4
    assert sum(b["type"] == "table" for b in blocks) <= 1
    data = profile_metrics(cfg, profile_name=name)
    for block in blocks:
        if "metric" in block:
            assert data[block["metric"]][block["rows"]]
    if name == "mock_story_shop":
        assert [r["count"] for r in data["shop_path"]["rows"]] == [8, 5, 3]
    elif name == "mock_story_stage":
        assert data["stage_return"]["rows"][-1]["retained"] is None
    elif name == "mock_story_care":
        routes = {r["group"]: r for r in data["care_routes"]["rows"]}
        assert routes["东线"]["standardized_rate"] < routes["西线"]["standardized_rate"]
    elif name == "mock_story_harbor":
        assert data["harbor_bridge"]["delta_total"] == 3100
    prefix = name.removeprefix("mock_story_")
    volume = data[prefix + "_volume"]["rows"][-1]["actual"]
    for key in ("split", "mix", "weeks"):
        assert sum(item["actual"] for item in data[prefix + "_" + key]["rows"]) == volume
    cfg["metrics"]["metrics"][0]["rows"][0]["actual"] = -99
    assert not story_matches(cfg, name)
