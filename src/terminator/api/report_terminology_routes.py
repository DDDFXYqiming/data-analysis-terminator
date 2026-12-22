"""A model-free recheck of one already-published, source-bound chapter paragraph."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from terminator.analysis.metrics._query_plan import build_metric_definitions
from terminator.analysis.metrics.standalone import terminology_check as checker
from terminator.analysis.terminology_scope import allowed_fields, bind_scope, current_counter
from terminator.api.archive_selection import select_archive
from terminator.api.operations import target_for
from terminator.api.profile_sources import verify_saved_source
from terminator.config.profile import ProfileError, read_profile
from terminator.data.es_client import create_es_client
from terminator.data.source import local
from terminator.report_history import read_manifest
from terminator.report_terminology import COUNT_KEYS, public_counts, read

_TEXT = Literal["markdown", "html", "docx"]
_HEX = r"^[0-9a-f]{64}$"


class TerminologyAudit(BaseModel):
    candidate_total: int
    truncated_terms: int
    tag_checked: int
    raw_checked: int
    skipped_terms: int
    query_errors: int
    no_match_terms: int
    checked_terms: int
    manual_review: bool
    available: bool


class ChapterTerminology(BaseModel):
    metric: str
    chapter: str
    audit: TerminologyAudit
    canRecheck: bool


class TerminologyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    metric: str = Field(min_length=1, max_length=140)
    max_terms: int = Field(default=20, ge=1, le=20)
    max_raw: int = Field(default=20, ge=0, le=20)


def _states(raw):
    if not isinstance(raw, list) or len(raw) > 512:
        raise ValueError("旧段落候选不可核对")
    result = {}
    for item in raw:
        if (not isinstance(item, list) or len(item) != 2 or not isinstance(term := item[0], str)
                or not re.fullmatch(r"[\u4e00-\u9fff]{1,24}", term) or term in result
                or item[1] not in {"tag_hit", "raw_hit", "no_match", "truncated", "budget", "error"}):
            raise ValueError("旧段落候选不可核对")
        result[term] = item[1]
    return result


def router(profiles: Path, outputs: Path):
    api = APIRouter(prefix="/api/profiles/{profile}/report-terminology")

    def resolve(profile, archive, kind, filename, version):
        target = target_for(profiles, profile)
        match, artifact = select_archive(outputs, profile, archive, kind, filename)
        if match.version != version:
            raise HTTPException(409, "旧段落所属成品已变化，请重新打开")
        root = outputs.resolve() / archive
        manifest = read_manifest(root)
        if not manifest or manifest.get("mock") is not False:
            return target, {}
        try:
            cfg = read_profile(str(target))
            verify_saved_source(cfg["data"])
            if not manifest.get("job_id"):
                return target, {}
            return target, read(target, manifest["job_id"], root, artifact)
        except FileNotFoundError:
            return target, {}
        except (OSError, ValueError, TypeError, KeyError, ProfileError):
            raise HTTPException(409, "没有可核对的术语回执；旧成品不变") from None

    def public(metric, item, override=None):
        report = item["audit"] if override is None else override
        if any(type(report[key]) is not int or report[key] < 0 for key in COUNT_KEYS):
            raise ValueError("异常回执")
        return ChapterTerminology(metric=metric, chapter=item["chapter"], audit=report,
                                  canRecheck=bool(item.get("source") and report["manual_review"]
                                                  and (report["truncated_terms"] or report["skipped_terms"]
                                                       or report["query_errors"])))

    @api.get("")
    def list_checks(profile: str, archive: str, kind: _TEXT, filename: str, response: Response,
                    version: str = Query(pattern=_HEX)) -> list[ChapterTerminology]:
        response.headers["Cache-Control"] = "no-store"
        _, rows = resolve(profile, archive, kind, filename, version)
        try:
            return [public(mid, item) for mid, item in rows.items()]
        except (ValueError, TypeError, KeyError):
            raise HTTPException(409, "术语回执不可读；旧成品不变") from None

    @api.post("")
    def recheck(profile: str, archive: str, kind: _TEXT, filename: str, payload: TerminologyRequest,
                response: Response, version: str = Query(pattern=_HEX)) -> ChapterTerminology:
        response.headers["Cache-Control"] = "no-store"
        target, rows = resolve(profile, archive, kind, filename, version)
        item = rows.get(payload.metric)
        if not item or not item.get("source"):
            raise HTTPException(409, "无法证明旧段落的来源版本，不能补核；旧成品不变")
        try:
            cfg = read_profile(str(target))
            data = cfg["data"]
            definition = build_metric_definitions(cfg["metrics"]["metrics"]).get(payload.metric)
            if definition is None or definition.module != "chapter_summary" or local(data):
                raise ValueError("不再使用原分析来源")
            from terminator.config.settings import get_settings

            settings = get_settings()
            scope = bind_scope({"data_profile": data, "es_index": data.get("es_index") or settings.es_index,
                                "start_date": item["start"], "end_date": item["end"]}, definition)
            if scope.stamp != item["scope"] or not re.fullmatch(_HEX, item["paragraph"]):
                raise ValueError("分析或取数依据已变化")
            field, tags = allowed_fields(definition, data, checker.DEFAULT_TAG_FIELDS)
            states = _states(item["states"])
            if checker.counts(states)["candidate_total"] != item["audit"]["candidate_total"]:
                raise ValueError("原候选不可核对")
            with create_es_client(settings) as es, current_counter(es, scope, expected=item["source"]) as (counter, _):
                updated = checker.audit_candidates(states, counter, scope.index, field=field, tag_fields=tags,
                                                   max_terms=payload.max_terms, max_raw=payload.max_raw, previous=states)
            if cfg != read_profile(str(target)) or select_archive(outputs, profile, archive, kind, filename)[0].version != version:
                raise ValueError("检查期间成品或方案已变化")
            return public(payload.metric, item, public_counts(checker.counts(updated)))
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(409, "旧段落、当前已授权范围或数据版本未能核对，未沿用结果；旧成品不变") from None

    return api
