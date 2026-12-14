from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from terminator.api.field_impact import (
    DEFINITION_KEYS,
    delete_blockers,
    describe_impact,
    field_references,
    rename_references,
)
from terminator.api.fields_io import FIELD_TYPES, write_fields


def _real_cfg() -> dict:
    """读真实档案 mock_library —— 它有 6 个字段、30+ 处引用。"""
    base = Path("profiles/mock_library")
    cfg: dict = {}
    for part, name in (
        ("data", "data.yaml"),
        ("metrics", "metrics.yaml"),
        ("render", "render.yaml"),
        ("report", "report.yaml"),
    ):
        path = base / name
        if path.exists():
            cfg[part] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return cfg


class TestReferencesAgainstRealProfile:
    def test_finds_references_at_all(self) -> None:
        """真实档案里必须有引用可找 —— 找不到就说明扫描整个失效了。"""
        refs = field_references(_real_cfg())
        assert len(refs) > 20, f"只找到 {len(refs)} 处，真实档案远不止这些"

    def test_covers_more_than_the_obvious_key(self) -> None:
        refs = field_references(_real_cfg())
        suffixes = {r["path"].rsplit(".", 1)[-1] for r in refs}
        assert "field" in suffixes
        assert len(suffixes) > 1, f"只认到一种键名：{suffixes}"

    def test_data_part_is_scanned_but_definitions_are_not(self) -> None:
        """`data` 要扫（`date_field` 是引用），但那五个定义键不算引用。

        不跳过定义键的话，每个字段都会「自己引用自己」，报告全是噪音。
        """
        cfg = _real_cfg()
        refs = field_references(cfg)
        data_refs = [r for r in refs if r["path"].startswith("data.")]
        assert data_refs, "data 里的引用（如 date_field）没被扫到"
        for ref in data_refs:
            # 路径的第二段不能是定义键
            key = ref["path"].split(".")[1].split("[")[0]
            assert key not in DEFINITION_KEYS, f"定义键被当成了引用：{ref['path']}"

    def test_every_seen_field_is_reported(self) -> None:
        """被引用的字段都要能查出来，不能只报第一个。"""
        cfg = _real_cfg()
        names = list((cfg["data"].get("field_types") or {}))
        seen = {r["field"] for r in field_references(cfg)}
        assert seen.issubset(set(names))
        assert len(seen) >= 3


class TestDescribeImpact:
    def test_delete_on_heavily_used_field_is_blocked(self) -> None:
        cfg = _real_cfg()
        impact = describe_impact(cfg, "loan_date", change="delete")
        assert impact["count"] > 5
        assert impact["blockers"], "有引用却没给拦阻理由"

    def test_delete_on_unused_field_is_clean(self) -> None:
        cfg = _real_cfg()
        impact = describe_impact(cfg, "title", change="delete")
        assert impact["count"] == 0
        assert impact["blockers"] == []

    def test_retype_within_same_group_is_not_blocked(self) -> None:
        """文本→文本（string↔keyword）不算破坏取数语义。"""
        cfg = {"data": {"field_types": {"a": "keyword"}}, "metrics": {"metrics": [{"field": "a"}]}}
        impact = describe_impact(cfg, "a", change="retype", new_type="string")
        assert impact["blockers"] == [], "同组换名不该拦"

    def test_retype_across_groups_is_blocked(self) -> None:
        """日期→数值会改变取数语义，必须拦。"""
        cfg = {"data": {"field_types": {"a": "date"}}, "metrics": {"metrics": [{"field": "a"}]}}
        impact = describe_impact(cfg, "a", change="retype", new_type="number")
        assert impact["blockers"]

    def test_by_owner_groups_paths(self) -> None:
        cfg = _real_cfg()
        impact = describe_impact(cfg, "loan_date", change="delete")
        owners = {o["owner"] for o in impact["byOwner"]}
        assert "指标" in owners
        # 分组里每条路径都要带 count
        for group in impact["byOwner"]:
            assert group["count"] == len(group["paths"])


class TestRenameReferences:
    def test_renames_every_occurrence(self) -> None:
        """改名后旧名必须**一处不剩** —— 悬空引用不报错，只是取数空。"""
        cfg = _real_cfg()
        before = sum(1 for r in field_references(cfg) if r["field"] == "loan_date")
        assert before > 5

        changed, count = rename_references(cfg, {"loan_date": "borrow_date"})
        assert count == before, f"改 {before} 处却只报了 {count}"
        assert "metrics" in changed

        after = [r for r in field_references(cfg) if r["field"] == "loan_date"]
        assert after == [], f"还有残留：{after}"

    def test_also_renames_inside_data(self) -> None:
        cfg = _real_cfg()
        if "date_field" not in (cfg["data"] or {}):
            pytest.skip("这份档案没有 date_field")
        rename_references(cfg, {"loan_date": "borrow_date"})
        assert cfg["data"]["date_field"] == "borrow_date"

    def test_does_not_chain(self) -> None:
        cfg = {"metrics": {"metrics": [{"field": "a"}, {"field": "b"}]}}
        rename_references(cfg, {"a": "b", "b": "c"})
        assert cfg["metrics"]["metrics"][0]["field"] == "b"
        assert cfg["metrics"]["metrics"][1]["field"] == "c"

    def test_definition_keys_untouched(self) -> None:
        """`field_types` 的 key 是字段定义，改名由 `_apply_fields` 负责，
        不该被 `rename_references` 顺手改掉 —— 否则会改两次。"""
        cfg = {"data": {"field_types": {"a": "keyword"}}, "metrics": {"metrics": [{"field": "a"}]}}
        rename_references(cfg, {"a": "b"})
        assert cfg["data"]["field_types"] == {"a": "keyword"}


class TestDeleteBlockers:
    def test_batch_counts(self) -> None:
        cfg = _real_cfg()
        result = delete_blockers(cfg, ["loan_date", "title"])
        assert result["blocked"] is True
        assert result["total"] >= result["byField"]["loan_date"] > 0
        assert result["byField"]["title"] == 0


class TestWriteFieldsRenamesRefs:
    def _profile(self, root: Path) -> Path:
        target = root / "p"
        target.mkdir()
        (target / "data.json").write_text(
            json.dumps(
                {
                    "adapter": "excel",
                    "es_index": "p_index",
                    "date_field": "日期",
                    "required_fields": ["日期", "门店"],
                    "field_types": {"日期": "date", "门店": "keyword"},
                    "field_roles": {"日期": "display", "门店": "display"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (target / "metrics.json").write_text(
            json.dumps({"metrics": [{"id": "m1", "field": "日期"}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        (target / "report.json").write_text('{"title": "p", "chapters": []}', encoding="utf-8")
        return target

    def test_rename_writes_metrics_too(self, tmp_path: Path) -> None:
        target = self._profile(tmp_path)
        result = write_fields(
            target,
            [
                {"name": "借阅日", "type": "date", "role": "display", "required": True},
                {"name": "门店", "type": "keyword", "role": "display", "required": True},
            ],
        )
        assert "metrics.json" in result["written"], "改名的引用没写回 metrics"
        assert result["renamedRefs"] == 2  # metrics.field + data.date_field

        saved_metrics = json.loads((target / "metrics.json").read_text(encoding="utf-8"))
        assert saved_metrics["metrics"][0]["field"] == "借阅日"

        saved_data = json.loads((target / "data.json").read_text(encoding="utf-8"))
        assert saved_data["date_field"] == "借阅日"
        assert saved_data["es_index"] == "p_index", "不该碰的键被改了"

    def test_keyword_type_is_preserved(self, tmp_path: Path) -> None:
        """保存时 keyword 不能被悄悄地改写成 string。"""
        target = self._profile(tmp_path)
        write_fields(
            target,
            [
                {"name": "日期", "type": "date", "role": "display", "required": True},
                {"name": "门店", "type": "keyword", "role": "display", "required": True},
            ],
        )
        saved = json.loads((target / "data.json").read_text(encoding="utf-8"))
        assert saved["field_types"]["门店"] == "keyword"

    def test_adding_a_field_does_not_rename_anything(self, tmp_path: Path) -> None:
        """只加一列（数量变化）时不该做任何改名推断。"""
        target = self._profile(tmp_path)
        result = write_fields(
            target,
            [
                {"name": "日期", "type": "date", "role": "display", "required": True},
                {"name": "门店", "type": "keyword", "role": "display", "required": True},
                {"name": "册数", "type": "number", "role": "measure"},
            ],
        )
        assert result["renamedRefs"] == 0
        saved_metrics = json.loads((target / "metrics.json").read_text(encoding="utf-8"))
        assert saved_metrics["metrics"][0]["field"] == "日期"


class TestFieldTypeWhitelist:
    def test_keyword_and_date_are_allowed(self) -> None:
        """这两项最常用却曾被漏掉，单独钉一条。"""
        assert "keyword" in FIELD_TYPES
        assert "date" in FIELD_TYPES
