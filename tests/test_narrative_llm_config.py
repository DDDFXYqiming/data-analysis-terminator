from __future__ import annotations

from terminator.narrative.builder import DefaultNarrativeEngine


def test_build_payload_variants():
    engine = DefaultNarrativeEngine()
    assert engine._build_payload_variants(2) == [{"enable_thinking": False}, {}]
    assert engine._build_payload_variants(1) == [{"enable_thinking": False}]
    assert engine._build_payload_variants(0) == [{}]


def test_render_retries_until_success(tmp_path):
    prompt = tmp_path / "p.md"
    prompt.write_text("请总结：{total} 条", encoding="utf-8")

    class FlakyLLM:
        def __init__(self):
            self.calls = 0

        def chat(self, prompt_text, chat_template_kwargs=None):
            self.calls += 1
            if self.calls < 3:
                raise RuntimeError("transient")
            return "ok response text"

    engine = DefaultNarrativeEngine()
    llm = FlakyLLM()
    result = engine.render(
        prompt,
        {"total": "5"},
        llm,
        fallback_path=None,
        llm_config={"max_attempts": 3, "retry_payload_variants": 2},
    )
    assert result == "ok response text"
    assert llm.calls == 3


def test_render_fallback_after_all_attempts(tmp_path):
    prompt = tmp_path / "p.md"
    prompt.write_text("hello", encoding="utf-8")
    fallback = tmp_path / "f.md"
    fallback.write_text("fallback text", encoding="utf-8")

    class BadLLM:
        def chat(self, prompt_text, chat_template_kwargs=None):
            raise RuntimeError("always fail")

    engine = DefaultNarrativeEngine()
    result = engine.render(
        prompt,
        {},
        BadLLM(),
        fallback_path=fallback,
        llm_config={"max_attempts": 2, "retry_payload_variants": 1},
    )
    assert result == "fallback text"


def test_validator_module_loaded_and_applied(tmp_path):
    prompt = tmp_path / "p.md"
    prompt.write_text("hello", encoding="utf-8")
    validator = tmp_path / "validator.py"
    validator.write_text(
        "def validate(text: str):\n    return False  # 永远拒绝，触发 fallback\n",
        encoding="utf-8",
    )

    class LLM:
        def chat(self, prompt_text, chat_template_kwargs=None):
            return "some long enough text"

    engine = DefaultNarrativeEngine()
    module = engine._load_validator(validator)
    assert module is not None
    assert engine._validate("some long enough text", module) is False

    fallback = tmp_path / "f.md"
    fallback.write_text("fallback text", encoding="utf-8")
    result = engine.render(
        prompt,
        {},
        LLM(),
        fallback_path=fallback,
        llm_config={"max_attempts": 1, "retry_payload_variants": 1, "validator_path": str(validator)},
    )
    assert result == "fallback text"

