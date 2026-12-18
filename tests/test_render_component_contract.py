from __future__ import annotations

from terminator.config.profile import load_render_runtime
from terminator.render.components import COMPONENT_REGISTRY, render_component

EXPECTED_COMPONENTS = [
    "chapter_nav",
    "metric_cards",
    "data_table",
    "echarts_bar",
    "echarts_pie",
    "narrative_block",
]


class TestComponentRegistry:

    def test_all_components_registered(self):
        for comp_type in EXPECTED_COMPONENTS:
            assert comp_type in COMPONENT_REGISTRY, f"Component {comp_type} not registered"

    def test_metric_card_keeps_zero_and_label(self):
        html = render_component("metric_cards", {"metrics": [{"label": "未归还", "value": 0}]})
        assert "未归还" in html and ">0<" in html

    def test_unknown_component_returns_comment(self):
        html = render_component("unknown_type", {})
        assert "Unknown component" in html

    def test_profile_components_in_registry(self):
        runtime = load_render_runtime()
        for comp in runtime.components:
            assert comp.type in COMPONENT_REGISTRY, f"Profile declares component {comp.type} not in registry"

