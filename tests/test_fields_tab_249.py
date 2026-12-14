from __future__ import annotations

import json
from pathlib import Path

import pytest

from terminator.api.fields_io import (
    FIELD_TYPES,
    FieldsConflict,
    _apply_fields,
    normalize_fields,
    semantic_fields,
    write_fields,
)


def _make_profile(root: Path, name: str = "probe") -> Path:
    """造一份最小可读的档案（data/metrics/report 三件套必须齐）。"""
    target = root / name
    target.mkdir(parents=True)
    (target / "data.json").write_text(
        json.dumps(
            {
                "adapter": "excel",
                "es_index": f"{name}_index",
                "required_fields": ["月份", "借阅量"],
                "field_aliases": {"月份": "月份", "借阅量": "借阅量"},
                "field_types": {"月份": "datetime", "借阅量": "number"},
                "field_roles": {"月份": "display", "借阅量": "calculate"},
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (target / "metrics.json").write_text('{"metrics": []}\n', encoding="utf-8")
    (target / "report.json").write_text(
        json.dumps({"title": name, "outputs": {}, "chapters": []}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (target / "render.yaml").write_text("content_templates:\n  sections: {}\n", encoding="utf-8")
    return target


class TestNormalizeFields:
    def test_rejects_blank_name_with_row_number(self) -> None:
        with pytest.raises(ValueError, match="第 1 行的字段名为空"):
            normalize_fields([{"name": "  ", "type": "string"}])

    def test_rejects_duplicate_after_strip(self) -> None:
        """最容易发生的一种：复制粘贴带尾随空格。"""
        with pytest.raises(ValueError, match="第 2 行与第 1 行字段名重复"):
            normalize_fields([{"name": "a", "type": "string"}, {"name": " a ", "type": "string"}])

    def test_rejects_unknown_type(self) -> None:
        with pytest.raises(ValueError, match="不支持的字段类型"):
            normalize_fields([{"name": "a", "type": "money"}])

    def test_rejects_unknown_role(self) -> None:
        with pytest.raises(ValueError, match="不支持的字段用途"):
            normalize_fields([{"name": "a", "type": "string", "role": "weird"}])

    def test_rejects_empty_list(self) -> None:
        with pytest.raises(ValueError, match="至少保留一个字段"):
            normalize_fields([])

    def test_rejects_alias_colliding_with_name(self) -> None:
        with pytest.raises(ValueError, match="与第 1 行的字段名冲突"):
            normalize_fields([{"name": "a", "type": "string"}, {"name": "b", "type": "string", "alias": "a"}])

    def test_rejects_duplicate_alias(self) -> None:
        with pytest.raises(ValueError, match="与第 1 行重复"):
            normalize_fields(
                [{"name": "a", "type": "string", "alias": "x"}, {"name": "b", "type": "string", "alias": "x"}]
            )

    def test_defaults_role_from_nothing(self) -> None:
        out = normalize_fields([{"name": "a", "type": "string"}])
        assert out[0]["role"] == "display"
        assert out[0]["required"] is False


class TestSemanticFields:
    def test_lists_field_types_not_required_fields(self) -> None:
        """清单以 field_types 为准 —— required_fields 只标必填。"""
        data = {
            "required_fields": ["月份"],
            "field_types": {"月份": "datetime", "借阅量": "number", "分馆": "string"},
            "field_roles": {"月份": "display"},
        }
        out = semantic_fields(data)
        assert [f["name"] for f in out] == ["月份", "借阅量", "分馆"]
        assert {f["name"]: f["required"] for f in out} == {"月份": True, "借阅量": False, "分馆": False}

    def test_number_is_measure_others_dimension(self) -> None:
        data = {"field_types": {"月份": "datetime", "借阅量": "number"}}
        roles = {f["name"]: f["role"] for f in semantic_fields(data)}
        assert roles["借阅量"] == "measure"
        assert roles["月份"] == "dimension"

    def test_declared_calculate_wins_over_type(self) -> None:
        """显式声明优先：文本列被标成 calculate 时算度量。"""
        data = {"field_types": {"编号": "string"}, "field_roles": {"编号": "calculate"}}
        assert semantic_fields(data)[0]["role"] == "measure"

    def test_alias_survives(self) -> None:
        """alias 必须出现在结果里 —— 少了它前端保存后会把整列刷空。"""
        data = {"field_types": {"借阅量": "number"}, "field_aliases": {"借阅量": "借书册数"}}
        assert semantic_fields(data)[0]["alias"] == "借书册数"

    def test_no_field_types_is_empty_not_error(self) -> None:
        """空白档案是合法状态，不该抛异常。"""
        assert semantic_fields({}) == []


class TestApplyFieldsPreservesOtherKeys:
    def test_adapter_and_index_untouched(self) -> None:
        data = {
            "adapter": "field_pool",
            "es_index": "x_index",
            "required_fields": ["a"],
            "field_types": {"a": "string"},
            "field_roles": {"a": "display"},
            "group_field": "a",
        }
        fields = normalize_fields([{"name": "b", "type": "number", "role": "calculate", "required": True}])
        out = _apply_fields(data, fields)
        assert out["adapter"] == "field_pool"
        assert out["es_index"] == "x_index"
        # group_field 是别的键，同样不该被碰
        assert out["group_field"] == "a"

    def test_order_follows_input(self) -> None:
        data = {"field_types": {"a": "string"}}
        fields = normalize_fields(
            [{"name": "z", "type": "string"}, {"name": "a", "type": "string"}, {"name": "m", "type": "string"}]
        )
        assert list(_apply_fields(data, fields)["field_types"]) == ["z", "a", "m"]

    def test_alias_map_dropped_when_none_given(self) -> None:
        """一个别名都没配时不留「自己映射到自己」的空表。"""
        data = {"field_types": {"a": "string"}, "field_aliases": {"a": "a"}}
        out = _apply_fields(data, normalize_fields([{"name": "a", "type": "string"}]))
        assert "field_aliases" not in out


class TestWriteFields:
    def test_writes_only_data(self, tmp_path: Path) -> None:
        """其它 part 的文件字节不变。"""
        target = _make_profile(tmp_path)
        before = {p.name: p.read_bytes() for p in target.iterdir() if p.name != "data.json"}

        write_fields(target, [{"name": "月份", "type": "datetime", "role": "dimension", "required": True}])

        after = {p.name: p.read_bytes() for p in target.iterdir() if p.name != "data.json"}
        assert before == after, "只该写 data.json"

    def test_roundtrip_includes_alias(self, tmp_path: Path) -> None:
        """保存的返回值里必须带 alias —— 前端拿它重建草稿。"""
        target = _make_profile(tmp_path)
        result = write_fields(
            target,
            [{"name": "借阅量", "type": "number", "role": "measure", "required": True, "alias": "借书册数"}],
        )
        assert result["fields"][0]["alias"] == "借书册数"

    def test_saved_file_is_readable_again(self, tmp_path: Path) -> None:
        """落盘后重新读，顺序与定义一致。"""
        target = _make_profile(tmp_path)
        write_fields(
            target,
            [
                {"name": "z", "type": "string"},
                {"name": "a", "type": "integer", "required": True},
            ],
        )
        saved = json.loads((target / "data.json").read_text(encoding="utf-8"))
        assert list(saved["field_types"]) == ["z", "a"]
        assert saved["required_fields"] == ["a"]
        assert saved["adapter"] == "excel"
        assert saved["es_index"] == "probe_index"

    def test_conflict_when_disk_changed_underneath(self, tmp_path: Path) -> None:
        target = _make_profile(tmp_path)
        data = target / "data.json"

        from terminator.api import fields_io as mod

        real_write = mod.write_profile

        def write_then_hijack(stage: Path, body: dict) -> list[str]:
            names = real_write(stage, body)
            data.write_text(
                '{"adapter": "hijacked", "es_index": "h", "required_fields": []}',
                encoding="utf-8",
            )
            return names

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(mod, "write_profile", write_then_hijack)
            with pytest.raises(FieldsConflict):
                write_fields(target, [{"name": "a", "type": "string"}])

        # 别人的内容没被覆盖
        assert "hijacked" in data.read_text(encoding="utf-8")

    def test_missing_data_part_is_clear_error(self, tmp_path: Path) -> None:
        target = tmp_path / "nodata"
        target.mkdir()
        (target / "metrics.json").write_text('{"metrics": []}', encoding="utf-8")
        (target / "report.json").write_text('{"chapters": []}', encoding="utf-8")
        with pytest.raises(ValueError, match="data"):
            write_fields(target, [{"name": "a", "type": "string"}])


class TestFieldTypesContract:
    def test_types_cover_every_type_used_by_real_profiles(self) -> None:
        from pathlib import Path

        used: set[str] = set()
        for profile_dir in Path("profiles").iterdir():
            if not profile_dir.is_dir():
                continue
            for name in ("data.yaml", "data.yml", "data.json"):
                path = profile_dir / name
                if not path.exists():
                    continue
                try:
                    if path.suffix == ".json":
                        import json

                        body = json.loads(path.read_text(encoding="utf-8"))
                    else:
                        import yaml

                        body = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                except Exception:
                    continue
                used |= {str(v) for v in (body.get("field_types") or {}).values()}
                break

        missing = used - set(FIELD_TYPES)
        assert not missing, f"白名单缺了真实档案在用的类型：{sorted(missing)}"
