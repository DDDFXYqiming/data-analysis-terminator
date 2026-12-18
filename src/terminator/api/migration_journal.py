"""Small durable ownership receipts for interrupted migrations; never store rows."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from terminator.config.settings import get_settings
from terminator.data.es_client import create_es_client
from terminator.data.revisions import atomic_write

TOKEN = re.compile(r"[a-f0-9]{32}\Z", re.ASCII)
NAME = re.compile(r"[a-z_][a-z0-9_-]{1,48}\Z", re.ASCII)
DATASET = re.compile(r"ds_[a-f0-9]{32}\Z", re.ASCII)
PREFIX = re.compile(r"[a-z0-9][a-z0-9_-]{2,50}-\Z", re.ASCII)
_MARK = ".dat-migration-owner"


def valid_prefix(value):
    return isinstance(value, str) and bool(PREFIX.fullmatch(value)) and not value.startswith(("prod-", "production-"))


def _straight(path: Path) -> Path:
    if path.resolve() != path or path.is_symlink():
        raise ValueError("迁移路径不能使用链接")
    return path


class CandidateJournal:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.base = self.root.parent / "data" / "migration-candidates"

    def _path(self, token: str, suffix: str) -> Path:
        if not TOKEN.fullmatch(token):
            raise ValueError("迁移标识无效")
        return _straight(_straight(self.base) / (token + suffix))

    @contextmanager
    def lock(self, token: str):
        if not TOKEN.fullmatch(token):
            raise ValueError("迁移标识无效")
        # Fixed lock shards remain valid across process exit without creating
        # an unbounded lock file per preflight; no journal data are in the lock.
        path = self._path(token[:2] + "0" * 30, ".lock.sqlite")
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=0, isolation_level=None)
        try:
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                raise ValueError("此迁移正在另一个服务进程处理；稍后再核对") from exc
            yield
        finally:
            db.close()

    def write(self, token: str, info: dict) -> None:
        path = self._path(token, ".json")
        atomic_write(path, json.dumps(info, ensure_ascii=False, separators=(",", ":")).encode())

    def delete(self, token: str) -> None:
        self._path(token, ".json").unlink(missing_ok=True)

    def read(self, token: str) -> dict | None:
        path = self._path(token, ".json")
        if not path.is_file():
            return None
        if path.stat().st_size > 4096:
            raise ValueError("迁移回执过大，无法确认归属")
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if (not isinstance(record, dict)
                    or not isinstance(record.get("source"), str)
                    or not NAME.fullmatch(record.get("target") or "")
                    or record["source"] == record["target"]
                    or record.get("phase") not in {"staging", "ready", "activating"}):
                raise ValueError("迁移回执格式无效")
            return record
        except (UnicodeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("无法确认迁移回执；未清理任何目标") from exc

    def list(self, source: str | None = None):
        for path in _straight(self.base).glob("*.json"):
            token = path.stem
            if not TOKEN.fullmatch(token):
                continue
            try:
                item = self.read(token)
            except (OSError, ValueError):
                continue
            if item and (source is None or source == item["source"]):
                yield token, item

    @staticmethod
    def mark(directory: Path, token: str) -> None:
        path = _straight(_straight(directory) / _MARK)
        with path.open("xb") as writer:
            writer.write(token.encode("ascii"))
            writer.flush()
            os.fsync(writer.fileno())

    @staticmethod
    def _owns(directory: Path, token: str) -> bool:
        path = _straight(_straight(directory) / _MARK)
        return path.is_file() and path.stat().st_size == 32 and path.read_text(encoding="ascii") == token

    def published(self, token: str, info: dict) -> bool:
        return self._owns(_straight(self.root / info["target"]), token)

    def _check_directory(self, directory: Path, token: str) -> None:
        directory = _straight(directory)
        if directory.exists() and not (
            self._owns(directory, token) or directory.is_dir() and not any(directory.iterdir())
        ):
            raise ValueError("无法证明暂存目录归属；未清理，回执已保留")

    def _clear_directory(self, directory: Path, token: str) -> None:
        directory = _straight(directory)
        if not directory.exists():
            return
        if self._owns(directory, token):
            shutil.rmtree(directory)
            return
        # A process can die just after mkdir. No data were written if it is empty.
        try:
            directory.rmdir()
        except OSError as exc:
            raise ValueError("无法证明暂存目录归属；未删除此目录") from exc

    def _profile_uses_target(self, record: dict) -> bool:
        from terminator.config.profile import _load_config_file

        for directory in self.root.iterdir():
            if not directory.is_dir():
                continue
            for extension in (".yaml", ".yml", ".json"):
                candidate = directory / ("data" + extension)
                if not candidate.is_file():
                    continue
                try:
                    config = _load_config_file(_straight(candidate))
                except (OSError, ValueError) as exc:
                    raise ValueError("无法核实已有方案并未使用该资源；未清理") from exc
                if (record.get("dataset") and config.get("dataset_id") == record["dataset"]
                        or record.get("index") and config.get("es_index") == record["index"]):
                    return True
                break
        return False

    def cleanup(self, token: str, info: dict) -> str:
        target = _straight(self.root / info["target"])
        if self.published(token, info):
            self.delete(token)
            return "enabled"
        if target.exists() or self._profile_uses_target(info):
            raise ValueError("目标已存在或资源已被方案绑定；未清理这些资源")
        staged = self._path(token, "")
        self._check_directory(staged, token)
        dataset_dir = None
        if ds := info.get("dataset"):
            if not isinstance(ds, str) or not DATASET.fullmatch(ds):
                raise ValueError("迁移数据集标识无效，未清理")
            dataset_dir = _straight(self.root.parent / "data" / "datasets" / ds)
            self._check_directory(dataset_dir, token)
        if index := info.get("index"):
            settings = get_settings()
            prefix = settings.es_profile_migration_prefix
            if not valid_prefix(prefix) or index != prefix + token:
                raise ValueError("部署的专用索引范围发生变化；未删除任何索引")
            if index in {settings.es_index, settings.es_profile_bind_index}:
                raise ValueError("此索引已成为默认或显式来源；未删除任何索引")
            with create_es_client(settings) as es:
                if es.indices.exists(index=index):
                    md = es.indices.get_mapping(index=index, expand_wildcards="none")
                    if set(md) != {index} or md[index]["mappings"].get("_meta", {}).get("dat_migration") != token:
                        raise ValueError("无法核实待清理索引归属；未删除任何索引")
                    es.indices.delete(index=index)
        if dataset_dir is not None:
            self._clear_directory(dataset_dir, token)
        self._clear_directory(staged, token)
        self.delete(token)
        return "cancelled"
