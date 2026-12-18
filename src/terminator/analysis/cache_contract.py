"""Identify the statistics implementation independently of the DAT release."""
from __future__ import annotations

import hashlib
import sys
from functools import lru_cache
from importlib import metadata
from pathlib import Path

from terminator.data.revisions import digest

_PACKAGE = Path(__file__).resolve().parents[1]
# Only the configuration, source, execution and normalization stack. API UI,
# report rendering, SDK entry points, __version__ and front-end assets are not
# part of a saved aggregate. These two rendering helpers discover metric inputs.
_TREES = ("analysis", "config", "data")
_FILES = (
    "agent_core.py", "business_rules.py", "business_rule_subtable.py",
    "llm_client.py", "progress.py", "render/chapter_overview.py", "render/table_provinces.py",
)
_DEPENDENCIES = (
    "duckdb", "elasticsearch", "elastic-transport", "urllib3",
    "pandas", "numpy", "python-dateutil", "tzdata",
    "openpyxl", "et-xmlfile", "python-calamine",
    "PyYAML", "pydantic", "pydantic-core", "pydantic-settings", "python-dotenv",
)


def _version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


@lru_cache(maxsize=1)
def implementation_stamp() -> str | None:
    # The fingerprint describes the code loaded by this backend process.
    try:
        files = {_PACKAGE / name for name in _FILES}
        for name in _TREES:
            tree = _PACKAGE / name
            if not (tree / "__init__.py").is_file():
                return None
            files.update(tree.rglob("*.py"))
        content = []
        for path in sorted(files):
            if path.resolve() != path:
                return None
            blob = path.read_bytes().replace(b"\r\n", b"\n")
            content.append((path.relative_to(_PACKAGE).as_posix(), hashlib.sha256(blob).hexdigest()))
        return digest([
            sys.implementation.name, tuple(sys.version_info),
            [(name, _version(name)) for name in _DEPENDENCIES], content,
        ])
    except (OSError, ValueError):
        # Source-less/vendor builds and incomplete environments cannot prove
        # compatibility. An absent stamp never acts as a wildcard.
        return None


def receipt_scope(metrics: list[dict], required) -> tuple[str, bool] | None:
    from terminator.analysis.metrics._query_plan import build_metric_definitions, order_metric_dependencies
    from terminator.analysis.metrics._registry import get_metric_modules

    stamp = implementation_stamp()
    if stamp is None:
        return None
    try:
        definitions = build_metric_definitions(metrics)
        modules = get_metric_modules()
        aggregate_only = True
        for mid in order_metric_dependencies(required, definitions):
            name = definitions[mid].module
            module = modules[name]
            owner = type(module).__module__
            source = Path(sys.modules[owner].__file__).resolve()
            if not source.is_relative_to(_PACKAGE / "analysis" / "metrics") or source.suffix != ".py":
                return None
            aggregate_only &= name != "sample_records"
        return stamp, aggregate_only
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return None
