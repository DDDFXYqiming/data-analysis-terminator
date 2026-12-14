from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from terminator.analysis.metrics import param_warnings
from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.normalize import normalize_aggregations
from terminator.config.profile import load_metric_requirements, load_profile, load_report_spec
from terminator.config.schema import ReportData
from terminator.config.settings import Settings, get_settings
from terminator.data.es_client import create_es_client
from terminator.data.importer import import_excel_to_es
from terminator.llm_client import OpenAICompatibleClient
from terminator.logger import get_logger, log_section
from terminator.progress import ProgressCallback, emit

logger = get_logger()

class TerminatorAgent:

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.es = create_es_client(self.settings)
        self.llm = OpenAICompatibleClient(self.settings)

    def import_data(
        self,
        input_path: Path,
        recreate_index: bool = False,
        profile_path: str | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        full_profile = load_profile(profile_path)
        dp = full_profile.get("data", {})
        if overrides:
            dp.update(overrides)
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
        )

    def analyze(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        profile_path: str | None = None,
        *,
        skip_llm: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> ReportData:
        emit(on_progress, "profile", 0, 0, "加载档案")
        profile = load_profile(profile_path)
        metrics_config = profile["metrics"].get("metrics", [])
        for warning in param_warnings(metrics_config):
            logger.warning(warning)

        data_config = profile["data"]
        context = self._build_context(start_date, end_date, data_config)
        context["data_profile"] = data_config
        context["es_index"] = data_config.get("es_index") or self.settings.es_index
        context["es"] = self.es

        required = load_metric_requirements(profile_path)
        emit(on_progress, "profile", 1, 1, f"档案就绪：{len(required.ids)} 个指标")
        results = execute_metrics(
            self.es,
            required.ids,
            metrics_config,
            context,
            skip_llm=skip_llm,
            on_progress=on_progress,
            model_name=self.settings.llm_model,
        )
        return normalize_aggregations(results, required.by_chapter)

    def generate_report(
        self,
        output_dir: Path,
        start_date: str | None = None,
        end_date: str | None = None,
        profile_path: str | None = None,
        *, on_progress: ProgressCallback | None = None,
    ) -> dict[str, Path]:
        from terminator.narrative.builder import generate_narratives
        from terminator.render.html_report import render_all_html
        from terminator.render.markdown import render_all_markdown

        log_section(logger, "Terminator 报告生成流水线 启动")
        logger.info(f"输出目录: {output_dir}")

        log_section(logger, "Step 1: 数据分析 (ES 聚合 → ReportData)")
        logger.info("调用工具: terminator.analysis.metrics (ES 查询)")
        report_data = self.analyze(start_date, end_date, profile_path, on_progress=on_progress)

        emit(on_progress, "narrative")
        log_section(logger, "Step 2: 叙事生成 (LLM)")
        logger.info("调用工具: terminator.narrative.builder + llm_client.chat")
        narratives = generate_narratives(
            report_data, profile_path, self.llm if self.llm.is_available else None, on_progress=on_progress
        )

        emit(on_progress, "markdown")
        log_section(logger, "Step 3: 渲染 Markdown")
        logger.info("调用工具: terminator.render.markdown")
        md_dir = output_dir / "markdown"
        md_results = render_all_markdown(report_data, narratives, md_dir, profile_path)

        emit(on_progress, "html")
        log_section(logger, "Step 4: 渲染 HTML")
        logger.info("调用工具: terminator.render.html_report")
        html_dir = output_dir / "html"
        html_results = render_all_html(report_data, narratives, html_dir, profile_path)

        emit(on_progress, "docx")
        log_section(logger, "Step 5: 渲染 DOCX")
        logger.info("调用工具: terminator.render.docx_report")
        docx_results: dict[str, Path] = {}
        if load_report_spec(profile_path).docx_outputs:
            from terminator.render.docx_report import render_all_docx

            docx_results = render_all_docx(report_data, narratives, output_dir / "docx", profile_path)

        emit(on_progress, "xlsx")
        log_section(logger, "Step 6: 渲染台账 XLSX")
        logger.info("调用工具: terminator.render.xlsx_ledger")
        from terminator.render.xlsx_ledger import render_all_ledger

        ledger_results = render_all_ledger(report_data, output_dir / "ledger", profile_path)

        log_section(logger, "Terminator 报告生成流水线 完成")
        return {**md_results, **html_results, **docx_results, **ledger_results}

    def _build_context(
        self,
        start_date: str | None,
        end_date: str | None,
        data_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.query_context(start_date, end_date, data_config or {}, self.settings.es_index)

    @staticmethod
    def query_context(
        start_date: str | None, end_date: str | None, data_config: dict[str, Any], default_index: str,
    ) -> dict[str, Any]:
        date_field = str(data_config.get("date_field") or "timestamp")
        month_field = str(data_config.get("month_field") or "data_month")
        target_month = str(data_config.get("target_month") or "").strip()
        must: list[dict[str, Any]] = []
        query_end_date = None
        if start_date or end_date:
            range_def: dict[str, Any] = {}
            if start_date:
                range_def["gte"] = start_date
            if end_date:
                try:
                    _d = datetime.strptime(end_date[:10], "%Y-%m-%d")
                    query_end_date = (_d + timedelta(days=1)).date().isoformat()
                except ValueError:
                    query_end_date = end_date
                range_def["lt"] = query_end_date
            must.append({"range": {date_field: range_def}})
        if target_month:
            must.append({"term": {month_field: target_month}})
        ctx: dict[str, Any] = {"start_date": start_date, "end_date": end_date}
        ctx["es_index"] = data_config.get("es_index") or default_index
        if not must:
            ctx["query"] = {"match_all": {}}
            return ctx
        ctx["query"] = {"bool": {"must": must}} if len(must) > 1 else must[0]
        if target_month:
            ctx["target_month"] = target_month
        if query_end_date:
            ctx["query_end_date"] = query_end_date
        return ctx



