from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ValidationResult:

    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MetricDefinition:

    id: str
    module: str
    required_fields: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    inputs: dict[str, str] = field(default_factory=dict)

    def param(self, *names: str, default: Any = None) -> Any:
        for name in names:
            value = self.params.get(name)
            if value is not None and value != "":
                return value
        return default

    def text_param(self, *names: str, default: str = "") -> str:
        value = self.param(*names, default=default)
        return str(value) if value is not None else default

    def int_param(self, *names: str, default: int = 0) -> int:
        value = self.param(*names, default=default)
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def float_param(self, *names: str, default: float = 0.0) -> float:
        value = self.param(*names, default=default)
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def list_param(self, *names: str) -> list[Any]:
        value = self.param(*names, default=[])
        return list(value) if isinstance(value, (list, tuple)) else []

    def text_list_param(self, *names: str) -> list[str]:
        return [str(item) for item in self.list_param(*names)]

    def map_param(self, *names: str) -> dict[str, Any]:
        value = self.param(*names, default={})
        return dict(value) if isinstance(value, dict) else {}

    def flag(self, *names: str) -> bool:
        return bool(self.param(*names, default=False))


@dataclass(frozen=True)
class SectionSpec:

    id: str
    title: str
    renderer: str
    metrics: tuple[str, ...] = ()
    heading_title: str | None = None
    legacy_title: str | None = None


@dataclass(frozen=True)
class ChapterSpec:

    id: str
    number: int
    title: str
    sections: tuple[SectionSpec, ...] = ()
    heading_title: str | None = None
    legacy_title: str | None = None

    def section(self, section_id: str) -> SectionSpec | None:
        for s in self.sections:
            if s.id == section_id:
                return s
        return None


@dataclass(frozen=True)
class OutputSpec:

    target: str
    filename: str
    key: str
    chapter_id: str | None = None


@dataclass(frozen=True)
class ReportSpec:

    id: str
    chapters: tuple[ChapterSpec, ...] = ()
    markdown_outputs: tuple[OutputSpec, ...] = ()
    html_outputs: tuple[OutputSpec, ...] = ()
    docx_outputs: tuple[OutputSpec, ...] = ()

    def chapter(self, chapter_id: str) -> ChapterSpec | None:
        for c in self.chapters:
            if c.id == chapter_id:
                return c
        return None


@dataclass(frozen=True)
class NavLink:

    href: str
    label: str


@dataclass(frozen=True)
class MetricRequirements:
    by_chapter: dict[str, tuple[str, ...]]
    report: tuple[str, ...]
    narrative: tuple[str, ...]
    ledger: tuple[str, ...]

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            mid for ids in (*self.by_chapter.values(), self.report, self.narrative, self.ledger) for mid in ids
        ))

    @property
    def bindings(self) -> dict:
        return {
            "chapters": {chapter: sorted(set(ids)) for chapter, ids in self.by_chapter.items() if ids},
            "report": sorted(set(self.report)),
            "narrative": sorted(set(self.narrative)),
            "ledger": sorted(set(self.ledger)),
        }


@dataclass(frozen=True)
class RenderComponentSpec:

    type: str
    bind: str = ""
    targets: tuple[str, ...] = ()


@dataclass(frozen=True)
class RenderRuntime:

    id: str
    theme: dict[str, Any] = field(default_factory=dict)
    components: tuple[RenderComponentSpec, ...] = ()
    html_nav: dict[str, tuple[NavLink, ...]] = field(default_factory=dict)
    content_templates: dict[str, str] = field(default_factory=dict)

    def nav_links(self, target: str) -> list[NavLink]:
        return list(self.html_nav.get(target, []))

    def component(self, component_type: str) -> RenderComponentSpec | None:
        for c in self.components:
            if c.type == component_type:
                return c
        return None


@dataclass(frozen=True)
class NarrativeDefinition:

    id: str
    prompt_path: str
    fields: tuple[str, ...] = ()
    fallback_path: str | None = None
    for_each: str | None = None
    is_extra: bool = False


@dataclass(frozen=True)
class NarrativeSpec:

    common_rules_path: str | None = None
    chapters: dict[str, NarrativeDefinition] = field(default_factory=dict)
    extras: tuple[NarrativeDefinition, ...] = ()
    business_category_keywords: dict[str, list[str]] = field(default_factory=dict)
    age_buckets: tuple[dict[str, Any], ...] = ()
    llm: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProvinceData:

    name: str = ""
    total: int = 0
    monthly: dict[str, int] = field(default_factory=dict)
    l1_dist: dict[str, int] = field(default_factory=dict)
    l2_in_l1: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class AgeData:

    unknown: int = 0
    known: int = 0
    buckets: dict[str, int] = field(default_factory=dict)
    age40_plus: int = 0
    age40_plus_complaint: int = 0
    known_complaint: int = 0


@dataclass(frozen=True)
class MonthlyData:

    months: list[str] = field(default_factory=list)
    total: dict[str, int] = field(default_factory=dict)
    complaint: dict[str, int] = field(default_factory=dict)
    consult: dict[str, int] = field(default_factory=dict)
    angry: dict[str, int] = field(default_factory=dict)
    l1: dict[str, dict[str, int]] = field(default_factory=dict)
    l2: dict[str, dict[str, int]] = field(default_factory=dict)
    emotion: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class ImplicitData:

    by_l2: dict[str, dict[str, Any]] = field(default_factory=dict)
    samples: dict[str, list[dict]] = field(default_factory=dict)


@dataclass(frozen=True)
class DurationStats:

    mean_minutes: float = 0.0
    median_minutes: float = 0.0
    p95_minutes: float = 0.0
    max_minutes: float = 0.0
    over_24h: int = 0
    over_48h: int = 0


@dataclass
class ReportData:

    total: int = 0
    labeled_total: int = 0
    unlabeled_count: int = 0
    date_range: tuple[str, str] = ("", "")
    report_focus_month: str = ""

    l1_dist: dict[str, int] = field(default_factory=dict)
    l2_dist: dict[str, int] = field(default_factory=dict)
    l2_map: dict[str, list[dict]] = field(default_factory=dict)
    emotion_dist: dict[str, int] = field(default_factory=dict)
    service_type_dist: dict[str, int] = field(default_factory=dict)

    daily_counts: dict[str, int] = field(default_factory=dict)
    daily_negative_ratio: dict[str, float] = field(default_factory=dict)
    anomaly_dates: list[dict] = field(default_factory=list)
    daily_detail: list[dict] = field(default_factory=list)

    campaign_dist: dict[str, int] = field(default_factory=dict)
    l1_evidence: dict[str, list] = field(default_factory=dict)
    provinces: list[ProvinceData] = field(default_factory=list)
    paid_nonpaid: dict[str, dict] = field(default_factory=dict)
    biz_type_dist: dict[str, dict] = field(default_factory=dict)

    age: AgeData = field(default_factory=AgeData)
    gender_dist: dict[str, int] = field(default_factory=dict)

    implicit: ImplicitData = field(default_factory=ImplicitData)
    monthly: MonthlyData = field(default_factory=MonthlyData)
    refund_escalate: dict[str, int] = field(default_factory=dict)
    insight_dimension: dict[str, int] = field(default_factory=dict)
    duration: DurationStats = field(default_factory=DurationStats)

    warning_events: str = ""

    raw: dict[str, Any] = field(default_factory=dict)
    metric_results: dict[str, dict[str, Any]] = field(default_factory=dict)

