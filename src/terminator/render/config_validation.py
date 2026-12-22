"""One set of static render checks for edits, packages, and report admission."""
from __future__ import annotations

from dataclasses import dataclass

from .number_display import validate_display_config
from .table_rank_window import validate_rank_windows
from .word_pagination import pagination_errors


@dataclass(frozen=True)
class RenderIssue:
    kind: str
    path: str
    target: str
    message: str
    fix: str

    def preflight(self):
        return {"kind": self.kind, "severity": "blocking", "target": self.target,
                "message": self.message, "where": [self.path], "fix": self.fix}


def has_word_output(profile: dict) -> bool:
    report = profile.get("report")
    outputs = report.get("outputs") if isinstance(report, dict) else None
    return isinstance(outputs, dict) and bool(outputs.get("docx"))


def render_issues(render: dict, *, check_word: bool = True):
    for check, kind, path, target, fix in (
        (validate_display_config, "invalid_number_display", "render.number_display / columns.number_display",
         "数字显示", "核对数字格式、位数和列级规则"),
        (validate_rank_windows, "invalid_rank_window", "render.content_templates.sections",
         "表格排名区间", "核对排序列、对象键、并列规则和位次范围"),
    ):
        try:
            check(render)
        except (TypeError, ValueError) as exc:
            yield RenderIssue(kind, path, target, str(exc), fix)
    if check_word:
        for error in pagination_errors(render):
            yield RenderIssue("invalid_word_pagination", error.path, error.target, f"{error.target}：{error.problem}", error.fix)


def validate_render(render: dict, *, check_word: bool = True) -> None:
    if issue := next(render_issues(render, check_word=check_word), None):
        raise ValueError(f"{issue.path}：{issue.message}。{issue.fix}")
