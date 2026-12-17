from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier, Event

import pytest

from terminator.api.batch_jobs import Busy, Runner, dump, lease, read_batch


def test_progress_readers_only_observe_complete_generations(tmp_path):
    path = tmp_path / "manifest.json"
    readers = 3
    start = Barrier(readers + 1)

    def publish(version):
        dump(path, {"version": version, "rows": [version] * 512})

    def poll():
        start.wait(timeout=5)
        last = -1
        for _ in range(80):
            value = read_batch(path)
            assert value["version"] >= last
            last = value["version"]
            assert value["rows"] == [last] * 512

    publish(0)
    with ThreadPoolExecutor(max_workers=readers) as pool:
        pending = [pool.submit(poll) for _ in range(readers)]
        start.wait(timeout=5)
        for version in range(1, 21):
            publish(version)
        for task in pending:
            task.result(timeout=10)
    assert read_batch(path)["version"] == 20


def test_independent_batches_can_progress_while_same_batch_stays_locked(tmp_path):
    runner = Runner(max_pending=2)
    started, release, other = Event(), Event(), Event()

    def slow():
        started.set()
        release.wait(timeout=8)

    with runner.executor, ExitStack() as stack:
        def submit(name, work):
            folder = tmp_path / name
            folder.mkdir(exist_ok=True)
            ownership = ExitStack()
            stack.enter_context(ownership)
            ownership.enter_context(lease(folder))
            runner.submit_locked(ownership.pop_all(), work)

        try:
            submit("slow", slow)
            assert started.wait(timeout=4)
            with pytest.raises(Busy):
                with lease(tmp_path / "slow"):
                    pytest.fail("同批次不能并行写入")
            submit("fast", other.set)
            assert other.wait(timeout=4)
        finally:
            release.set()
    with lease(tmp_path / "slow"):
        assert other.is_set()
