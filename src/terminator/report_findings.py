"""Public completion facts for model-written findings actually rendered in an ordinary report."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from typing_extensions import TypedDict

FindingReason = Literal["insufficient_data", "prompt_missing", "model_missing", "model_unavailable", "model_empty"]
_REASONS = {"insufficient_data", "prompt_missing", "model_missing", "model_unavailable", "model_empty"}


class FindingGap(TypedDict):
    sectionId: str
    sectionTitle: str
    metric: str
    reason: FindingReason


class FindingReview(TypedDict):
    expected: int
    missing: list[FindingGap]


_ACTIVE: ContextVar[dict | None] = ContextVar("formal_report_findings", default=None)


@contextmanager
def capture(observed: dict[tuple[str, str], FindingGap | None]):
    token = _ACTIVE.set(observed)
    try:
        yield observed
    finally:
        _ACTIVE.reset(token)


def note(section, metric: str, result: dict) -> None:
    observed = _ACTIVE.get()
    status = result.get("_finding_status")
    if observed is None or not metric or not section or status not in (*_REASONS, "complete"):
        return
    section_id = str(section.id)[:140]
    key = (section_id, metric[:140])
    if status == "complete":
        observed.setdefault(key, None)
    else:
        observed[key] = dict(sectionId=section_id, sectionTitle=str(section.title)[:240],
                             metric=key[1], reason=status)


def summarize(observed: dict) -> FindingReview | None:
    if not observed:
        return None
    missing = [item for item in observed.values() if item is not None]
    return {"expected": len(observed), "missing": missing}


def recorded_review(manifest: dict) -> FindingReview | None:
    """Older, mock and malformed archives cannot prove that findings were complete."""
    review = manifest.get("finding_review")
    if manifest.get("mock") is not False or not isinstance(review, dict):
        return None
    expected, missing = review.get("expected"), review.get("missing")
    if type(expected) is not int or expected < 1 or not isinstance(missing, list) or len(missing) > expected:
        return None
    fields = ("sectionId", "sectionTitle", "metric", "reason")
    entries: list[FindingGap] = []
    seen = set()
    for item in missing:
        if not isinstance(item, dict) or not all(isinstance(item.get(field), str) for field in fields):
            return None
        key = (item["sectionId"], item["metric"])
        if not all(key) or key in seen or item["reason"] not in _REASONS:
            return None
        seen.add(key)
        entries.append(dict(sectionId=key[0][:140], sectionTitle=item["sectionTitle"][:240],
                            metric=key[1][:140], reason=item["reason"]))
    return {"expected": expected, "missing": entries}
