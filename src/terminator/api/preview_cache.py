from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4
from typing import Any

from terminator.api.profiles_io import PARTS

_MAX_ENTRIES = 8

# 成功结果：只要配置没变就一直有效（真实数据不会自己变旧 —— 要新数据是「运行报告」的事）
# 失败兜底：60 秒。够压掉一次页面加载里的连打，又不至于把临时故障钉死
_FAILURE_TTL_SECONDS = 60.0

_cache: dict[str, tuple[str, dict[str, Any], float, bool]] = {}

# uvicorn 默认在线程池里跑同步端点，两个请求可能同时进 `put`。
# 不加锁时最坏情况是 `while len(_cache) > _MAX_ENTRIES` 里 `next(iter(...))`
# 撞上刚被别的线程清空的字典 → StopIteration。概率低，但接口崩在一个
# 字典遍历上很难看。这些操作都是微秒级、不碰 IO，锁的代价可以忽略。
_lock = threading.Lock()
_es_writes: dict[str, str] = {}
_computing: set[Path] = set()


@contextmanager
def computation_slot(profile_dir: Path) -> Iterator[bool]:
    """Claim one real preview per resolved profile in this API process, without waiting."""
    key = profile_dir.resolve()
    with _lock:
        acquired = key not in _computing
        if acquired:
            _computing.add(key)
    try:
        yield acquired
    finally:
        if acquired:
            with _lock:
                _computing.remove(key)


def es_revision(index: str) -> str:
    with _lock:
        if index not in _es_writes:
            _es_writes[index] = uuid4().hex
        return _es_writes[index]


def mark_es_import(index: str) -> None:
    with _lock:
        _es_writes[index] = uuid4().hex


def config_fingerprint(profile_dir: Path) -> str:
    """把 profile 的配置状态压成一个字符串。

    存在的 part 文件才计入 —— 一个 profile 可以只有 data/metrics/report
    （`load_profile` 里 render/narrative 是可选的）。

    part 名列表直接用 `profiles_io.PARTS`，不再各写一份：
    两边独立维护的话，以后加第六个 part 时指纹不会跟着变，
    「只改了新 part」就会错误命中旧缓存。
    """
    parts: list[str] = []
    for part in PARTS:
        for ext in (".yaml", ".yml", ".json"):
            path = profile_dir / f"{part}{ext}"
            if path.exists():
                st = path.stat()
                parts.append(f"{path.name}:{int(st.st_mtime_ns)}:{st.st_size}")
                break
    return "|".join(parts)


def get_cached(
    profile_dir: Path, mock_flag: bool = False, *, fingerprint: str | None = None
) -> tuple[dict[str, Any] | None, bool]:
    if mock_flag:
        return None, False

    # 指纹（读磁盘）放在锁外面：它慢，而且不需要和字典保持一致。
    fingerprint_now = config_fingerprint(profile_dir) if fingerprint is None else fingerprint
    name = profile_dir.name

    with _lock:
        entry = _cache.get(name)
        if entry is None:
            return None, False

        fingerprint, results, stored_at, is_fallback = entry
        if fingerprint != fingerprint_now:
            # 配置变了，这份结果已经不能代表当前 profile
            _cache.pop(name, None)
            return None, False

        if is_fallback and (time.monotonic() - stored_at) > _FAILURE_TTL_SECONDS:
            # 失败兜底过期：让下一次请求重新试一遍真实分析。
            # 不在这里无限续期 —— 用户修好 ES 之后该尽快看到真的。
            _cache.pop(name, None)
            return None, False

        return results, is_fallback


def put(profile_dir: Path, results: dict[str, Any], *, fallback: bool = False, fingerprint: str | None = None) -> None:
    """缓存一次分析结果。

    `fallback=True` 表示这是**真实分析失败后**的 mock 兜底 ——
    它只活 `_FAILURE_TTL_SECONDS`，因为失败可能是暂时的。
    """
    if not results:
        return

    if fingerprint is None:
        fingerprint = config_fingerprint(profile_dir)
    name = profile_dir.name
    with _lock:
        _cache[name] = (
            fingerprint,
            results,
            time.monotonic(),
            fallback,
        )

        while len(_cache) > _MAX_ENTRIES:
            _cache.pop(next(iter(_cache)))


def clear(profile_dir: Path | None = None) -> None:
    """清掉某个 profile 的缓存（不传就全清）。

    改配置的接口（PUT profile / PUT ledgers）应该顺手调一下 ——
    虽然指纹会在下一次请求时发现变化，但显式清掉更早、也更省一次分析。
    """
    with _lock:
        if profile_dir is None:
            _cache.clear()
        else:
            _cache.pop(profile_dir.name, None)
