from __future__ import annotations

import json
import pytest

from terminator.api.app import ProfileCreateRequest, _new_profile_parts


def _parts(**kwargs) -> dict:
    req = ProfileCreateRequest(**kwargs)
    return _new_profile_parts(req, kwargs.get("name") or "blank_probe")


class TestBlankProfileParts:
    def test_no_fields_is_accepted(self) -> None:
        """不传 fields = 空白创建，不该报错。"""
        parts = _parts(name="blank_probe")
        assert parts

    def test_fields_null_is_rejected(self) -> None:
        """显式传 null 仍然拒绝 —— 那是前端 bug 的信号，不是「没有字段」。"""
        with pytest.raises(ValueError, match="fields 不能为 null"):
            _parts(name="blank_probe", fields=None)

    def test_required_fields_is_empty_not_made_up(self) -> None:
        """核心断言：不能凭空冒出字段名。"""
        parts = _parts(name="blank_probe")
        data = parts["data"]
        assert data["required_fields"] == []
        # 空字段时不该写这三张映射表（写了就是虚构）
        assert "field_aliases" not in data
        assert "field_types" not in data
        assert "field_roles" not in data

    def test_no_metrics_or_chapters(self) -> None:
        """不生成示例统计。"""
        parts = _parts(name="blank_probe")
        assert parts["metrics"] == {"metrics": []}
        assert parts["report"]["chapters"] == []
        assert parts["report"]["outputs"] == {}

    def test_es_index_follows_same_naming_rule(self) -> None:
        """空白档案也要有可用索引名，规则与有字段时一致。"""
        parts = _parts(name="blank_probe")
        assert parts["data"]["es_index"] == "blank_probe_index"

        underscore = _parts(name="_probe")
        assert underscore["data"]["es_index"] == "profile._probe_index"

    def test_title_falls_back_to_name(self) -> None:
        parts = _parts(name="blank_probe")
        assert parts["report"]["title"] == "blank_probe"

    def test_given_title_is_used(self) -> None:
        parts = _parts(name="blank_probe", title="我的月报")
        assert parts["report"]["title"] == "我的月报"


class TestFieldsPathUnchanged:

    def test_fields_still_produce_mappings(self) -> None:
        parts = _parts(
            name="with_fields",
            fields=[
                {"name": "月份", "type": "datetime", "role": "display"},
                {"name": "借阅量", "type": "number", "role": "calculate"},
            ],
        )
        data = parts["data"]
        assert data["required_fields"] == ["月份", "借阅量"]
        assert data["field_types"] == {"月份": "datetime", "借阅量": "number"}
        assert data["field_roles"] == {"月份": "display", "借阅量": "calculate"}
        # 有字段时才会配产物
        assert parts["report"]["outputs"]

    def test_duplicate_field_names_rejected(self) -> None:
        with pytest.raises(ValueError):
            _parts(
                name="dup",
                fields=[
                    {"name": "月份", "type": "string", "role": "display"},
                    {"name": "月份", "type": "number", "role": "calculate"},
                ],
            )


class TestRequestShapes:

    def test_missing_key_means_blank(self) -> None:
        req = ProfileCreateRequest(name="blank_probe")
        assert "fields" not in req.model_fields_set
        parts = _new_profile_parts(req, "blank_probe")
        assert parts["data"]["required_fields"] == []

    def test_null_is_rejected_with_clear_message(self) -> None:
        req = ProfileCreateRequest(name="blank_probe", fields=None)
        with pytest.raises(ValueError, match="fields 不能为 null"):
            _new_profile_parts(req, "blank_probe")
