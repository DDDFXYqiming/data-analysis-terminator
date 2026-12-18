from __future__ import annotations

import re
from functools import lru_cache
from itertools import islice
from xml.etree.ElementTree import ParseError, fromstring

from openpyxl.utils import get_column_letter


def _standard_rows(sheet):
    try:
        from openpyxl.worksheet._reader import CELL_TAG, INLINE_STRING, WorkSheetParser
        source = sheet._get_source
        options = dict(shared_strings=sheet._shared_strings, data_only=True, epoch=sheet.parent.epoch,
                       date_formats=sheet.parent._date_formats, timedelta_formats=sheet.parent._timedelta_formats)
    except (ImportError, AttributeError):
        yield from sheet.iter_rows(values_only=True)
        return

    text_tag = INLINE_STRING[:-2] + "t"
    letters = [get_column_letter(i) for i in range(1, 1025)]

    class ValuesParser(WorkSheetParser):
        def parse_row(self, row):
            number = row.get("r")
            if number and number.isdecimal() and len(row) <= len(letters):
                values = []
                for col, cell in enumerate(row):
                    if (cell.tag != CELL_TAG or cell.get("t") != "inlineStr" or cell.get("s") is not None
                            or cell.get("r") != letters[col] + number):
                        break
                    if not len(cell):
                        values.append(None)
                    elif (len(cell) == 1 and cell[0].tag == INLINE_STRING and len(cell[0]) == 1
                          and cell[0][0].tag == text_tag and not len(cell[0][0])):
                        values.append(cell[0][0].text or "")
                    else:
                        break
                else:
                    self.row_counter = int(number)
                    return self.row_counter, values
            index, cells = super().parse_row(row)
            return index, sheet._get_row(cells, 1, None, True)

    with source() as stream:
        try:
            parser = ValuesParser(stream, **options)
        except TypeError:
            yield from sheet.iter_rows(values_only=True)
            return
        next_row = 1
        for idx, values in parser.parse():
            if next_row == 1 and idx > 1:
                yield ()
            if idx >= next_row:
                yield values
                next_row = idx + 1


@lru_cache(maxsize=16)
def _inline_pattern(width):
    cells = [
        rf'<c r="{get_column_letter(i)}\1" t="inlineStr"(?: ?/>|>(?:<is><t(?: xml:space="preserve")?>([^<]*)</t></is>)?</c>)'
        for i in range(1, width + 1)
    ]
    return re.compile((r'<row r="([1-9][0-9]{0,6})">' + "".join(cells)).encode())


def _decode_values(cells, width):
    text = b"\x7f".join(cells)
    if b"&" in text or b"\r" in text:
        text = (fromstring(b"<r>" + text + b"</r>").text or "").split("\x7f")
    else:
        if b"]]>" in text or _INVALID.search(text):
            raise ParseError("无效单元格")
        text = text.decode().split("\x7f")
    if len(text) != len(cells):
        text = [fromstring(b"<r>" + v + b"</r>").text or "" for v in cells]
    for pos in range(0, len(text), width):
        yield text[pos:pos + width]


def _inline_rows(source):
    head, marker, buf = source.read(65536).partition(b"<sheetData>")
    root = b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    if not marker or not head.startswith(root) or b"<!" in head or b"<?" in head:
        return
    width = 0
    expected = 1
    while True:
        parts = buf.split(b"</row>")
        buf = parts.pop()
        cells = []
        for raw in parts:
            if not width:
                width = raw.count(b"<c ")
                if not 0 < width <= 128:
                    return
                pattern = _inline_pattern(width)
            match = pattern.fullmatch(raw)
            if not match or int(match[1]) != expected:
                return
            cells.extend(match.groups(b"")[1:])
            expected += 1
        if cells:
            yield from _decode_values(cells, width)
        if buf.startswith(b"</sheetData>"):
            tail = buf + source.read(65536)
            if len(tail) > 65536 or b"<!" in tail or b"<row" in tail or b"<sheetData" in tail:
                return
            fromstring(head + marker + tail)
            return True
        if len(buf) > 2 * 1024**2:
            return
        more = source.read(256 * 1024)
        if not more:
            return
        buf += more


_INVALID = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def worksheet_values(sheet):
    emitted = 0
    if hasattr(sheet, "_get_source"):
        with sheet._get_source() as source:
            rows = _inline_rows(source)
            try:
                while True:
                    values = next(rows)
                    emitted += 1
                    yield values
            except StopIteration as done:
                if done.value:
                    return
            except (ParseError, UnicodeError):
                pass
    yield from islice(_standard_rows(sheet), emitted, None)
