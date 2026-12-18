from __future__ import annotations

import hashlib
import json
from pathlib import Path

from terminator import __version__
from terminator.business_rules import rule_revision
from terminator.data.revisions import atomic_write, digest, revision, storage
from terminator.data.source import local
from terminator.logger import get_logger

_MAX_BYTES = 64 * 1024**2


def _dependencies(value):
    if isinstance(value, list):
        for item in value:
            yield from _dependencies(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and item and (str(key).endswith("_path") or key == "labeled_result"):
                path = Path(item)
                if path.is_file():
                    sha = hashlib.sha256()
                    with path.open("rb") as source:
                        for block in iter(lambda: source.read(1024**2), b""):
                            sha.update(block)
                    yield str(path.resolve()), sha.hexdigest()
                else:
                    yield item, None
            else:
                yield from _dependencies(item)


class ResultStore:
    def __init__(self, target, cfg, required, settings):
        self.target = Path(target)
        self.path = storage(self.target) / "preview.json"
        self.data = cfg["data"]
        self.metrics = cfg["metrics"]
        self.settings = settings
        self.required = required

    def key(self, *, snapshot=None, aux_snapshot=None, pinned=False):
        try:
            version = revision(self.target, self.data, self.settings)
            if not version:
                return None
            auxiliary = None
            if local(self.data):
                from terminator.data.link_sources import auxiliary_current
                if snapshot and snapshot.path.name != version[1]:
                    return None
                aux = auxiliary_current(self.target, self.data)
                auxiliary = aux.path.name if aux else None
                if pinned and auxiliary != (aux_snapshot.path.name if aux_snapshot else None):
                    return None
            rules = rule_revision(self.target)
            if not isinstance(rules, str):
                return None
            return digest([
                __version__, str(self.target.resolve()), self.data, self.metrics, self.required.ids, rules,
                self.settings.model_dump(mode="json"), version, auxiliary,
                list(_dependencies([self.data, self.metrics])),
            ])
        except Exception:
            get_logger().info("无法核对取数依据，跳过结果复用")
            return None

    def load(self, key):
        if not key:
            return None
        try:
            if self.path.resolve() != self.path:
                return None
            with self.path.open("rb") as stream:
                if stream.readline(66) != key.encode() + b"\n":
                    return None
                checksum = stream.readline(66)
                content = stream.read(_MAX_BYTES + 1)
            if len(content) > _MAX_BYTES or hashlib.sha256(content).hexdigest().encode() + b"\n" != checksum:
                return None
            results = json.loads(content)
            if (isinstance(results, dict) and all(isinstance(v, dict) for v in results.values())
                    and set(self.required.ids).issubset(results)):
                return results
        except (OSError, TypeError, ValueError, RecursionError):
            pass
        return None

    def load_for_analysis(self, key):
        results = self.load(key)
        if results is None:
            return None
        # The persisted canvas has presentation-only rule projections. The
        # formal run resolves them again for its current approved rule scope.
        return {
            metric: {name: value for name, value in result.items()
                     if name not in ("businessRanking", "businessSubtables")}
            for metric, result in results.items()
        }

    def save(self, key, results):
        if not key or not results or not set(self.required.ids).issubset(results):
            return
        try:
            content = json.dumps(results, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            if len(content) > _MAX_BYTES or json.loads(content) != results:
                return
            if self.key() != key:
                return
            checksum = hashlib.sha256(content).hexdigest().encode()
            atomic_write(self.path, key.encode(), b"\n", checksum, b"\n", content)
            get_logger().info("Saved %d preview metrics for reuse", len(results))
        except (TypeError, ValueError, OSError, RecursionError):
            get_logger().info("结果仅保留在当前进程内")
