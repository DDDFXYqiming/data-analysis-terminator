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

_FAILURE_TTL_SECONDS = 60.0

_cache: dict[str, tuple[str, dict[str, Any], float, bool, float | None]] = {}

# uvicorn 默认在线程池里跑同步端点，两个请求可能同时进 `put`。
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
    from terminator.business_rules import rule_revision

    if revision := rule_revision(profile_dir):
        parts.append("rules:" + revision)
    return "|".join(parts)


def get_cached(
    profile_dir: Path, mock_flag: bool = False, *, fingerprint: str | None = None
) -> tuple[dict[str, Any] | None, bool]:
    cached, fallback, _ = get_stamped(profile_dir, mock_flag, fingerprint=fingerprint)
    return cached, fallback


def get_stamped(
    profile_dir: Path, mock_flag: bool = False, *, fingerprint: str | None = None,
    fallback_fingerprint: str | None = None,
) -> tuple[dict[str, Any] | None, bool, float | None]:
    if mock_flag:
        return None, False, None

    fingerprint_now = config_fingerprint(profile_dir) if fingerprint is None else fingerprint
    name = profile_dir.name

    with _lock:
        entry = _cache.get(name)
        if entry is None:
            return None, False, None

        fingerprint, results, stored_at, is_fallback, fetched_at = entry
        # Real and fallback results are alternate proofs in the same cache slot.
        # Compare the entry against the appropriate proof before evicting it.
        expected = fallback_fingerprint if is_fallback and fallback_fingerprint is not None else fingerprint_now
        if fingerprint != expected:
            _cache.pop(name, None)
            return None, False, None

        if is_fallback and (time.monotonic() - stored_at) > _FAILURE_TTL_SECONDS:
            _cache.pop(name, None)
            return None, False, None

        return results, is_fallback, fetched_at


def put(
    profile_dir: Path, results: dict[str, Any], *, fallback: bool = False,
    fingerprint: str | None = None, fetched_at: float | None = None,
) -> None:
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
            None if fallback else fetched_at,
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
