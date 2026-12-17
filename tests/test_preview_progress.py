from concurrent.futures import ThreadPoolExecutor

import pytest

from terminator.api import preview_progress


def test_progress_scoped_by_profile_and_request_and_always_released(tmp_path, monkeypatch):
    now = [100]
    monkeypatch.setattr(preview_progress, "monotonic", lambda: now[0])
    key = "a" * 32
    profile = tmp_path / "trial"
    stranger = tmp_path / "other"
    with pytest.raises(ValueError, match="simulated calculation failure"):
        with preview_progress.observe(profile, key) as update:
            assert update is not None
            update("metrics", 2, 5, "正在分析虚构指标")
            now[0] += 7
            with ThreadPoolExecutor() as executor:
                a = executor.submit(preview_progress.read, profile, key).result()
                assert a == {
                    "stage": "metrics", "done": 2, "total": 5,
                    "message": "正在分析虚构指标", "elapsedSeconds": 7,
                }
            assert preview_progress.read(stranger, key) is None
            assert preview_progress.read(profile, "b" * 32) is None
            raise ValueError("simulated calculation failure")
    assert preview_progress.read(profile, key) is None
    with preview_progress.observe(profile, None) as update:
        assert update is None
