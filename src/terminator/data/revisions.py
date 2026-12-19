from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from terminator.data.source import local
from terminator.logger import get_logger


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     default=str).encode()).hexdigest()


def storage(profile: Path) -> Path:
    return profile.resolve().parent.parent / "data" / "computed" / digest(str(profile.resolve()))


def atomic_write(path: Path, *chunks, before_replace: Callable[[], None] | None = None) -> None:
    if path.resolve() != path:
        raise OSError("缓存路径不允许重定向")
    path.parent.mkdir(parents=True, exist_ok=True)
    output = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(output.name)
    try:
        with output:
            for chunk in chunks:
                output.write(chunk)
        if before_replace is not None:
            if path.is_file():
                tmp.chmod(stat.S_IMODE(path.stat().st_mode))
            before_replace()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def revision(profile, data, settings):
    try:
        if local(data):
            from terminator.data.dataset import current
            snap = current(profile, data)
            return [snap.dataset, snap.path.name, snap.version]
        from terminator.data.es_client import create_es_client
        index = data.get("es_index") or settings.es_index
        with create_es_client(settings) as es:
            return index_revision(es, index)
    except Exception:
        get_logger().info("无法核实数据版本，按常规路径执行")
        return None


def index_revision(es, index):
    try:
        client = es.options(request_timeout=3, max_retries=0)
        stats = client.indices.stats(index=index, metric="docs", level="shards")
        if stats["_shards"]["failed"] or list(stats["indices"]) != [index]:
            return None
        info = stats["indices"][index]
        primaries = [(k, s) for k, group in info["shards"].items() for s in group if s["routing"]["primary"]]
        if not primaries or len(primaries) != len(info["shards"]):
            return None
        numbers = {}
        for key, shard in primaries:
            seq = shard["seq_no"]
            if seq["max_seq_no"] != seq["global_checkpoint"] or shard["routing"]["state"] != "STARTED":
                return None
            numbers[key] = seq["max_seq_no"]
        return [info["uuid"], numbers, info["primaries"]["docs"]["count"]]
    except Exception:
        return None
