from __future__ import annotations

import os

import pytest

from terminator.api import preview_cache
from terminator.config.profile import clear_profile_caches


@pytest.fixture(autouse=True)
def _clean():
    preview_cache.clear()
    yield
    preview_cache.clear()


def _make_profile(root, name="p1"):
    d = root / name
    d.mkdir(parents=True)
    for part in ("data", "metrics", "report"):
        (d / f"{part}.yaml").write_text(f"{part}: 1\n", encoding="utf-8")
    return d


def test_miss_then_hit(tmp_path):
    d = _make_profile(tmp_path)
    assert preview_cache.get_cached(d)[0] is None, "第一次必须 miss"

    preview_cache.put(d, {"m1": [1, 2]})
    results, is_fallback = preview_cache.get_cached(d)
    assert results == {"m1": [1, 2]}, "同一份配置第二次应该命中"
    assert is_fallback is False


def test_config_change_invalidates(tmp_path):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {"old": True})
    assert preview_cache.get_cached(d)[0] is not None

    (d / "metrics.yaml").write_text("metrics: 2\n# changed\n", encoding="utf-8")

    assert preview_cache.get_cached(d)[0] is None, "配置改了就不能再返回旧结果"


def test_size_change_invalidates_even_if_mtime_same(tmp_path):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {"x": 1})

    target = d / "report.yaml"
    st = target.stat()
    target.write_text("report: 2222\n", encoding="utf-8")
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))

    assert preview_cache.get_cached(d)[0] is None, "size 变了就该失效，不能只看 mtime"


def test_mock_flag_never_reads_cache(tmp_path):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {"real": 1})

    assert preview_cache.get_cached(d, mock_flag=True)[0] is None, (
        "?mock=true 要的是现在的假数据，不是上次真实分析的结果"
    )


def test_empty_results_not_cached(tmp_path):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {})
    assert preview_cache.get_cached(d)[0] is None, "空结果不值得缓存"


def test_different_profiles_are_separate(tmp_path):
    a = _make_profile(tmp_path, "a")
    b = _make_profile(tmp_path, "b")

    preview_cache.put(a, {"from": "a"})
    assert preview_cache.get_cached(a)[0] == {"from": "a"}
    assert preview_cache.get_cached(b)[0] is None, "不同 profile 不能串用结果"


def test_fallback_is_flagged(tmp_path):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {"fake": 1}, fallback=True)
    results, is_fallback = preview_cache.get_cached(d)
    assert results == {"fake": 1}
    assert is_fallback is True


def test_fallback_expires(tmp_path, monkeypatch):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {"fake": 1}, fallback=True)
    assert preview_cache.get_cached(d)[0] is not None

    real_monotonic = preview_cache.time.monotonic
    monkeypatch.setattr(
        preview_cache.time,
        "monotonic",
        lambda: real_monotonic() + preview_cache._FAILURE_TTL_SECONDS + 1,
    )
    assert preview_cache.get_cached(d)[0] is None, "失败兜底过期后必须重新尝试"


def test_success_does_not_expire(tmp_path, monkeypatch):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {"real": 1})

    real_monotonic = preview_cache.time.monotonic
    monkeypatch.setattr(
        preview_cache.time, "monotonic", lambda: real_monotonic() + 86400
    )
    assert preview_cache.get_cached(d)[0] == {"real": 1}


def test_clear_profile_caches_drops_preview_too(tmp_path):
    d = _make_profile(tmp_path)
    preview_cache.put(d, {"stale": 1})
    clear_profile_caches()
    assert preview_cache.get_cached(d)[0] is None


def test_real_preview_slot_is_per_profile_and_releases_even_after_failure(tmp_path):
    first, other = tmp_path / "first", tmp_path / "other"
    with preview_cache.computation_slot(first) as ready:
        assert ready
        with preview_cache.computation_slot(first) as duplicate:
            assert duplicate is False
        with preview_cache.computation_slot(other) as independent:
            assert independent
        with preview_cache.computation_slot(first) as still_busy:
            assert still_busy is False
    with pytest.raises(RuntimeError, match="synthetic analysis failure"):
        with preview_cache.computation_slot(first) as ready:
            assert ready
            raise RuntimeError("synthetic analysis failure")
    with preview_cache.computation_slot(first) as ready:
        assert ready
