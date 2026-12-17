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
    assert sorted(len(row["blocks"]) for row in rows) == [2, 2, 2, 2, 3]
    data = profile_metrics(cfg, profile_name=name)
    prefix = name.removeprefix("mock_story_")
    volume = data[prefix + "_volume"]["rows"][-1]["actual"]
    for key in ("split", "mix", "weeks"):
        assert sum(item["actual"] for item in data[prefix + "_" + key]["rows"]) == volume
    cfg["metrics"]["metrics"][0]["rows"][0]["actual"] = -99
    assert not story_matches(cfg, name)

