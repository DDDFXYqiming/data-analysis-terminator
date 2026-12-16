from types import SimpleNamespace

import pytest
from docx import Document

from terminator.render.docx_report import render_all_docx
from terminator.render.table_section import render_table_section

DATA = {"metric_results": {"loans": {"total": 1234}, "branches": {"total": 3}}}


def _render(findings, placement):
    section = SimpleNamespace(id="overview", title="概览")
    if placement == "block":
        config = {"blocks": [{"type": "findings", **findings}]}
    else:
        config = {"findings": findings}
    return render_table_section(DATA, {}, section, {"sections": {section.id: config}})


@pytest.mark.parametrize("placement", ["block", "section"])
def test_findings_paragraph_keeps_title_order_and_metric_overrides(placement):
    findings = {
        "paragraph": True,
        "title": "本期速览",
        "metric": "loans",
        "items": [
            {"text": "借阅 {total} 册次。"},
            {"text": "  "},
            {"metric": "branches", "text": "覆盖\n\n{total} 家分馆！"},
        ],
    }
    assert _render(findings, placement) == "## 概览\n\n**本期速览**\n\n借阅 1,234 册次。 覆盖 3 家分馆！\n"


@pytest.mark.parametrize("placement", ["block", "section"])
@pytest.mark.parametrize("options", [{}, {"paragraph": False}])
def test_findings_default_and_false_are_still_lists(placement, options):
    findings = {**options, "items": [{"text": "甲"}, {"text": ""}, {"text": "乙"}]}
    assert _render(findings, placement) == "## 概览\n\n**核心发现**\n\n- 甲\n- 乙\n"


def test_blank_findings_do_not_leave_a_heading():
    assert _render({"paragraph": True, "items": [{"text": "  \n "}]}, "section") == "## 概览\n"


def test_word_findings_can_mix_paragraph_and_list_in_one_section(tmp_path):
    for name in ("data", "metrics"):
        (tmp_path / f"{name}.yaml").write_text("{}", encoding="utf-8")
    (tmp_path / "report.yaml").write_text(
        """outputs:
  docx: [{key: report, filename: report.docx}]
chapters:
  - id: first
    sections: [{id: overview, title: 概览, renderer: table_section}]
""",
        encoding="utf-8",
    )
    (tmp_path / "render.yaml").write_text(
        """content_templates:
  sections:
    overview:
      blocks:
        - type: findings
          paragraph: true
          items: [{text: 甲。}, {text: 乙。}]
      findings:
        title: 逐项说明
        items: [{text: 丙}, {text: 丁}]
""",
        encoding="utf-8",
    )
    output = render_all_docx(DATA, {}, tmp_path, str(tmp_path))["report"]
    paragraphs = Document(output).paragraphs
    assert [(p.text, p.style.name) for p in paragraphs[-5:]] == [
        ("核心发现", "Normal"),
        ("甲。 乙。", "Normal"),
        ("逐项说明", "Normal"),
        ("丙", "List Bullet"),
        ("丁", "List Bullet"),
    ]
