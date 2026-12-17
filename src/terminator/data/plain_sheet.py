from __future__ import annotations

from openpyxl.utils import get_column_letter


def worksheet_values(sheet):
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
