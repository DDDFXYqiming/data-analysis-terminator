from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from terminator.config.settings import get_settings
from terminator.data.revisions import atomic_write, digest, index_revision, revision, storage
from terminator.data.source import local
from terminator.logger import get_logger


@dataclass
class ImportHistory:
    path: Path
    binding: str
    version: list | None
    previous: dict = field(default_factory=dict)
    ids: bytearray = field(default_factory=bytearray)
    members: dict = field(default_factory=dict)
    reused: int = 0

    @classmethod
    def open(cls, profile: Path, data: dict):
        settings = get_settings()
        binding = digest([data, settings.es_url, settings.es_index, settings.es_user, settings.es_password])
        path = storage(profile) / "import.dat"
        state = cls(path, binding, None)
        if not path.is_file() or path.resolve() != path:
            return state
        try:
            with path.open("rb") as stream:
                saved = json.loads(stream.readline(8 * 1024**2))
                if saved["binding"] != binding:
                    return state
                version = revision(profile, data, settings)
                if not version or version != saved["version"]:
                    return state
                if path.stat().st_size > 256 * 1024**2:
                    return state
                ids = bytearray(stream.read())
                if (len(ids) % 16 or hashlib.sha256(ids).hexdigest() != saved["checksum"]
                        or not isinstance(saved["mapping"], dict) or not isinstance(saved["headers"], list)
                        or not isinstance(saved["members"], dict)
                        or any(not isinstance(m, dict) or not isinstance(m.get("rows"), int)
                               or m["rows"] <= 0 or not isinstance(m.get("sha"), str)
                               for m in saved["members"].values())):
                    return state
                state.version, state.previous, state.ids = version, saved, ids
        except (OSError, TypeError, ValueError, KeyError):
            get_logger().warning("无法读取导入记录，重新核对全部工作簿")
        return state

    def begin(self, es, index):
        current = index_revision(es, index)
        if self.reused and (not current or self.version != current):
            raise ValueError("写入前索引已变化，请重新预检")
        self.version = current
        return current is not None

    def publish(self, target, data, mapping, archive, result):
        if result.get("failed") or result.get("conversionIssues") or not result.get("success"):
            return
        if (archive.summary["partial"] or archive.summary["skipped"] or not self.members
                or result["success"] + self.reused != archive.summary["rows"]
                or not isinstance(mapping, dict)):
            return
        if not local(data) and not data.get("identity_fields") and len(self.ids) != 16 * archive.summary["rows"]:
            return
        try:
            after = revision(target, data, get_settings())
            if not after:
                return
            if local(data):
                if self.reused and after[2] != self.version[2] + 1:
                    return
            elif (not self.version or after[0] != self.version[0] or after[1].keys() != self.version[1].keys()
                  or sum(after[1].values()) - sum(self.version[1].values()) != result["success"]):
                return
            saved = dict(binding=self.binding, version=after, mapping=mapping, headers=archive.headers,
                         members=self.members, checksum=hashlib.sha256(self.ids).hexdigest())
            atomic_write(self.path, json.dumps(saved, ensure_ascii=False).encode(), b"\n", self.ids)
        except (OSError, ValueError, TypeError):
            get_logger().warning("无法保留本批导入记录，下次将重新核对")
