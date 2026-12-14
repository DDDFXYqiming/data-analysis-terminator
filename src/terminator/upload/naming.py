from __future__ import annotations

import re
from datetime import date


def _stem(op_date: date, prefix: str) -> str:
    if not isinstance(prefix, str) or not re.fullmatch(r"[\w-][\w.-]{0,95}", prefix):
        raise ValueError("上传文件前缀应为 1 至 96 个字母、数字、点、横线或下划线，不能以点开头")
    return f"{prefix}_{op_date:%Y%m%d}_"


def build_upload_filename(op_date: date, seq: int, prefix: str = "report") -> str:
    if not 1 <= seq <= 999:
        raise ValueError(f"序号超出范围 1-999: {seq}")
    return f"{_stem(op_date, prefix)}{seq:03d}.zip"


def infer_next_seq(existing_filenames, op_date: date, prefix: str = "report") -> int:
    pattern = re.compile(re.escape(_stem(op_date, prefix)) + r"([0-9]{3})\.zip")
    seqs = (int(m[1]) for name in existing_filenames if (m := pattern.fullmatch(str(name))))
    return max(seqs, default=0) + 1
