"""Expected native header cells for a plain, explicitly grouped result table."""
from __future__ import annotations

from dataclasses import dataclass

from terminator.render.blocks import header_runs


@dataclass(frozen=True)
class GroupedHeader:
    columns: tuple[str, ...]
    groups: tuple[str, ...]

    def markdown(self) -> list[str]:
        return [f"{group} / {label}" if group else label for label, group in zip(self.columns, self.groups)]

    def html(self) -> tuple:
        top = tuple(
            ("th", group, end - start, 1, "colgroup") if group
            else ("th", self.columns[start], 1, 2, "col")
            for start, end, group in header_runs(self.groups)
        )
        bottom = tuple(("th", label, 1, 1, "col") for label, group in zip(self.columns, self.groups) if group)
        return top, bottom

    def word(self) -> tuple:
        top = tuple(
            (group, end - start, None) if group
            else (self.columns[start], 1, "restart")
            for start, end, group in header_runs(self.groups)
        )
        bottom = tuple((label, 1, None) if group else ("", 1, "continue")
                       for label, group in zip(self.columns, self.groups))
        return top, bottom
