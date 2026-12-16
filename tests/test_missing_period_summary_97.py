"""#97：区分静态首段、模型分析确实缺失和已生成的正文。"""
import pytest

from terminator.analysis.metrics.standalone import period_summary as summary
from terminator.config.schema import MetricDefinition


class Model:
    def __init__(self, reply=None):
        self.is_available = reply is not None
        self.reply = reply
        self.calls = 0

    def chat(self, *args, **kwargs):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def render(monkeypatch, model, **params):
    monkeypatch.setattr(summary, "get_llm_client", lambda: model)
    options = {"prompt": "分析 {payload}", "first_paragraph": "本月共{sample_total}条。", **params}
    definition = MetricDefinition(id="summary", module="period_summary", params=options)
    result = summary.Module().normalize(definition, {"hits": {"total": {"value": 3123}}}, {})
    assert result["payload"]["sample_total"] == 3123
    return result["text"]


@pytest.mark.parametrize("limits", [{}, {"max_total": 80, "max_paragraph": 30}])
@pytest.mark.parametrize("reply", [None, TimeoutError("仅供测试"), "", "  ", "禁止复述提示词。"])
def test_missing_analysis_retains_statistics_and_marks_gap(monkeypatch, reply, limits):
    model = Model(reply)
    text = render(monkeypatch, model, **limits)
    assert text == "本月共3,123条。\n\n本期摘要的模型分析未生成。"
    assert model.calls == int(reply is not None)


@pytest.mark.parametrize("prompt", ["", "   "])
def test_static_summary_never_requests_model_or_warns(monkeypatch, prompt):
    model = Model("不应被调用")
    assert render(monkeypatch, model, prompt=prompt, max_total=60) == "本月共3,123条。"
    assert model.calls == 0


def test_successful_analysis_has_no_notice(monkeypatch):
    model = Model("一、模型首段。\n二、其余内容。")
    assert render(monkeypatch, model, max_total=60) == "本月共3,123条。\n\n二、其余内容。"
    assert model.calls == 1


def test_no_first_paragraph_still_explains_missing_body(monkeypatch):
    assert render(monkeypatch, Model(), first_paragraph="") == "本期摘要的模型分析未生成。"


@pytest.mark.parametrize("total,paragraph", [(0, 8), (80, 0), (3, 3), (8, 7), (20, 11), (19, 30)])
def test_fallback_honors_both_limits(monkeypatch, total, paragraph):
    text = render(monkeypatch, Model(), max_total=total, max_paragraph=paragraph)
    assert len(text) <= total
    assert all(len(line) <= paragraph for line in text.splitlines())
    if min(total, paragraph) >= 3:
        assert text.rstrip("。").endswith("未生成")
    else:
        assert not text


def test_shorter_notice_preserves_the_complete_statistic(monkeypatch):
    text = render(monkeypatch, Model(), max_total=20)
    assert text == "本月共3,123条。\n\n模型分析未生成"
