from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from time import monotonic
from functools import cached_property
from typing import Any

from terminator.analysis.metrics import param_warnings
from terminator.analysis.metrics.execution import execute_metrics, inspect_metric_work
from terminator.analysis.metrics.standalone import source_detail
from terminator.analysis.normalize import normalize_aggregations
from terminator.business_rule_subtable import report_subtables
from terminator.business_rules import RuleExecutionScope, observed_rules, period_of, report_rankings
from terminator.config.profile import (
    ProfileError, load_metric_requirements, load_profile, load_report_spec,
    metric_requirements_from_profile, read_profile, report_spec_from_profile,
)
from terminator.config.schema import ReportData
from terminator.config.settings import Settings, get_settings
from terminator.data.es_client import create_es_client
from terminator.data.query_scope import query_context
from terminator.data.importer import import_excel_to_es
from terminator.data.source import engine_of, local
from terminator.llm_client import OpenAICompatibleClient
from terminator.logger import get_logger, log_section
from terminator.progress import ProgressCallback, emit

logger = get_logger()

class TerminatorAgent:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.snapshot = None
        self.aux_snapshot = None
        self.aux_pinned = False
        self.confirmed_auxiliary_evidence = None
        self.confirmed_rule_scope: RuleExecutionScope | None = None
        self.last_rule_scope: RuleExecutionScope | None = None
        self.last_rule_usage: list[dict] = []
        self.last_finding_review = None
        self.last_terminology_review = {}
        self._mixed_receipt = None
        self._formal_checkpoint = None

    @cached_property
    def es(self):
        return create_es_client(self.settings)

    @cached_property
    def llm(self):
        return OpenAICompatibleClient(self.settings)

    def import_data(
        self,
        input_path: Path,
        recreate_index: bool = False,
        profile_path: str | None = None,
        overrides: dict[str, Any] | None = None,
        expected_version: int | None = None,
        merge_fields: list[str] | None = None,
        preview: bool = False,
        expected_plan: str | None = None,
    ) -> dict[str, Any]:
        full_profile = read_profile(profile_path)
        dp = full_profile.get("data", {})
        if overrides:
            if {"dataset_id", "engine", "es_index", "portable", "row_filters"} & overrides.keys():
                raise ValueError("导入参数不能更改方案的数据源或可见范围")
            dp.update(overrides)
        if local(dp):
            from terminator.data.dataset import import_local

            return import_local(full_profile["_dir"], dp, input_path, replace=recreate_index, expected=expected_version,
                                merge_fields=merge_fields, preview=preview)
        dp["_dir"] = full_profile.get("_dir")
        adapter_id = dp.get("adapter")
        index = dp.get("es_index") or self.settings.es_index

        return import_excel_to_es(
            self.es,
            index,
            input_path,
            adapter_id=adapter_id,
            recreate_index=recreate_index,
            profile=dp,
            **({"merge_fields": merge_fields, "preview": preview, "expected_plan": expected_plan,
                "origin": self.settings.es_url}
               if merge_fields is not None or preview else {}),
        )

    def _metric_inputs(self, profile, start_date=None, end_date=None):
        data_config = profile["data"]
        context = self._build_context(start_date, end_date, data_config)
        context.update(data_profile=data_config, profile_path=str(profile["_dir"]),
                       es=None if local(data_config) else self.es, _metric_settings=self.settings)
        if not local(data_config):
            context["es_index"] = data_config.get("es_index") or self.settings.es_index
        if data_config.get("connected_read_only") is True:
            from terminator.api.profile_sources import verify_saved_source

            verify_saved_source(data_config, context["es"])
        if self.snapshot is not None:
            context["snapshot"] = self.snapshot
        if self.aux_pinned:
            context["aux_snapshot"] = self.aux_snapshot

        metrics = profile["metrics"].get("metrics", [])
        bound = self.confirmed_rule_scope
        source = bound.profile if bound else profile["_dir"]
        frozen_rules = bound.rules if bound else observed_rules(source)
        month = bound.month if bound else period_of(data_config, start_date, end_date)
        self.last_rule_scope = RuleExecutionScope(source, month, tuple(frozen_rules))
        pins = dict(snapshot=self.snapshot, aux_snapshot=self.aux_snapshot, pinned=self.aux_pinned)
        from terminator.data import auxiliary_evidence

        material = self.confirmed_auxiliary_evidence
        if material is None:
            material = auxiliary_evidence.freeze(Path(profile["_dir"]), data_config, metrics,
                                                 origin=context.get("auxiliary_evidence_origin"))
        context["auxiliary_evidence"] = material
        if material:
            pins["evidence_pins"] = material
        facts = {}
        if profile["metrics"].get("shared_thresholds"):
            from terminator.analysis.shared_thresholds import compile_rules, elastic_source, plan
            from terminator.business_rules import rule_state_revision

            source_proof = None
            if not local(data_config):
                source_proof = elastic_source(data_config, context["es"], self.settings)
                context["_shared_elastic_source"] = source_proof
            metrics, facts = compile_rules(profile, plan(profile, source_proof), frozen_rules, month)
            if facts:
                pins["rule_stamp"] = rule_state_revision(source, frozen_rules)
        return context, metrics, pins, facts

    @staticmethod
    def _verified_metric_key(profile, store, key, pins):
        try:
            return read_profile(str(profile["_dir"])) == profile and store.key(**pins) == key
        except (OSError, ValueError, TypeError, ProfileError):
            return False

    def _metric_reuse(self, profile, required, pins, checkpoint):
        from terminator.analysis.result_store import ResultStore

        store = ResultStore(profile["_dir"], profile, required, self.settings)
        key = loaded = None
        if checkpoint or store.path.is_file():
            key = store.key(**pins)
            loaded = store.load_for_analysis(key, allow_checkpoint=checkpoint)
            if checkpoint and key and (key.canvas is None or not self._verified_metric_key(profile, store, key, pins)):
                key = loaded = None
        return store, key, loaded

    def _require_native_archive(self, profile, context, metrics, loaded):
        context["_verified_preview"] = loaded
        evidence = getattr(self, "archive_order_capture", None)
        if evidence:
            from terminator.report_es_archive import config_matches
            from terminator.analysis.portable.runtime import order_evidence_checkpoint

            grant = evidence.grant
            if config_matches(grant, profile, context.get("es_index")) and order_evidence_checkpoint(grant, loaded, metrics):
                context["archive_order_capture"] = evidence
                context["_verified_preview"] = None

    def _configure_mixed_receipt(self, profile, context, pins, store, key):
        from terminator.analysis.mixed_receipt import MixedReceipt
        from terminator.data.es_reuse import observable_revision

        if (not getattr(key, "canvas", None) or local(profile["data"])
                or getattr(self, "archive_order_capture", None)
                or self.last_rule_scope and self.last_rule_scope.rules
                or self.confirmed_rule_scope and self.confirmed_rule_scope.profile != profile["_dir"]):
            return None

        def observe():
            live = get_settings()
            if any(getattr(live, key) != getattr(self.settings, key) for key in
                   ("es_url", "es_index", "es_user", "es_password", "es_verify_certs", "es_profile_bind_index",
                    "es_intake_scan_rows")):
                return None
            return observable_revision(context["es"], context["es_index"])

        receipt = MixedReceipt(store, key, observe=observe,
                               verify_key=lambda: self._verified_metric_key(profile, store, key, pins))
        context["_mixed_es_receipt"] = receipt
        return receipt

    def check_mixed_publication(self):
        if self._mixed_receipt:
            self._mixed_receipt.check_reuse()

    def publish_mixed_receipt(self):
        if self._mixed_receipt:
            self._mixed_receipt.publish()
        if self._formal_checkpoint:
            store, key, results, verify = self._formal_checkpoint
            self._formal_checkpoint = None
            if verify():
                store.save_checkpoint(key, results)

    def inspect_generation(self, profile):
        """Describe the saved configuration's next formal run without executing analysis."""
        required = metric_requirements_from_profile(profile)
        context, metrics, pins, _ = self._metric_inputs(profile)
        context[source_detail.WORKBOOK] = source_detail.workbook_metrics(profile)
        store, key, loaded = self._metric_reuse(profile, required, pins, True)
        self._require_native_archive(profile, context, metrics, loaded)
        self._configure_mixed_receipt(profile, context, pins, store, key)
        return inspect_metric_work(context["es"], required.ids, metrics, context)

    def analyze(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        profile_path: str | None = None,
        *,
        skip_llm: bool = False,
        checkpoint_for_render: bool = False,
        on_progress: ProgressCallback | None = None,
        workbook_detail: dict | None = None,
        defer_formal_checkpoint: bool = False, force_recompute: bool = False,
    ) -> ReportData:
        emit(on_progress, "profile", 0, 0, "加载方案")
        # A verified run and its preflight must see the same parsed configuration,
        # including confirmed edits made between formal runs in the same process.
        fresh = skip_llm or checkpoint_for_render
        profile = read_profile(profile_path) if fresh else load_profile(profile_path)
        metrics_config = profile["metrics"].get("metrics", [])
        for warning in param_warnings(metrics_config):
            logger.warning(warning)

        data_config = profile["data"]
        required = metric_requirements_from_profile(profile) if fresh else load_metric_requirements(profile_path)
        emit(on_progress, "profile", 1, 1, f"方案就绪：{len(required.ids)} 个指标")
        context, metrics_config, pins, shared_facts = self._metric_inputs(profile, start_date, end_date)
        context[source_detail.WORKBOOK] = source_detail.workbook_metrics(profile) if workbook_detail is not None else ()
        self._mixed_receipt = None
        self._formal_checkpoint = None
        store = key = loaded = None
        if not skip_llm and not start_date and not end_date:
            if not force_recompute:
                store, key, loaded = self._metric_reuse(profile, required, pins, checkpoint_for_render)
            # The optional audit must still use the native source and its
            # normal grant/scope checks when restart intentionally skips caches.
            self._require_native_archive(profile, context, metrics_config, loaded)
            if checkpoint_for_render and not force_recompute:
                self._mixed_receipt = self._configure_mixed_receipt(profile, context, pins, store, key)
        results = execute_metrics(
            context["es"],
            required.ids,
            metrics_config,
            context,
            skip_llm=skip_llm,
            on_progress=on_progress,
            model_name=self.settings.llm_model,
        )
        for mid in context[source_detail.WORKBOOK]:
            out = results.get(mid, {})
            if recheck := out.pop(source_detail.RECHECK, None):
                workbook_detail[mid] = (out, recheck)
                # Neither discussion, caches, document renderers nor generic
                # report preview may receive the raw values or raw-row positions.
                results[mid] = {**out, source_detail.ROWS: [],
                                "rowset_coverage": {**out["rowset_coverage"], source_detail.ROWS: "unavailable"}}
        source_proof = context.get("_shared_elastic_source")
        if source_proof is not None:
            from terminator.analysis.shared_thresholds import elastic_source

            if elastic_source(data_config, context["es"], self.settings) != source_proof:
                raise ValueError("共享规则出品期间 ES 来源发生变化；未出具报告，请核实版本后重新运行")
            logger.info("shared_threshold_run ES 来源 %s · 绑定指标 %d", source_proof.short, len(shared_facts))
        if checkpoint_for_render and store is not None and key and not (
            self._mixed_receipt and self._mixed_receipt.plan
        ):
            if self._verified_metric_key(profile, store, key, pins):
                if defer_formal_checkpoint:
                    from copy import deepcopy
                    from terminator.analysis.result_store import deterministic_results

                    statistics = deterministic_results(store.metrics.get("metrics", []), required.ids, results)
                    self._formal_checkpoint = (store, key, deepcopy(statistics),
                                               lambda: self._verified_metric_key(profile, store, key, pins))
                else:
                    store.save_checkpoint(key, results)
            elif context.get("_verified_preview_used", bool(loaded)):
                raise ValueError("生成期间数据或统计口径已变化，未复用旧结果生成报告，请重新核对运行")
        bound = self.confirmed_rule_scope
        source, frozen_rules = self.last_rule_scope.profile, self.last_rule_scope.rules
        results = report_rankings(source, context, metrics_config, results, frozen_rules,
                                  confirmed_month=bound.month if bound else None)
        results = report_subtables(source, profile, context, metrics_config, results, frozen_rules, self.last_rule_scope.month)
        if shared_facts:
            from terminator.analysis.shared_thresholds import attach_results

            results = attach_results(results, shared_facts, es_source=source_proof)
        report = normalize_aggregations(results, required.by_chapter)
        if not skip_llm and not local(data_config) and not data_config.get("history_origin"):
            from terminator.analysis.metrics._report_month import configured_month

            report.report_focus_month = configured_month(context)
        return report

    def generate_report(
        self,
        output_dir: Path,
        start_date: str | None = None,
        end_date: str | None = None,
        profile_path: str | None = None,
        *, on_progress: ProgressCallback | None = None, checkpoint_for_render: bool = False,
        defer_formal_checkpoint: bool = False, resume=None, force_recompute: bool = False,
    ) -> dict[str, Path]:
        from terminator.business_rule_audit import capture
        from terminator.report_findings import capture as capture_findings, summarize
        from terminator.narrative.builder import generate_narratives
        from terminator.render.html_report import render_all_html
        from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
        from terminator.render.prose_anchors import publishing
        from terminator.render.markdown import _report_data_to_dict, render_all_markdown

        log_section(logger, "Terminator 报告生成流水线 启动")
        logger.info(f"输出目录: {output_dir}")

        from terminator.render.config_validation import validate_render

        # An externally edited profile may differ from the cached editor view.
        profile = read_profile(profile_path)
        spec = report_spec_from_profile(profile)
        validate_render(profile.get("render") or {}, check_word=bool(spec.docx_outputs))
        engine = engine_of(profile["data"])
        log_section(logger, f"Step 1: 数据分析 ({engine} → ReportData)")
        workbook_detail = {}
        from terminator.report_terminology import capture as capture_terminology

        self.last_terminology_review = {}
        terminology = {}
        required = metric_requirements_from_profile(profile)
        saved_metrics = resume.reader("metrics") if resume else None
        if saved_metrics is not None:
            values = saved_metrics["results"]
            if set(values) != set(required.ids):
                raise ValueError("断点缺少完整统计，未继续生成")

            from terminator.analysis.metrics.standalone.topic_text_review import MEMBERS, MemberBudget

            members = [metric["id"] for metric in (profile.get("metrics") or {}).get("metrics", [])
                       if metric.get("id") in values and metric.get("module") == "topic_facts"
                       and metric.get(MEMBERS) is True]
            if members:
                budget = MemberBudget.deployment()
                if any(not budget.matches(values[mid]) for mid in members):
                    raise ValueError("精确成员词表的部署预算或校验记录已变化；请重新开始生成，不复用旧断点")
            report_data = normalize_aggregations(values, required.by_chapter)
            report_data.report_focus_month = saved_metrics["focus"]
            self.last_rule_scope = self.confirmed_rule_scope
            emit(on_progress, "metrics", len(values), len(values), "复用已落盘的完整统计，未重新取数")
        else:
            seal_terms = defer_formal_checkpoint and engine == "elasticsearch"
            with (capture_terminology() if seal_terms else nullcontext({})) as terminology:
                report_data = self.analyze(start_date, end_date, profile_path, on_progress=on_progress,
                                           checkpoint_for_render=checkpoint_for_render, workbook_detail=workbook_detail,
                                           defer_formal_checkpoint=defer_formal_checkpoint, force_recompute=force_recompute)
            if resume and not workbook_detail:
                from terminator.analysis.metrics.execution import reusable_result

                values = report_data.metric_results
                if set(values) == set(required.ids) and all(reusable_result(v) for v in values.values()):
                    resume.writer("metrics", {"results": values, "focus": report_data.report_focus_month})

        audit_unavailable = [{"sectionId": "", "sectionTitle": "", "table": "已配置正文表",
                              "sheet": "", "format": "binding", "file": "", "status": "manual",
                              "rows": 0, "reason": "自动回读未完成，请下载文件手工核对"}]
        try:
            audit_plan = prepare_artifacts(profile, spec, _report_data_to_dict(report_data))
        except Exception:
            logger.warning("成品表未能建立回读基准")
            audit_plan = None

        emit(on_progress, "narrative")
        log_section(logger, "Step 2: 叙事生成 (LLM)")
        logger.info("调用工具: terminator.narrative.builder + llm_client.chat")
        self.last_rule_usage = []
        started = monotonic()
        saved_narrative = resume.reader("narrative") if resume else None
        if saved_narrative is not None:
            narratives = saved_narrative["values"]
            self.last_rule_usage.extend(saved_narrative["usage"])
            emit(on_progress, "narrative", message="复用已完成的叙事")
        else:
            narratives = generate_narratives(
                report_data, profile_path, self.llm if engine != "duckdb" and self.llm.is_available else None,
                on_progress=on_progress, business_scope=self.last_rule_scope, business_usage=self.last_rule_usage
            )
            if resume:
                resume.writer("narrative", {"values": narratives, "usage": self.last_rule_usage})

        logger.info("Report phase narrative elapsed=%.3fs", monotonic() - started)

        emit(on_progress, "markdown")
        log_section(logger, "Step 3: 渲染 Markdown")
        logger.info("调用工具: terminator.render.markdown")
        started = monotonic()
        md_dir = output_dir / "markdown"
        self.last_finding_review = None
        observed_findings: dict = {}
        finding_checks: dict = {}
        ledger_scopes: list = []

        def render_stage(stage, run):
            saved = resume.reader(stage) if resume else None
            if saved is not None:
                result = resume.restore_files(stage, output_dir, saved)
                view = saved["view"]
                observed_findings.update((tuple(key), item) for key, item in view["findings"])
                finding_checks.update((tuple(key), item) for key, item in view["checks"])
                self.last_rule_usage[:] = view["usage"]
                ledger_scopes[:] = view["scopes"]
                emit(on_progress, stage, message="复用已完成且校验一致的文件")
                return result
            result = run()
            if resume:
                resume.seal_files(stage, result, output_dir, {
                    "findings": [[list(key), value] for key, value in observed_findings.items()],
                    "checks": [[list(key), value] for key, value in finding_checks.items()],
                    "usage": self.last_rule_usage, "scopes": ledger_scopes,
                })
            return result

        def render_body(renderer, path, format_):
            with capture_findings(observed_findings, finding_checks), capture(self.last_rule_usage, format_), publishing(audit_plan.prose if audit_plan else ()):
                return renderer(report_data, narratives, path, profile_path)

        md_results = render_stage("markdown", lambda: render_body(render_all_markdown, md_dir, "markdown"))

        logger.info("Report phase markdown elapsed=%.3fs", monotonic() - started)

        emit(on_progress, "html")
        log_section(logger, "Step 4: 渲染 HTML")
        logger.info("调用工具: terminator.render.html_report")
        started = monotonic()
        html_dir = output_dir / "html"
        html_results = render_stage("html", lambda: render_body(render_all_html, html_dir, "html"))

        logger.info("Report phase html elapsed=%.3fs", monotonic() - started)

        emit(on_progress, "docx")
        log_section(logger, "Step 5: 渲染 DOCX")
        logger.info("调用工具: terminator.render.docx_report")
        started = monotonic()
        def word():
            if not spec.docx_outputs:
                return {}
            from terminator.render.docx_report import render_all_docx

            return render_body(render_all_docx, output_dir / "docx", "docx")

        docx_results = render_stage("docx", word)

        logger.info("Report phase docx elapsed=%.3fs", monotonic() - started)

        emit(on_progress, "xlsx")
        log_section(logger, "Step 6: 渲染台账 XLSX")
        logger.info("调用工具: terminator.render.xlsx_ledger")
        from terminator.render.xlsx_ledger import render_all_ledger

        started = monotonic()
        ledger_data = report_data
        if workbook_detail:
            ledger_data = _report_data_to_dict(report_data)
            approved = {}
            for mid, (out, recheck) in workbook_detail.items():
                if recheck():
                    approved[mid] = out
                else:
                    approved[mid] = {**out, source_detail.ROWS: [], "status": "denied",
                                     source_detail.SCOPE: [{"status": "denied", "matched": None, "returned": 0,
                                                           "reason": "出品前逐行授权已变化，未写入原始值"}],
                                     "rowset_coverage": {source_detail.ROWS: "denied", source_detail.SCOPE: "complete"}}
            ledger_data["metric_results"] = {**report_data.metric_results, **approved}
            workbook_detail.clear()
        def spreadsheet():
            with capture(self.last_rule_usage, "ledger"):
                return render_all_ledger(ledger_data, output_dir / "ledger", profile_path, receipt=ledger_scopes)

        ledger_results = render_stage("xlsx", spreadsheet)

        logger.info("Report phase xlsx elapsed=%.3fs", monotonic() - started)
        artifacts = {**md_results, **html_results, **docx_results, **ledger_results}
        try:
            artifact_checks = read_artifacts(
                audit_plan,
                {fmt: {key: path for key, path in paths.items() if artifacts.get(key) == path}
                 for fmt, paths in (("markdown", md_results), ("html", html_results),
                                    ("docx", docx_results), ("ledger", ledger_results))},
            ) if audit_plan is not None else audit_unavailable
        except Exception:  # The optional readback must never remove completed files.
            logger.warning("成品表自动核对中止，已生成文件保留")
            artifact_checks = audit_unavailable
        if artifact_checks:
            statuses = [check["status"] for check in artifact_checks]
            logger.info("成品表回读：相符 %d，差异 %d，待人工 %d", statuses.count("verified"),
                        statuses.count("mismatch"), statuses.count("manual"))
        self.last_finding_review = summarize(observed_findings, finding_checks, artifact_checks,
                                             ledger_scopes if artifacts.get("ledger") == ledger_results.get("ledger") else None)
        visible = {mid for _, mid in observed_findings}
        self.last_terminology_review = {mid: row for mid, row in terminology.items() if mid in visible}
        rendered_formats = {key for key, outputs in (("markdown", md_results), ("html", html_results),
                                                     ("docx", docx_results), ("ledger", ledger_results)) if outputs}
        self.last_rule_usage = [entry for entry in self.last_rule_usage if entry["output"] in rendered_formats or (rendered_formats and entry["output"]=="narrative")]
        log_section(logger, "Terminator 报告生成流水线 完成")
        return artifacts

    def _build_context(
        self,
        start_date: str | None,
        end_date: str | None,
        data_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if data_config and local(data_config):
            return {"start_date": start_date, "end_date": end_date}
        from terminator.data.auxiliary_evidence import connection_stamp

        return {**self.query_context(start_date, end_date, data_config or {}, self.settings.es_index),
                "auxiliary_evidence_origin": connection_stamp(self.settings)}

    query_context = staticmethod(query_context)
