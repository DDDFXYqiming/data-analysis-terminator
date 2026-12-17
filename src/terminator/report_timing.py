"""Measured report durations, separate from job recovery and artifact ownership."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from collections.abc import Iterable, Mapping
from urllib.parse import urlsplit

from terminator.report_history import FORMAT_DIRS, manifest_path, read_manifest

_RUN_ID = re.compile(r"[0-9a-f]{12}")
_FORMATS = frozenset(FORMAT_DIRS)
_MAX_MANIFEST = 1024 * 1024


def service_origin(value: str | None) -> tuple[str, str | None, int | None]:
    url = urlsplit(value or "")
    return url.scheme, url.hostname, url.port


def timing_scope(profile: str, snapshot: dict, start: str | None, end: str | None, runtime: tuple) -> str:
    # Treat touching a config file as the same report; actual bytes, input versions,
    # date range and non-secret runtime settings distinguish different workloads.
    shape = {
        key: value if key in {"dataset", "auxiliary"} else [value[0], value[-1]]
        for key, value in snapshot.items()
    }
    key = ["report-through-artifacts-v1", profile, shape, start or None, end or None, runtime]
    raw = json.dumps(key, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def timing_sample(scope: str, epoch: float, duration: float) -> dict:
    return {"scope": scope, "finished_at": epoch, "duration_seconds": duration}


def _measured(timing: object, scope: str) -> tuple[float, float] | None:
    if not isinstance(timing, dict) or timing.get("scope") != scope:
        return None
    values = (timing.get("finished_at"), timing.get("duration_seconds"))
    if any(type(value) not in (int, float) for value in values):
        return None
    try:
        epoch, duration = (float(value) for value in values)
    except (ValueError, OverflowError):
        return None
    if epoch <= 0 or duration <= 0 or not (math.isfinite(epoch) and math.isfinite(duration)):
        return None
    return epoch, duration


def _has_file(directory: Path, files: Iterable[object]) -> bool:
    for raw in files:
        if not isinstance(raw, str) or not raw:
            continue
        rel = Path(raw)
        if rel.is_absolute() or len(rel.parts) < 2 or rel.parts[0] not in _FORMATS or ".." in rel.parts:
            continue
        try:
            path = directory / rel
            if path.resolve() != path or not path.is_file():
                continue
            with path.open("rb") as handle:
                if handle.read(1):
                    return True
        except (OSError, ValueError, RuntimeError):
            continue
    return False


def useful_timing_range(durations: list[float]) -> tuple[int, int] | None:
    """A readable range of observed samples, not a forecast or confidence interval."""
    if len(durations) < 2:
        return None
    shortest, longest = min(durations), max(durations)
    if max(1, round(shortest)) == max(1, round(longest)):
        return None
    # Outward rounding keeps long-task estimates readable without narrowing history.
    step = 60 if shortest >= 120 else 1
    return max(1, math.floor(shortest / step) * step), math.ceil(longest / step) * step


def measured_durations(outputs_dir: Path, profile: str, scope: str, live: Iterable[Mapping]) -> list[float]:
    """Recent real runs for this scope; archived successes do not restore the job."""
    base = outputs_dir.resolve()
    samples: dict[str, tuple[float, float]] = {}
    try:
        candidates = list(base.iterdir())
    except OSError:
        candidates = []
    for directory in candidates:
        if not directory.name.startswith("report_"):
            continue
        try:
            path = manifest_path(directory)
            if directory.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_MANIFEST:
                continue
            manifest = read_manifest(directory)
            if not manifest or manifest.get("mock") is not False or manifest.get("profile") != profile:
                continue
            run = manifest.get("job_id")
            sample = _measured(manifest.get("timing"), scope)
            files = manifest.get("files")
            if (not isinstance(run, str) or not _RUN_ID.fullmatch(run) or sample is None
                    or not isinstance(files, dict) or not _has_file(directory, files.values())):
                continue
            if run not in samples or samples[run] < sample:
                samples[run] = sample
        except (OSError, ValueError, RuntimeError):
            continue
    for job in live:
        run = job.get("id")
        sample = _measured(job.get("timing"), scope)
        if (not isinstance(run, str) or not _RUN_ID.fullmatch(run) or sample is None or run in samples
                or job.get("profile") != profile or job.get("status") != "done" or job.get("mock") is not False):
            continue
        for output in job.get("outputs") or []:
            if not isinstance(output, dict) or not isinstance(output.get("path"), str):
                continue
            path = Path(output["path"])
            if not path.is_relative_to(base):
                continue
            rel = path.relative_to(base)
            if (len(rel.parts) >= 3 and rel.parts[0].startswith("report_")
                    and _has_file(base / rel.parts[0], [str(Path(*rel.parts[1:]))])):
                samples[run] = sample
                break
    return [duration for _, duration in sorted(samples.values(), reverse=True)[:5]]
