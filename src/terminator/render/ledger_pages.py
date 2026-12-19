"""Physical XLSX pages for one worksheet's selected data."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from terminator.render.ledger_rows import MAX_SHEET_DATA_ROWS

_PAGE_PREFIX = "DAT_LedgerPage_"


def page_row_limit(block: dict) -> int:
    raw = block.get("page_rows", MAX_SHEET_DATA_ROWS)
    if type(raw) is not int or not 1 <= raw <= MAX_SHEET_DATA_ROWS:
        raise ValueError(f"每张工作表的最多数据行必须为 1 至 {MAX_SHEET_DATA_ROWS} 的整数")
    return raw


def data_pages(count: int, capacity: int) -> int:
    return max(1, (count + capacity - 1) // capacity)


def excel_title_prefix(text: str, capacity: int) -> str:
    """The Excel name limit is measured in UTF-16 units, not Unicode scalars."""
    for index, char in enumerate(text):
        capacity -= 1 + (ord(char) > 0xFFFF)
        if capacity < 0:
            return text[:index]
    return text


@dataclass
class PageGroup:
    first: Any
    capacity: int
    pages: list = field(default_factory=list)
    next_suffix: int = 2

    def __post_init__(self):
        self.pages.append(self.first)


class LedgerPages:
    def __init__(self, book, requested_names):
        self.book = book
        self.reserved = {name[:31].casefold() for name in requested_names}
        self.groups: dict[str, PageGroup] = {}
        self.identifier = 0

    def register(self, first, capacity: int) -> PageGroup:
        group = PageGroup(first, capacity)
        self.groups[first.title] = group
        return group

    def next_title(self, group: PageGroup) -> str:
        used = self.reserved | {name.casefold() for name in self.book.sheetnames}
        while True:
            suffix = f" (续{group.next_suffix})"
            group.next_suffix += 1
            name = excel_title_prefix(group.first.title, 31 - len(suffix)) + suffix
            if name.casefold() not in used:
                return name

    def add(self, group: PageGroup, sheet) -> None:
        from openpyxl.utils.cell import quote_sheetname
        from openpyxl.workbook.defined_name import DefinedName

        self.identifier += 1
        group.pages.append(sheet)
        anchors = ",".join(f"{quote_sheetname(page.title)}!$A$1" for page in (group.first, sheet))
        # Only internal sheet references, with standard spreadsheet name escaping.
        self.book.defined_names.add(DefinedName(f"{_PAGE_PREFIX}{self.identifier}", attr_text=anchors, hidden=True))


class LedgerPageDifference(ValueError):
    """A known XLSX page does not match the split expected from the frozen result."""


def continuation_titles(book, first: str) -> list[str]:
    titles = [first]
    for name, entry in book.defined_names.items():
        if not name.startswith(_PAGE_PREFIX):
            continue
        destinations = [(sheet.replace("''", "'"), anchor) for sheet, anchor in entry.destinations]
        if not destinations or destinations[0][0] != first:
            continue
        if (len(destinations) != 2 or any(anchor != "$A$1" for _, anchor in destinations)
                or destinations[1][0] in titles):
            raise LedgerPageDifference("实际工作簿的续表链接无效或重复")
        titles.append(destinations[1][0])
    start = book.sheetnames.index(first)
    if book.sheetnames[start:start + len(titles)] != titles:
        raise LedgerPageDifference("实际工作簿的续表缺失或顺序不一致")
    return titles
