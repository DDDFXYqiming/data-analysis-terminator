from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from terminator.config.profile import load_narrative_spec, load_profile
from terminator.config.schema import ReportData
from terminator.logger import get_logger
from terminator.progress import ProgressCallback, emit

logger = get_logger()


@runtime_checkable
class NarrativeEngine(Protocol):

    def render(
        self,
        prompt_path: Path,
        fields: dict[str, str],
        llm: Any,
        fallback_path: Path | None = None,
        llm_config: dict[str, Any] | None = None,
    ) -> str:
        ...


class DefaultNarrativeEngine:

    def render(
        self,
        prompt_path: Path,
        fields: dict[str, str],
        llm: Any,
        fallback_path: Path | None = None,
        llm_config: dict[str, Any] | None = None,
    ) -> str:
        prompt_text = self._load_file(prompt_path)
        if not prompt_text:
            logger.warning(f"Empty prompt file: {prompt_path}")
            return self._load_fallback(fallback_path)

        for key, value in fields.items():
            prompt_text = prompt_text.replace(f"{{{key}}}", str(value))

        if llm is None:
            logger.info("LLM not available, using fallback")
            return self._load_fallback(fallback_path)

        cfg = llm_config or {}
        max_attempts = max(1, int(cfg.get("max_attempts", 3)))
        variants = self._build_payload_variants(int(cfg.get("retry_payload_variants", 2)))
        validator = self._load_validator(cfg.get("validator_path"))

        for attempt in range(max_attempts):
            for variant_idx, variant in enumerate(variants, start=1):
                try:
                    response = llm.chat(prompt_text, chat_template_kwargs=variant)
                    if self._validate(response, validator):
                        listener=cfg.get("_new_text")
                        if callable(listener):
                            listener()
                        return response
                    logger.warning(
                        f"LLM response failed validation (attempt {attempt + 1}, "
                        f"variant {variant_idx}/{len(variants)})"
                    )
                except Exception as e:
                    logger.error(f"LLM call failed (attempt {attempt + 1}, variant {variant_idx}): {e}")
        return self._load_fallback(fallback_path)

    @staticmethod
    def _build_payload_variants(count: int) -> list[dict[str, Any] | None]:
        variants: list[dict[str, Any] | None] = [{"enable_thinking": False}, {}]
        return variants[:count] if count > 0 else [{}]

    @staticmethod
    def _load_validator(validator_path: Any) -> Any:
        if not validator_path:
            return None
        path = Path(validator_path)
        if not path.exists():
            return None
        try:
            spec = importlib.util.spec_from_file_location(f"narrative_validator_{path.stem}", path)
            if spec is None or spec.loader is None:
                return None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except Exception as e:
            logger.error(f"Failed to load validator {path}: {e}")
            return None

    def _load_file(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8").strip()
        except Exception as e:
            logger.error(f"Failed to load {path}: {e}")
            return ""

    def _load_fallback(self, fallback_path: Path | None) -> str:
        if fallback_path:
            return self._load_file(fallback_path)
        return ""

    def _validate(self, text: str, validator: Any = None) -> bool:
        if validator is not None:
            try:
                if hasattr(validator, "validate"):
                    result = validator.validate(text)
                elif hasattr(validator, "validate_narrative"):
                    result = validator.validate_narrative(text)
                else:
                    result = True
                if isinstance(result, tuple):
                    return bool(result[0])
                return bool(result)
            except Exception as e:
                logger.error(f"Validator raised: {e}")
        if not text or len(text.strip()) < 10:
            return False
        return True


NARRATIVE_ENGINES: dict[str, NarrativeEngine] = {
    "default": DefaultNarrativeEngine(),
}


def narrative_engine(engine_id: str = "default") -> NarrativeEngine:
    if engine_id not in NARRATIVE_ENGINES:
        raise ValueError(f"Unknown narrative engine: {engine_id}")
    return NARRATIVE_ENGINES[engine_id]


def generate_narratives(
    report_data: ReportData,
    profile_path: str | None = None,
    llm: Any = None,
    *, on_progress: ProgressCallback | None = None, business_scope=None, business_review=None, business_usage=None,
) -> dict[str, str]:
    spec = load_narrative_spec(profile_path)
    profile = load_profile(profile_path)
    profile_dir = profile.get("_dir", Path("."))
    llm_config: dict[str, Any] = dict(spec.llm or {})
    validator_cfg = llm_config.get("validator")
    if validator_cfg:
        llm_config["validator_path"] = str(profile_dir / validator_cfg)

    engine = narrative_engine()
    narratives: dict[str, str] = {}

    data_dict = _report_data_to_dict(report_data)
    from terminator.business_rule_review import NarrativeSegment, active_terminology, approved_narrative

    confirmed=active_terminology(business_scope.rules,business_scope.month) if business_scope else {}

    for i, (ch_id, ch_def) in enumerate(spec.chapters.items()):
        emit(on_progress, "narrative", i, len(spec.chapters), f"第 {i+1}/{len(spec.chapters)} 章：{ch_id}")
        prompt_path = profile_dir / ch_def.prompt_path
        fallback_path = profile_dir / ch_def.fallback_path if ch_def.fallback_path else None

        fields = {}
        for field_name in ch_def.fields:
            fields[field_name] = str(data_dict.get(field_name, ""))

        if state:=confirmed.get(ch_id):
            generated=[]
            rendered=engine.render(prompt_path,fields,llm,fallback_path,{**llm_config,"_new_text":lambda:generated.append(True)})
            segment=NarrativeSegment(kind="generated_summary" if generated else "human",text=rendered)
            result,checks=approved_narrative(state.terminology,section=ch_id,segments=[segment],generated=bool(generated),
                causal_evidence=False,rule_version=state.version,period=business_scope.month)
            narratives[ch_id]=result[0].text
            if business_usage is not None and generated and result[0].text != rendered:
                business_usage.append({"version": state.version, "kind": "terminology",
                                       "period": business_scope.month, "location": ch_id, "metric": "", "output": "narrative"})
            if business_review is not None:
                business_review.extend(checks)
            if checks:
                logger.info("narrative business rule version=%d needs_manual_review=%d",state.version,len(checks))
        else:
            narratives[ch_id] = engine.render(prompt_path, fields, llm, fallback_path, llm_config)

        for extra in spec.extras:
            if extra.is_extra and extra.id.startswith(ch_id):
                extra_prompt = profile_dir / extra.prompt_path
                extra_fallback = profile_dir / extra.fallback_path if extra.fallback_path else None

                extra_fields = {}
                for field_name in extra.fields or ch_def.fields:
                    extra_fields[field_name] = str(data_dict.get(field_name, ""))

                if extra.for_each:
                    for_each_data = data_dict.get(extra.for_each, {})
                    if isinstance(for_each_data, dict):
                        for key, value in for_each_data.items():
                            extra_fields[f"{extra.for_each}_key"] = str(key)
                            extra_fields[f"{extra.for_each}_value"] = str(value)
                            narratives[f"{extra.id}_{key}"] = engine.render(
                                extra_prompt, extra_fields, llm, extra_fallback, llm_config
                            )
                    else:
                        narratives[extra.id] = engine.render(
                            extra_prompt, extra_fields, llm, extra_fallback, llm_config
                        )
                else:
                    narratives[extra.id] = engine.render(
                        extra_prompt, extra_fields, llm, extra_fallback, llm_config
                    )

    return narratives


def _report_data_to_dict(data: ReportData) -> dict[str, Any]:
    result = {}
    for field_name in dir(data):
        if field_name.startswith("_"):
            continue
        value = getattr(data, field_name, None)
        if callable(value):
            continue
        result[field_name] = value
    return result

