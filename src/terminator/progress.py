from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar

from terminator.logger import get_logger

logger = get_logger()

ProgressCallback = Callable[[str, int, int, str], None]
# Optional, per-execution notification; non-report callers keep existing behavior.
cleanup_observer: ContextVar[Callable[[str, str], None] | None] = ContextVar("cleanup_observer", default=None)
job_stop_checkpoint: ContextVar[Callable[[], None] | None] = ContextVar("job_stop_checkpoint", default=None)

STAGES: dict[str, tuple[str, int, int]] = {
    "queued": ("排队中", 0, 0),
    "profile": ("加载方案", 5, 5),
    "plan": ("指标计划", 8, 8),
    "query": ("批量查询", 9, 15),
    "metrics": ("数据分析", 15, 75),
    "narrative": ("叙事生成", 75, 82),
    "markdown": ("渲染 Markdown", 82, 85),
    "html": ("渲染 HTML", 85, 88),
    "docx": ("渲染 DOCX", 88, 92),
    "xlsx": ("渲染台账", 92, 97),
    "manifest": ("写入索引", 97, 99),
    "done": ("完成", 100, 100),
}


def stage_label(stage: str) -> str:
    """阶段的用户可读文案；认不出来的 key 原样返回，不编一个假的。"""
    return STAGES.get(stage, (stage, 0, 0))[0]


def percent_for(stage: str, done: int = 0, total: int = 0) -> int:
    """阶段 + 计数 → 0-99 的百分比。

    按 `done/total` 在阶段区间里线性推进；`total` 为 0（一次性阶段）就停在
    区间起点，别假装已经做完。

    **除 `done` 阶段外一律封顶 99。** 100 只由「真的跑完了」写到任务上 ——
    渲染到一半就 100% 会让用户以为可以去取产物了。
    """
    if stage == "done":
        return 100
    spec = STAGES.get(stage)
    if spec is None:
        return 0
    _, start, end = spec
    value = start
    if end > start and total > 0:
        ratio = min(max(done, 0) / total, 1.0)
        value = start + round((end - start) * ratio)
    return max(0, min(99, value))


class PreviewCancelled(Exception):
    pass


def emit(
    cb: ProgressCallback | None,
    stage: str,
    done: int = 0,
    total: int = 0,
    message: str = "",
) -> None:
    """调用进度回调：没回调就什么也不做，回调炸了只记 warning。"""
    if cb is None:
        return
    try:
        cb(stage, done, total, message)
    except PreviewCancelled:
        raise
    except Exception as exc:
        logger.warning("进度回调失败（不影响报告）：%s", exc)
