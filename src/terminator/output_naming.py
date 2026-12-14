from __future__ import annotations

from datetime import datetime
from pathlib import Path


def build_output_path(base_dir: str, no_timestamp: bool = False) -> Path:
    base = Path(base_dir)
    if no_timestamp:
        return base
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return base / f"report_{timestamp}"

