from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from terminator.config.fact_references import OVERVIEW_REF, finding_metric_ids, metric_ids, prose_metric_ids
from terminator.config.heading_numbering import (
    chapter_prefix, heading_text, legacy_titles, section_prefix,
)
from terminator.config.schema import (
    ChapterSpec,
    MetricRequirements,
    NarrativeDefinition,
    NarrativeSpec,
    NavLink,
    OutputSpec,
    RenderComponentSpec,
    RenderRuntime,
    ReportSpec,
    SectionSpec,
)


class ProfileError(Exception):
    pass


def _resolve_profile_path(profile_path: str | None = None) -> Path:
    if profile_path:
        p = Path(profile_path)
    elif env := os.environ.get("REPORT_PROFILE"):
        p = Path(env)
    else:
        p = Path(__file__).parent.parent.parent.parent / "profiles" / "mock_library"
        if not p.exists():
            p = Path(__file__).resolve().parents[1] / "profiles" / "mock_story_rail"

    if not p.exists():
        raise ProfileError(f"Profile directory not found: {p}")
    return p.resolve()


def _find_config_file(profile_dir: Path, part_name: str) -> Path | None:
    for ext in (".yaml", ".yml", ".json"):
        candidate = profile_dir / f"{part_name}{ext}"
        if candidate.exists():
            return candidate
    return None


_SAFE_LOADER = getattr(yaml, "CSafeLoader", None)


def _load_config_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix not in (".yaml", ".yml"):
        return json.loads(text)
    if _SAFE_LOADER is not None:
        try:
            return yaml.load(text, Loader=_SAFE_LOADER) or {}
        except yaml.YAMLError:
            pass
    return yaml.safe_load(text) or {}


@lru_cache(maxsize=8)
def load_profile(profile_path: str | None = None) -> dict[str, Any]:
    return read_profile(profile_path)


def read_profile_listing(profile_path: str) -> dict[str, Any]:
    """只读列表需要的字段，不解析指标、排版和正文配置。"""
    profile_dir = _resolve_profile_path(profile_path)
    required = {}
    for part_name in ("data", "metrics", "report"):
        config_file = _find_config_file(profile_dir, part_name)
        if config_file is None:
            raise ProfileError(f"Missing required profile part: {part_name}.json")
        required[part_name] = config_file
    report = _load_config_file(required["report"])
    if not isinstance(report, dict):
        raise ProfileError("report 配置必须是对象")
    title = str(report.get("title") or "").replace("{report_period}", "").strip()
    if title:
        return {"report": {"title": title}}
    data = _load_config_file(required["data"])
    if not isinstance(data, dict):
        raise ProfileError("data 配置必须是对象")
    return {"report": {"title": ""}, "data": {"es_index": data.get("es_index") or ""}}


def read_profile(profile_path: str | None = None) -> dict[str, Any]:
    """Read current profile files without invalidating shared caches."""
    profile_dir = _resolve_profile_path(profile_path)
    result: dict[str, Any] = {"_dir": profile_dir}

    for part_name in ("data", "metrics", "report", "render", "narrative"):
        config_file = _find_config_file(profile_dir, part_name)
        if config_file:
            result[part_name] = _load_config_file(config_file)

    for required in ("data", "metrics", "report"):
        if required not in result:
            raise ProfileError(f"Missing required profile part: {required}.json")

    if "corrections" in result.get("metrics", {}):
        result["data"]["_corrections"] = result["metrics"]["corrections"]

    return result


def data_profile(profile_path: str | None = None) -> dict[str, Any]:
    return load_profile(profile_path).get("data", {})


def metrics_profile(profile_path: str | None = None) -> dict[str, Any]:
    return load_profile(profile_path).get("metrics", {})


def render_profile(profile_path: str | None = None) -> dict[str, Any]:
    return load_profile(profile_path).get("render", {})


def narrative_profile(profile_path: str | None = None) -> dict[str, Any]:
    return load_profile(profile_path).get("narrative", {})


def section_renderer(section: dict, template: dict | None) -> str:
    renderer = section.get("renderer", "placeholder")
    if renderer in ("section_overview", "daily_overview") and isinstance(template, dict):
        blocks = template.get("blocks")
        if isinstance(blocks, list) and any(
            isinstance(block, dict) and block.get("metric") and block["metric"] in (section.get("metrics") or [])
            for block in blocks
        ):
            return "table_section"
    return renderer


@lru_cache(maxsize=8)
def load_report_spec(profile_path: str | None = None) -> ReportSpec:
    return report_spec_from_profile(load_profile(profile_path))


def report_spec_from_profile(profile: dict[str, Any]) -> ReportSpec:
    report_config = profile.get("report", {})
    templates = (profile.get("render") or {}).get("content_templates") or {}
    bodies = templates.get("sections") or {}

    raw_chapters = report_config.get("chapters", [])
    titles = legacy_titles(raw_chapters, report_config.get("heading_titles"))
    chapters = []
    position = 0
    for ch in raw_chapters:
        # Zero or an omitted number keeps this chapter unnumbered (e.g. 摘要).
        numbered = ch.get("number", 0) > 0
        if numbered:
            position += 1
        number = position if numbered else 0
        raw_chapter = ch.get("title", "")
        chapter_heading = titles.get((ch["id"],), raw_chapter)
        chapter_legacy = raw_chapter if chapter_heading != raw_chapter else None
        sections = []
        for index, sec in enumerate(ch.get("sections", []), 1):
            raw_section = sec.get("title", "")
            section_heading = titles.get((ch["id"], sec["id"]), raw_section)
            section_legacy = raw_section if section_heading != raw_section else None
            sections.append(
                SectionSpec(
                    id=sec["id"],
                    title=heading_text(section_prefix(number, index), section_heading),
                    renderer=section_renderer(sec, bodies.get(sec["id"])),
                    metrics=tuple(sec.get("metrics", [])),
                    heading_title=section_heading,
                    legacy_title=section_legacy,
                )
            )
        chapters.append(
            ChapterSpec(
                id=ch["id"],
                number=number,
                title=heading_text(chapter_prefix(number), chapter_heading),
                sections=tuple(sections),
                heading_title=chapter_heading,
                legacy_title=chapter_legacy,
            )
        )

    outputs = report_config.get("outputs", {})
    markdown_outputs = []
    for out in outputs.get("markdown", []):
        markdown_outputs.append(
            OutputSpec(
                target="markdown",
                filename=out["filename"],
                key=out.get("key", ""),
                chapter_id=out.get("chapter"),
            )
        )

    html_outputs = []
    for out in outputs.get("html", []):
        html_outputs.append(
            OutputSpec(
                target="html",
                filename=out["filename"],
                key=out.get("key", ""),
                chapter_id=out.get("chapter"),
            )
        )

    docx_outputs = []
    for out in outputs.get("docx", []):
        docx_outputs.append(
            OutputSpec(
                target="docx",
                filename=out["filename"],
                key=out.get("key", ""),
                chapter_id=out.get("chapter"),
            )
        )

    return ReportSpec(
        id=profile.get("_dir", Path(".")).name,
        chapters=tuple(chapters),
        markdown_outputs=tuple(markdown_outputs),
        html_outputs=tuple(html_outputs),
        docx_outputs=tuple(docx_outputs),
    )


def overview_metric_ids(text: object) -> tuple[str, ...]:
    return metric_ids(text, OVERVIEW_REF)


def _body_reference_metrics(section):
    legacy = section.get("findings")
    if isinstance(legacy, dict):
        yield from finding_metric_ids(legacy)
    for block in section.get("blocks") or []:
        if isinstance(block, dict):
            yield from finding_metric_ids({"type": "table", **block})
            yield from prose_metric_ids(block)


def _province_metric_ids(section):
    for block in section.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "row":
            yield from _province_metric_ids(block)
        config = block.get("province_column")
        if block.get("type") == "table" and isinstance(config, dict) and isinstance(config.get("metric"), str):
            yield config["metric"]


@lru_cache(maxsize=8)
def load_metric_requirements(profile_path: str | None = None) -> MetricRequirements:
    return metric_requirements_from_profile(load_profile(profile_path))


def metric_requirements_from_profile(profile: dict[str, Any], *, include_reconciliation=True) -> MetricRequirements:
    render = profile.get("render") or {}
    templates = render.get("content_templates") or {}
    chapter_summaries = templates.get("chapter_summaries") or {}
    sections = templates.get("sections") or {}
    overviews = templates.get("chapter_overviews") or {}
    known = {metric["id"] for metric in (profile.get("metrics") or {}).get("metrics", ()) if metric.get("id")}
    by_chapter = {}
    for chapter in profile["report"].get("chapters", []):
        chapter_id = chapter["id"]
        entries = chapter.get("sections", [])
        by_chapter[chapter_id] = tuple(dict.fromkeys(
            [mid for section in entries for mid in section.get("metrics", [])]
            + [mid for section in entries for mid in _province_metric_ids(sections.get(section["id"]) or {})]
            + [mid for section in entries for mid in _body_reference_metrics(sections.get(section["id"]) or {}) if mid in known]
            + [item["metric"] for item in chapter_summaries.get(chapter_id, ()) if item.get("metric")]
            + [mid for mid in overview_metric_ids(overviews.get(chapter_id)) if mid in known]
        ))
    render_ledgers = render.get("ledgers") or {}
    ledger_ids = [ledger["metric"] for ledger in render_ledgers.values()]
    if include_reconciliation:
        from terminator.render.ledger_reconciliation import control_metric_ids, definitions_of

        for mid in control_metric_ids(render, definitions_of(profile)):
            if mid not in ledger_ids:
                ledger_ids.append(mid)
    return MetricRequirements(
        by_chapter=by_chapter,
        report=tuple(profile["report"].get("metrics") or ()),
        narrative=tuple((profile.get("narrative") or {}).get("metrics") or ()),
        ledger=tuple(ledger_ids),
    )


@lru_cache(maxsize=8)
def load_render_runtime(profile_path: str | None = None) -> RenderRuntime:
    profile = load_profile(profile_path)
    render_config = profile.get("render", {})

    components = []
    for comp in render_config.get("components", []):
        components.append(
            RenderComponentSpec(
                type=comp["type"],
                bind=comp.get("bind", ""),
                targets=tuple(comp.get("targets", [])),
            )
        )

    html_nav = {}
    for page, links in render_config.get("html_nav", {}).items():
        html_nav[page] = tuple(NavLink(href=link["href"], label=link.get("label", "")) for link in links)

    return RenderRuntime(
        id=render_config.get("theme", {}).get("name", "default"),
        theme=render_config.get("theme", {}),
        components=tuple(components),
        html_nav=html_nav,
        content_templates={**(render_config.get("content_templates") or {}),
                           **({"_number_display":render_config["number_display"]} if render_config.get("number_display") else {})},
    )


@lru_cache(maxsize=8)
def load_narrative_spec(profile_path: str | None = None) -> NarrativeSpec:
    profile = load_profile(profile_path)
    narrative_config = profile.get("narrative", {})

    if not narrative_config:
        return NarrativeSpec()

    chapters = {}
    for ch_id, ch_config in narrative_config.get("chapters", {}).items():
        chapters[ch_id] = NarrativeDefinition(
            id=ch_id,
            prompt_path=ch_config.get("prompt_path", ""),
            fields=tuple(ch_config.get("fields", [])),
            fallback_path=ch_config.get("fallback_path"),
        )

    extras = []
    for _ch_id, ch_config in narrative_config.get("chapters", {}).items():
        for extra in ch_config.get("extra_narratives", []):
            extras.append(
                NarrativeDefinition(
                    id=extra["id"],
                    prompt_path=extra.get("prompt_path", ""),
                    fields=tuple(extra.get("fields", [])),
                    fallback_path=extra.get("fallback_path"),
                    for_each=extra.get("for_each"),
                    is_extra=True,
                )
            )

    age_buckets = tuple(narrative_config.get("age_buckets", []))

    return NarrativeSpec(
        common_rules_path=narrative_config.get("common_rules_path"),
        chapters=chapters,
        extras=tuple(extras),
        business_category_keywords=narrative_config.get("business_category_keywords", {}),
        age_buckets=age_buckets,
        llm=narrative_config.get("llm", {}),
    )


def clear_profile_caches(*, keep_preview_results: bool = False) -> None:
    for fn in (
        load_profile,
        load_report_spec,
        load_metric_requirements,
        load_render_runtime,
        load_narrative_spec,
    ):
        fn.cache_clear()

    if keep_preview_results:
        return
    try:
        from terminator.api import preview_cache

        preview_cache.clear()
    except Exception:
        pass


def validate_profile(profile_path: str | None = None) -> list[str]:
    errors = []
    try:
        profile = load_profile(profile_path)
    except ProfileError as e:
        return [str(e)]

    data = profile.get("data", {})
    metrics = profile.get("metrics", {})
    report = profile.get("report", {})

    if not data.get("required_fields"):
        errors.append("data.json: missing required_fields")
    if not data.get("field_aliases"):
        errors.append("data.json: missing field_aliases")

    metric_ids: set[str] = set()
    for m in metrics.get("metrics", []):
        mid = m.get("id")
        if not mid:
            errors.append(f"metrics: metric missing id: {m}")
        elif mid in metric_ids:
            errors.append(f"metrics: duplicate metric {mid}")
        else:
            metric_ids.add(mid)
        if "module" not in m:
            errors.append(f"metrics: metric {mid} missing module")

    if not report.get("outputs", {}).get("markdown"):
        errors.append("report.json: missing outputs.markdown")

    try:
        required = load_metric_requirements(profile_path)
    except KeyError as exc:
        errors.append(f"metric consumer is missing {exc}")
    else:
        for mid in required.ids:
            if mid not in metric_ids:
                errors.append(f"metric consumer references unknown metric {mid}")

    return errors

