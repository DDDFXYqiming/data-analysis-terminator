from __future__ import annotations

import textwrap
from pathlib import Path

import pytest


def _profile(tmp_path: Path, *, metrics: str, data: str | None = None, render: str = "chapters: []") -> str:
    root = tmp_path / "p"
    root.mkdir(parents=True, exist_ok=True)
    (root / "data.yaml").write_text(
        data
        or textwrap.dedent(
            """
            adapter: excel
            es_index: idx
            field_types:
              a: string
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    (root / "metrics.yaml").write_text(metrics, encoding="utf-8")
    (root / "render.yaml").write_text("components: {}\n", encoding="utf-8")
    (root / "report.yaml").write_text("title: t\nmetrics: []\n" + render.strip() + "\n", encoding="utf-8")
    return str(root)


# ---------- 指标存在性 ----------


def test_missing_referenced_metric_is_blocking(tmp_path: Path, monkeypatch) -> None:
    """报告章节引用了一个没定义的指标 —— 那节跑出来一定是空的。"""
    from terminator.api import metric_check

    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: {"a": "keyword"})
    path = _profile(
        tmp_path,
        metrics="metrics:\n  - {id: ok_metric, module: count_total}\n",
        render=textwrap.dedent(
            """
            chapters:
              - id: c1
                title: 第一章
                sections:
                  - id: s1
                    title: 第一节
                    metrics: [ghost_metric]
            """
        ),
    )
    report = metric_check.check_profile(path)
    assert report["ok"] is False
    hit = [f for f in report["findings"] if f["kind"] == "missing_metric"]
    assert hit, report["findings"]
    assert "ghost_metric" in hit[0]["message"]
    assert "第一节" in " ".join(hit[0]["where"]), "要说清是哪个小节在用，不然没法找"


def test_unused_broken_metric_is_not_blocking(tmp_path: Path, monkeypatch) -> None:
    from terminator.api import metric_check

    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: {"a": "keyword"})
    path = _profile(
        tmp_path,
        metrics=textwrap.dedent(
            """
            metrics:
              - id: used_ok
                module: count_total
              - id: unused_broken
                module: unknown_metric
                inputs: {facts: nowhere}
            """
        ),
        render=textwrap.dedent(
            """
            chapters:
              - id: c1
                title: 章
                sections:
                  - id: s1
                    title: 节
                    metrics: [used_ok]
            """
        ),
    )
    report = metric_check.check_profile(path)
    assert report["ok"] is True, "没有 blocking 就该是 ok"
    warn = [f for f in report["findings"] if f["kind"] == "missing_upstream"]
    assert warn and warn[0]["severity"] == "warning"


# ---------- 字段引用 ----------


def test_field_missing_from_es_mapping_is_blocking(tmp_path: Path, monkeypatch) -> None:
    from terminator.api import metric_check

    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: {"a": "keyword", "b": "keyword"})
    path = _profile(
        tmp_path,
        metrics=textwrap.dedent(
            """
            metrics:
              - id: m1
                module: date_histogram
                field: not_a_column
            """
        ),
        render=textwrap.dedent(
            """
            chapters:
              - id: c1
                title: 章
                sections:
                  - id: s1
                    title: 节
                    metrics: [m1]
            """
        ),
    )
    report = metric_check.check_profile(path)
    assert report["ok"] is False
    hit = [f for f in report["findings"] if f["kind"] == "missing_field"]
    assert hit
    assert "not_a_column" in hit[0]["message"]
    assert "m1.field" in hit[0]["message"], "要说清是哪一处引用"


def test_field_present_in_es_passes(tmp_path: Path, monkeypatch) -> None:
    """反向：字段真在索引里就不能报。只测「拦住了」等于没测。"""
    from terminator.api import metric_check

    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: {"a": "keyword", "b": "keyword"})
    path = _profile(
        tmp_path,
        metrics="metrics:\n  - {id: m1, module: date_histogram, field: a}\n",
        render=textwrap.dedent(
            """
            chapters:
              - id: c1
                title: 章
                sections:
                  - id: s1
                    title: 节
                    metrics: [m1]
            """
        ),
    )
    assert metric_check.check_profile(path)["ok"] is True


def test_uses_es_mapping_not_field_types(tmp_path: Path, monkeypatch) -> None:
    """**判据是 ES mapping，不是 `field_types`。**

    真实案例：`mock_library` 只声明 6 个字段，索引里有 16 个。拿声明当全集
    会把 10 个真实存在的字段全判成缺失。
    """
    from terminator.api import metric_check

    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: {"a": "keyword", "undeclared_but_real": "keyword"})
    path = _profile(
        tmp_path,
        # 只声明了 a，b 没声明
        data=textwrap.dedent(
            """
            adapter: excel
            es_index: idx
            field_types:
              a: string
            """
        ),
        metrics="metrics:\n  - {id: m1, module: x, field: undeclared_but_real}\n",
        render=textwrap.dedent(
            """
            chapters:
              - id: c1
                title: 章
                sections:
                  - id: s1
                    title: 节
                    metrics: [m1]
            """
        ),
    )
    report = metric_check.check_profile(path)
    assert not [f for f in report["findings"] if f["kind"] == "missing_field"], (
        "没在 field_types 里声明、但 ES 真有的字段，不能报缺失"
    )


# ---------- 拿不到 mapping 时不猜 ----------


def test_mapping_unavailable_is_info_not_fake_errors(tmp_path: Path, monkeypatch) -> None:
    """ES 连不上时只给一条 info，不冒出几十条「字段不存在」。"""
    from terminator.api import metric_check

    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: None)
    path = _profile(
        tmp_path,
        metrics=textwrap.dedent(
            """
            metrics:
              - id: m1
                module: x
                field: whatever
              - id: m2
                module: y
                field: another
            """
        ),
    )
    report = metric_check.check_profile(path)
    kinds = [f["kind"] for f in report["findings"]]
    assert "mapping_unavailable" in kinds
    assert "missing_field" not in kinds, "查不到就该说查不到，不能编出缺失"
    assert report["ok"] is True, "查不了不等于配错了"


def test_checked_reports_what_was_actually_looked_at(tmp_path: Path, monkeypatch) -> None:
    """`checked` 要能回答「到底查了什么」——「没报」不等于「没查」。"""
    from terminator.api import metric_check

    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: {"a": "keyword", "b": "keyword", "c": "keyword"})
    path = _profile(
        tmp_path,
        metrics="metrics:\n  - {id: m1, module: x, field: a}\n",
        render=textwrap.dedent(
            """
            chapters:
              - id: c1
                title: 章
                sections:
                  - id: s1
                    title: 节
                    metrics: [m1]
            """
        ),
    )
    checked = metric_check.check_profile(path)["checked"]
    assert checked["metrics"] == 1
    assert checked["referenced"] == 1
    assert checked["fields"]["esMappingAvailable"] is True
    assert checked["fields"]["esFieldCount"] == 3


# ---------- 字段参数识别 ----------


@pytest.mark.parametrize(
    "key,expected",
    [
        ("field", True),
        ("date_field", True),
        ("province_field", True),
        ("fields", False),  # 复数不猜
        ("limit", False),
        ("prompt", False),
    ],
)
def test_is_field_param(key: str, expected: bool) -> None:
    from terminator.api.metric_check import _is_field_param

    assert _is_field_param(key) is expected
