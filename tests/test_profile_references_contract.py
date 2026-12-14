from __future__ import annotations

from pathlib import Path

from terminator.config.profile import (
    load_narrative_spec,
    load_profile,
    load_render_runtime,
    load_report_spec,
)
from terminator.render.markdown import _import_renderers

PROFILES_DIR = Path(__file__).resolve().parents[1] / "profiles"
REQUIRED_PROFILES = {
    "mock_cafe",
    "mock_compat193",
    "mock_e2e_340",
    "mock_e2e_342",
    "mock_e2e_funnel",
    "mock_e2e_newmods",
    "mock_gameops",
    "mock_library",
}
ALL_PROFILES = sorted(p.name for p in PROFILES_DIR.iterdir() if p.is_dir() and p.name in REQUIRED_PROFILES)


def _check_profile(profile_name: str) -> list[str]:
    profile_path = str(PROFILES_DIR / profile_name)
    issues: list[str] = []
    spec = load_report_spec(profile_path)
    profile = load_profile(profile_path)
    renderers = set(_import_renderers().keys())
    metrics_ids = {m["id"] for m in (profile.get("metrics") or {}).get("metrics", [])}
    section_ids = {s.id for ch in spec.chapters for s in ch.sections}

    for ch in spec.chapters:
        for section in ch.sections:
            for mid in section.metrics:
                if mid not in metrics_ids:
                    issues.append(f"{profile_name}: section {section.id} 引用未定义 metric {mid}")
            if section.renderer not in renderers:
                issues.append(f"{profile_name}: section {section.id} renderer {section.renderer} 未注册")

    runtime = load_render_runtime(profile_path)
    for page, links in runtime.html_nav.items():
        for link in links:
            if link.href not in section_ids:
                issues.append(f"{profile_name}: html_nav {page}.{link.href} 不在 section ids")

    narrative = load_narrative_spec(profile_path)
    chapter_ids = {c.id for c in spec.chapters}
    for ch_id in narrative.chapters:
        if ch_id not in chapter_ids:
            issues.append(f"{profile_name}: narrative chapter {ch_id} 不在 report chapters")
    return issues


def test_all_profiles_loadable():
    missing = REQUIRED_PROFILES - set(ALL_PROFILES)
    assert not missing, f"这些必备档案不见了：{sorted(missing)}"

    broken: list[str] = []
    for name in ALL_PROFILES:
        try:
            load_profile(str(PROFILES_DIR / name))
        except Exception as exc:  # noqa: BLE001
            broken.append(f"{name}: {exc}")
    assert broken == [], "这些档案加载失败：\n" + "\n".join(broken)


def test_active_profiles_references_consistent():
    for name in ALL_PROFILES:
        assert _check_profile(name) == [], f"{name}: {_check_profile(name)}"


def test_missing_navigation_targets_are_reported(tmp_path):
    import shutil
    import yaml

    sample = tmp_path / "navigation"
    shutil.copytree(PROFILES_DIR / "mock_library", sample)
    path = sample / "render.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["html_nav"] = {"main": [{"href": f"missing_{i}"} for i in range(5)]}
    path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    issues = _check_profile(str(sample))
    assert len(issues) == 5
    assert all("html_nav main.missing_" in issue for issue in issues)
