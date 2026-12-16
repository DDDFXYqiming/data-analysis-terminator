"""对外 Python SDK。

设计原则：**只包一层，不复制逻辑**。

CLI、HTTP API、这个 SDK 三条路最终都走到同一个 `TerminatorAgent`。
任何一处「顺手优化」都会让三者行为分叉，而 issue 的硬约束是
「三种现有用法的行为一个字节都不许变」。

用法：

    import terminator

    # 列 profile
    for p in terminator.profiles():
        print(p.name, p.title)

    # 生成报告（同步）
    with terminator.Profile("mock_cafe") as prof:
        result = prof.generate_report("./out")

        job = prof.start_report("./out-next")
        print(job.status)
    paths = job.wait()

惰性初始化：`import terminator` 不碰 ES、不碰 LLM、不读配置。
真正的连接在第一次 `analyze()` / `generate_report()` 时才建立 ——
否则「先 import 看看版本」这种用法会莫名连不上 ES 而报错。
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from terminator.config.settings import Settings

from terminator import __version__

__all__ = [
    "TerminatorSDKError",
    "ProfileNotFoundError",
    "ProfileInvalidError",
    "AnalysisError",
    "ProfileInfo",
    "ReportJob",
    "Profile",
    "profiles",
    "open_profile",
    "__version__",
]


# ---------- 异常体系 ----------
#
# 调用方应该能 `except terminator.ProfileNotFoundError` 而不是解析字符串。
# 全部继承 TerminatorSDKError，所以「一把抓」也写得出。


class TerminatorSDKError(Exception):
    """SDK 抛出的所有异常的基类。"""


class ProfileNotFoundError(TerminatorSDKError):
    """profile 目录不存在。"""


class ProfileInvalidError(TerminatorSDKError):
    """profile 存在但加载失败（缺必需文件、YAML 语法错等）。"""


class AnalysisError(TerminatorSDKError):
    """取数或指标执行失败。"""


# ---------- 数据类 ----------


@dataclass(frozen=True)
class ProfileInfo:
    """一个 profile 的概要。刻意只放元信息 —— 完整配置用 `Profile.config`。"""

    name: str
    path: Path
    title: str = ""

    def __str__(self) -> str:
        return f"{self.name}" + (f" ({self.title})" if self.title else "")


def _profiles_root() -> Path:
    """profile 根目录。

    与 API 层保持一致：优先 `TERMINATOR_PROFILES_DIR` 环境变量，
    否则仓库根的 `profiles/`。SDK 不另发明一套查找规则。
    """
    import os

    env = os.environ.get("TERMINATOR_PROFILES_DIR")
    if env:
        return Path(env)
    package = Path(__file__).resolve().parent
    bundled = package / "profiles"
    return bundled if bundled.is_dir() else package.parents[1] / "profiles"


# ---------- 列表 / 打开 ----------


def profiles() -> list[ProfileInfo]:
    """列出所有 profile。

    只读目录名和 report 的标题，不建 ES 连接、不加载完整配置 ——
    列表页要快，一个坏掉的 profile 不该让整个列表抛异常。
    """
    root = _profiles_root()
    if not root.is_dir():
        return []

    out: list[ProfileInfo] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith((".", "_")):
            continue
        title = ""
        # 标题读失败就当没有 —— 列表不该因为一个 profile 坏掉而全挂
        try:
            from terminator.config.profile import load_profile

            cfg = load_profile(str(entry))
            render = cfg.get("render") or {}
            templates = render.get("content_templates") or {}
            title = (
                templates.get("report_title")
                or (cfg.get("report") or {}).get("title")
                or ""
            )
        except Exception:  # noqa: BLE001
            title = ""
        out.append(ProfileInfo(name=entry.name, path=entry, title=title))
    return out


def open_profile(name: str, *, settings: Settings | None = None) -> "Profile":
    """按名字打开一个 profile。不存在就抛 `ProfileNotFoundError`。"""
    root = _profiles_root()
    target = root / name
    if not target.is_dir():
        raise ProfileNotFoundError(f"profile 不存在: {name}（查找根目录 {root}）")
    return Profile(name, settings=settings)


# ---------- 资源式接口 ----------


# 单个后台线程串行写报告，首次提交才启动。任务不依赖 HTTP 服务的作业表。
_reports = ThreadPoolExecutor(max_workers=1, thread_name_prefix="terminator-report")


@dataclass(frozen=True)
class ReportJob:
    """当前 Python 进程内的报告任务。"""

    _future: Future[dict[str, Path]]

    @property
    def status(self) -> str:
        if self._future.running():
            return "running"
        if not self._future.done():
            return "queued"
        return "failed" if self._future.exception() is not None else "succeeded"

    def done(self) -> bool:
        return self._future.done()

    def wait(self, timeout: float | None = None) -> dict[str, Path]:
        """超时抛 TimeoutError，任务继续执行，可以再次等待。"""
        from concurrent.futures import TimeoutError as FutureTimeout

        try:
            return self._future.result(timeout=timeout)
        except FutureTimeout as exc:
            # Python 3.10 的 FutureTimeout 和内置 TimeoutError 是两个异常类。
            raise TimeoutError("等待报告超时，可再次调用 wait()") from exc


class Profile:
    """一个 profile 的句柄。

    面向资源而不是一堆平行函数：`Profile("x").analyze()` 比
    `analyze(profile_path="...")` 更难传错参数。

    支持 `with`，退出时释放 ES 连接。
    """

    def __init__(self, name: str, *, settings: Settings | None = None):
        self._name = name
        self._path = (_profiles_root() / name).absolute()
        self._settings = settings
        self._agent: Any = None  # 惰性
        self._config: dict[str, Any] | None = None

    @property
    def name(self) -> str:
        return self._name

    @property
    def path(self) -> Path:
        return self._path

    def __repr__(self) -> str:
        return f"<Profile {self._name!r}>"

    def __enter__(self) -> "Profile":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        """释放 ES 连接。没建过连接就什么都不做。"""
        if self._agent is None:
            return
        es = getattr(self._agent, "es", None)
        close = getattr(es, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass
        self._agent = None

    # ---------- 配置 ----------

    @property
    def config(self) -> dict[str, Any]:
        """完整配置（四份 YAML 合并后的结果）。"""
        if self._config is None:
            from terminator.config.profile import ProfileError, load_profile

            try:
                self._config = load_profile(str(self._path))
            except ProfileError as exc:
                raise ProfileInvalidError(str(exc)) from exc
        return self._config

    @property
    def title(self) -> str:
        render = self.config.get("render") or {}
        templates = render.get("content_templates") or {}
        return (
            templates.get("report_title")
            or (self.config.get("report") or {}).get("title")
            or ""
        )

    # ---------- 执行 ----------

    def _ensure_agent(self) -> Any:
        """第一次真正要用时才建 agent（连 ES、建 LLM client）。

        这一步是「惰性」的全部意义：`import terminator` 和
        `profiles()` 都不该触发它。
        """
        if self._agent is None:
            from terminator.agent_core import TerminatorAgent

            self._agent = TerminatorAgent(self._settings)
        return self._agent

    def analyze(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> Any:
        """跑指标，返回 ReportData。不生成任何产物。"""
        try:
            agent = self._ensure_agent()
            return agent.analyze(start_date, end_date, str(self._path))
        except Exception as exc:  # noqa: BLE001
            # 包一层：调用方不该为了区分「ES 连不上」和「指标配置错」
            # 去 import elasticsearch 的异常
            raise AnalysisError(f"分析失败: {exc}") from exc

    def preview_metric(self, metric_id: str) -> dict[str, Any]:
        """按档案执行一个指标和它的依赖，试跑跳过模型调用。"""
        from terminator.analysis.metrics.execution import execute_metrics

        cfg = self.config
        data = cfg["data"]
        try:
            agent = self._ensure_agent()
            context = agent._build_context(None, None, data)
            from terminator.data.source import local

            es = None if local(data) else agent.es
            context.update(data_profile=data, es=es, profile_path=str(self._path))
            if es is not None:
                context["es_index"] = data.get("es_index") or agent.settings.es_index
            results = execute_metrics(es, (metric_id,), cfg["metrics"]["metrics"],
                                      context, skip_llm=True)
            result = results[metric_id]
        except Exception as exc:
            raise AnalysisError(f"试跑 {metric_id} 失败: {exc}") from exc
        if "_error" in result:
            raise AnalysisError(str(result["_error"]))
        return result

    def start_report(
        self,
        output_dir: str | Path,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> ReportJob:
        """提交后台任务。独立句柄保证退出当前 with 后仍能完成并释放连接。"""
        target = Path(output_dir).absolute()
        worker = Profile(str(self.path), settings=self._settings)

        def run() -> dict[str, Path]:
            with worker:
                return worker.generate_report(target, start_date, end_date)

        return ReportJob(_reports.submit(run))

    def generate_report(
        self,
        output_dir: str | Path,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Path]:
        """跑完整链路并写产物，返回 `{键: 路径}`。"""
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=True)
            agent = self._ensure_agent()
            return agent.generate_report(out, start_date, end_date, str(self._path))
        except Exception as exc:  # noqa: BLE001
            raise AnalysisError(f"生成报告失败: {exc}") from exc
