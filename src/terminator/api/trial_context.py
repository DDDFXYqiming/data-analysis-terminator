from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from yaml import YAMLError

from terminator.api.group_field import group_fields
from terminator.api.modules import PreviewPlan
from terminator.config.profile import ProfileError, read_profile
from terminator.config.settings import Settings
from terminator.logger import get_logger


@dataclass(frozen=True)
class Trial:
    profile: str
    conversation: str
    expires: float
    revision: str
    summary: dict[str, Any]


_trials: OrderedDict[str, Trial] = OrderedDict()
_lock = Lock()


def _revision(data: dict, metric: dict, settings: Settings) -> str:
    source = (settings.es_url, data.get("es_index") or settings.es_index, settings.es_user)
    contents = json.dumps([source, data, metric], sort_keys=True, default=str)
    return hashlib.sha256(contents.encode()).hexdigest()


def _matches_saved(metric: dict, saved: dict, data: dict) -> bool:
    if metric == saved:
        return True
    field = metric.get("field")
    if metric["module"] != "terms_distribution" or not isinstance(field, str):
        return False
    if metric != {**saved, "field": field}:
        return False
    try:
        return field in group_fields(data)
    except (ValueError, TypeError, AttributeError):
        return False


def record(
    profile: str, conversation: str, plan: PreviewPlan, result: dict,
    coverage: dict | None, settings: Settings,
) -> str | None:
    metric = plan.metrics[0]
    module = metric["module"]
    if module not in ("count_total", "terms_distribution") or plan.llm_ids or metric.get("inputs"):
        return None
    saved = plan.saved_target
    if not saved or result.get("id") != metric["id"] or not _matches_saved(metric, saved, plan.data):
        return None
    if result.get("mock") or result.get("derived") or "_error" in result:
        return None
    total = result.get("total")
    if type(total) is not int or total < 0:
        return None
    month = plan.data.get("target_month") if metric.get("scope") != "all" else None
    summary = {
        "metric": metric["id"], "module": module, "recordCount": total,
        "month": str(month) if month else None,
        "monthField": str(plan.data.get("month_field") or "data_month") if month else None,
    }
    if module == "terms_distribution":
        if not coverage or not isinstance(result.get("items"), list):
            return None
        items = result["items"]
        exact = coverage.get("error") == 0
        complete = exact and coverage.get("other") == 0
        summary.update(
            field=metric.get("field"), limit=int(metric.get("size", 50)),
            filtered=bool(metric.get("base_filter") or metric.get("exclude")),
            returned=len(items), complete=complete, countsExact=exact,
        )
        if items and exact:
            label = str(items[0]["key"])
            if len(label) <= 80:
                summary["firstReturned"] = {"key": label, "count": items[0]["count"]}
    token = secrets.token_urlsafe(24)
    with _lock:
        now = time.monotonic()
        while _trials and (len(_trials) >= 128 or next(iter(_trials.values())).expires <= now):
            _trials.popitem(last=False)
        _trials[token] = Trial(profile, conversation, now + 900, _revision(plan.data, saved, settings), summary)
    get_logger().info("Trial summary ready module=%s complete=%s", module, summary.get("complete"))
    return token


def _current(trial: Trial, root: Path, settings: Settings) -> bool:
    try:
        path = (root / trial.profile).resolve()
        if path.parent != root.resolve():
            return False
        config = read_profile(str(path))
        metrics = config["metrics"]["metrics"]
        target = next((m for m in metrics if m.get("id") == trial.summary["metric"]), None)
        return target is not None and trial.revision == _revision(config.get("data") or {}, target, settings)
    except (OSError, ProfileError, ValueError, KeyError, TypeError, AttributeError, YAMLError):
        return False


def resolve_with_receipt(
    profile: str | None, conversation: str, context: dict | None, root: Path, settings: Settings,
) -> tuple[dict, dict[str, str] | None]:
    clean = dict(context or {})
    clean.pop("trialSummary", None)
    token = clean.pop("trialId", None)
    if token is None or token == "":
        return clean, None
    if not isinstance(token, str):
        return clean, {"status": "not_attached", "reason": "invalid"}
    with _lock:
        trial = _trials.get(token)
    if not trial or trial.expires <= time.monotonic():
        clean["trialSummary"] = {"expired": True}
        get_logger().info("Chat rejected expired trial reference")
        return clean, {"status": "not_attached", "reason": "expired"}
    if (trial.profile != profile or trial.conversation != conversation
            or clean.get("blockMetric") != trial.summary["metric"]):
        clean["trialSummary"] = {"expired": True}
        get_logger().info("Chat rejected mismatched trial reference")
        return clean, {"status": "not_attached", "reason": "mismatch"}
    if not _current(trial, root, settings):
        clean["trialSummary"] = {"expired": True}
        get_logger().info("Chat rejected stale trial reference")
        return clean, {"status": "not_attached", "reason": "stale"}
    clean["trialSummary"] = trial.summary
    get_logger().info("Chat used current trial module=%s", trial.summary["module"])
    return clean, {"status": "attached"}


def resolve(
    profile: str | None, conversation: str, context: dict | None, root: Path, settings: Settings,
) -> dict:
    return resolve_with_receipt(profile, conversation, context, root, settings)[0]
