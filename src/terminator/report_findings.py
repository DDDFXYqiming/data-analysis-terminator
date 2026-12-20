"""Public completion facts for model-written findings actually rendered in an ordinary report."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from typing_extensions import NotRequired, TypedDict

FindingReason = Literal["insufficient_data", "prompt_missing", "model_missing", "model_unavailable", "model_empty"]
_REASONS = {"insufficient_data", "prompt_missing", "model_missing", "model_unavailable", "model_empty"}


class FindingGap(TypedDict):
    sectionId: str
    sectionTitle: str
    metric: str
    reason: FindingReason


CheckKind = Literal["invalid_reference", "missing_data", "manual_review"]
_CHECK_KINDS = ("invalid_reference", "missing_data", "manual_review")


class FindingCheck(TypedDict):
    sectionId: str
    sectionTitle: str
    block: str
    metric: str
    reference: str
    kind: CheckKind
    reason: str


class ArtifactCheck(TypedDict):
    sectionId: str
    sectionTitle: str
    table: str
    kind: NotRequired[Literal["chart", "overview", "prose"]]
    sheet: str
    format: Literal["binding", "markdown", "html", "docx", "xlsx"]
    file: str
    status: Literal["verified", "mismatch", "manual"]
    rows: int
    reason: str


class FindingReview(TypedDict):
    expected: int
    missing: list[FindingGap]
    checks: NotRequired[list[FindingCheck]]
    artifactChecks: NotRequired[list[ArtifactCheck]]


_ACTIVE: ContextVar[dict | None] = ContextVar("formal_report_findings", default=None)
_CHECKS: ContextVar[dict | None] = ContextVar("formal_report_finding_checks", default=None)


@contextmanager
def capture(observed: dict[tuple[str, str], FindingGap | None], checks: dict | None = None):
    token = _ACTIVE.set(observed)
    checks_token = _CHECKS.set(checks)
    try:
        yield observed
    finally:
        _CHECKS.reset(checks_token)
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


def note_check(section, block: str, metric: str, *, kind: CheckKind, reason: str, reference: str = "") -> bool:
    checks = _CHECKS.get()
    if checks is None or not section or kind not in _CHECK_KINDS:
        return False
    location = str(section.id)[:140]
    key = (location, block[:140], metric[:140], reference[:140], kind)
    checks[key] = dict(sectionId=location, sectionTitle=str(section.title)[:240], block=key[1], metric=key[2],
                       reference=key[3], kind=kind, reason=reason[:240])
    return True


def summarize(observed: dict, checks: dict | None = None,
              artifact_checks: list[ArtifactCheck] | None = None) -> FindingReview | None:
    if not observed and not checks and not artifact_checks:
        return None
    missing = [item for item in observed.values() if item is not None]
    review: FindingReview = {"expected": len(observed), "missing": missing}
    if checks:
        review["checks"] = list(checks.values())
    if artifact_checks:
        review["artifactChecks"] = artifact_checks
    return review


def recorded_review(manifest: dict) -> FindingReview | None:
    """Older, mock and malformed archives cannot prove that findings were complete."""
    review = manifest.get("finding_review")
    if manifest.get("mock") is not False or not isinstance(review, dict):
        return None
    expected, missing = review.get("expected"), review.get("missing")
    if type(expected) is not int or expected < 0 or not isinstance(missing, list) or len(missing) > expected:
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
    review: FindingReview = {"expected": expected, "missing": entries}
    checks = manifest["finding_review"].get("checks")
    check_fields = ("sectionId", "sectionTitle", "block", "metric", "reference", "kind", "reason")
    if checks is not None:
        if not isinstance(checks, list):
            return None
        normalized = []
        for item in checks:
            if not isinstance(item, dict) or any(not isinstance(item.get(field), str) for field in check_fields):
                return None
            if item["kind"] not in _CHECK_KINDS or not item["sectionId"]:
                return None
            limits = (140, 240, 140, 140, 140, 40, 240)
            normalized.append({field: item[field][:limit] for field, limit in zip(check_fields, limits, strict=True)})
        review["checks"] = normalized
    artifact_checks = manifest["finding_review"].get("artifactChecks")
    if artifact_checks is not None:
        if not isinstance(artifact_checks, list):
            return None
        artifacts = []
        artifact_fields = ("sectionId", "sectionTitle", "table", "sheet", "format", "file", "status", "reason")
        limits = (140, 240, 140, 140, 16, 200, 16, 240)
        for item in artifact_checks:
            if not isinstance(item, dict) or any(not isinstance(item.get(field), str) for field in artifact_fields):
                return None
            if (item["format"] not in ("binding", "markdown", "html", "docx", "xlsx")
                    or item["status"] not in ("verified", "mismatch", "manual")
                    or type(item.get("rows")) is not int or not 0 <= item["rows"] <= 5000):
                return None
            if "kind" in item and item["kind"] not in ("chart", "overview", "prose"):
                return None
            entry = {**{field: item[field][:limit] for field, limit in zip(artifact_fields, limits, strict=True)},
                     "rows": item["rows"]}
            if "kind" in item:
                entry["kind"] = item["kind"]
            artifacts.append(entry)
        review["artifactChecks"] = artifacts
    return review if expected or review.get("checks") or review.get("artifactChecks") else None
