"""Private, bounded receipts for fully completed stages of one report job."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from threading import RLock

from terminator.data.revisions import atomic_write, digest

STAGES = ("metrics", "narrative", "markdown", "html", "docx", "xlsx")
MAX_JSON = 12 * 1024**2
MAX_FILES = 128
MAX_ARTIFACTS = 128 * 1024**2
MAX_JOURNALS = 24
DISK_RESERVE = 128 * 1024**2
_ID = re.compile(r"[a-f0-9]{12}\Z")
_SCHEMA = "report-resume-1"

# Raw/sample, evidence/attachments, custom renderers and unknown module
# contracts do not qualify just because a value happens to serialize.
SAFE = frozenset(("aggregate", "elapsed_duration_audit", "duplicate_groups",
                  "row_formula", "result_projection", "result_key_join"))


class Busy(Exception):
    pass


class ReceiptError(Exception):
    pass


def eligible(profile, required, rules):
    from terminator.analysis.metrics._query_plan import required_definitions
    from terminator.data.source import local

    data = profile["data"]
    if not local(data) or rules or profile["metrics"].get("shared_thresholds"):
        return False
    from terminator.analysis.metrics._llm_usage import metric_uses_llm

    from terminator.analysis.metrics.standalone import duplicate_intake

    definitions = required_definitions(required.ids, profile["metrics"].get("metrics", []))
    return bool(definitions) and all(
        item.module in SAFE
        and (item.module != "duplicate_groups" or duplicate_intake.enabled(item.params))
        and not metric_uses_llm({**item.params, "module": item.module})
        for item in definitions.values()
    )


@lru_cache(maxsize=1)
def implementation():
    from terminator.analysis.cache_contract import implementation_stamp, _version

    root = Path(__file__).parent.resolve()
    proof = implementation_stamp()
    if not proof:
        return None
    try:
        files = sorted((*(root / "render").rglob("*.py"), *(root / "narrative").rglob("*.py"),
                        root / "report_findings.py", Path(__file__)))
        return digest([_SCHEMA, proof, [(n, _version(n)) for n in ("python-docx", "openpyxl", "matplotlib")],
                       [(str(p.relative_to(root)), _hash(p)) for p in files]])
    except (ValueError, OSError):
        return None


def _hash(path: Path):
    out = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024**2), b""):
            out.update(block)
    return out.hexdigest()


def _safe(path: Path):
    if path.resolve() != path:
        raise ReceiptError("断点目录或文件被重定向")
    return path


def _encode(data):
    try:
        stored = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(stored) > MAX_JSON or json.loads(stored) != data:
            return None
        return hashlib.sha256(stored).hexdigest().encode() + b"\n" + stored
    except (TypeError, ValueError, RecursionError):
        return None


def _read(path: Path):
    try:
        with _safe(path).open("rb") as f:
            header, data = f.readline(66), f.read(MAX_JSON + 1)
        if len(data) > MAX_JSON or hashlib.sha256(data).hexdigest().encode() + b"\n" != header:
            return None
        return json.loads(data)
    except (OSError, ValueError, RecursionError):
        return None


def _write(path, data):
    content = _encode(data)
    if content is None or shutil.disk_usage(path.parent).free < DISK_RESERVE + len(content):
        raise ReceiptError("断点数据无法完整留存或超过预算")
    atomic_write(_safe(path), content)


def _relative(value: str):
    if not isinstance(value, str) or "\\" in value:
        raise ReceiptError("断点产物路径无效")
    rel = PurePosixPath(value)
    if rel.is_absolute() or len(rel.parts) < 2 or ".." in rel.parts or ":" in value:
        raise ReceiptError("断点产物路径无效")
    return rel


_CSS_URL = re.compile(r'''url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)''', re.I)
_CSS_RESOURCE = re.compile(r"@import|url\s*\(", re.I)
_ASSET_ATTRS = {"src", "poster", "href", "xlink:href", "background"}


def _inline(value):
    value = value.strip().casefold()
    return not value or value.startswith(("data:", "#"))


def _check_css(value):
    urls = list(_CSS_URL.finditer(value))
    if (len(list(_CSS_RESOURCE.finditer(value))) != len(urls)
            or any(not _inline(next(x for x in url.groups() if x is not None)) for url in urls)):
        raise ReceiptError("HTML 尚有未封存的样式资源")


class InlineReport(HTMLParser):
    """Accept only self-contained render assets; anchors may still link out."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._style = False

    def handle_starttag(self, name, attrs):
        if name in ("base", "iframe", "object", "embed"):
            raise ReceiptError("HTML 有无法封存的嵌入资源")
        if name == "style":
            self._style = True
        for attr, value in attrs:
            if not value:
                continue
            if attr in ("srcset", "srcdoc"):
                raise ReceiptError("HTML 有未封存的嵌入资源")
            if attr == "style":
                _check_css(value)
            if name in ("a", "area") and attr in ("href", "xlink:href"):
                continue
            if attr in _ASSET_ATTRS and not _inline(value):
                raise ReceiptError("HTML 有未封存的资源引用")

    def handle_endtag(self, name):
        if name == "style":
            self._style = False

    def handle_data(self, data):
        if self._style:
            _check_css(data)


class Journal:
    def __init__(self, repo_root: Path, job_id: str):
        if not _ID.fullmatch(job_id):
            raise ReceiptError("无效作业")
        self.id = job_id
        self.path = _safe(repo_root.resolve() / "data" / "report-resume" / job_id)
        self.conn = None
        self.meta = None
        self.open = True
        self._mutex = RLock()

    def peek(self):
        meta = _read(self.path / "state.json")
        if (not isinstance(meta, dict) or meta.get("schema") != _SCHEMA or meta.get("id") != self.id
                or not isinstance(meta.get("stages"), list) or list(STAGES[:len(meta["stages"])]) != meta["stages"]):
            return None
        return meta

    def try_lease(self, *, create=False):
        if create:
            root = _safe(self.path.parent)
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            from itertools import islice

            existing = (entry for entry in root.iterdir() if _ID.fullmatch(entry.name))
            if len(list(islice(existing, MAX_JOURNALS))) == MAX_JOURNALS:
                raise ReceiptError("未处理的断点已达数量上限")
            self.path.mkdir(mode=0o700, exist_ok=False)
        lock = _safe(self.path / "lease.db")
        if not self.path.is_dir() or not create and not lock.is_file():
            raise ReceiptError("断点不存在")
        connection = sqlite3.connect(lock, timeout=0, check_same_thread=False)
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            connection.close()
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
                raise Busy("该报告仍由另一个进程执行") from None
            raise
        self.conn = connection

    def create(self, job, start, end, basis):
        self.try_lease(create=True)
        owner = job["_reportOwner"]
        self.meta = {"schema": _SCHEMA, "id": self.id, "profile": job["profile"], "signature": owner.signature,
                     "principal": owner.principal, "scope": job["_reportSourceScope"], "basis": basis,
                     "start": start, "end": end, "createdAt": job["createdAt"],
                     "operation": job.get("operationId"), "stages": [], "status": "working"}
        self.open = basis is not None
        self.persist()

    def persist(self):
        with self._mutex:
            _write(self.path / "state.json", self.meta)

    def writer(self, stage, value):
        with self._mutex:
            if not self.open or self.meta["status"] != "working":
                return
            stages = self.meta["stages"]
            if len(stages) >= len(STAGES) or stage != STAGES[len(stages)]:
                return
            try:
                _write(self.path / (stage + ".json"), value)
                self.meta["stages"] = [*stages, stage]
                self.persist()
            except (ReceiptError, OSError, ValueError):
                self.meta["stages"] = stages
                self.open = False

    def reader(self, stage):
        if stage not in self.meta["stages"]:
            return None
        data = _read(self.path / (stage + ".json"))
        if data is None:
            raise ReceiptError("已完成阶段的校验失败，请重新开始")
        return data

    def seal_files(self, stage, paths, out, value):
        stages = self.meta["stages"]
        if not self.open or len(stages) >= len(STAGES) or STAGES[len(stages)] != stage:
            return
        try:
            prefix = {"xlsx": "ledger"}.get(stage, stage)
            if len(paths) > MAX_FILES:
                raise ReceiptError("产物数量超过断点预算")
            recorded = {}
            for key, candidate in paths.items():
                source = _safe(Path(candidate).absolute())
                rel = _relative(source.relative_to(out).as_posix())
                if rel.parts[0] != prefix or not source.is_file():
                    raise ReceiptError("断点产物类型不匹配")
                size = source.stat().st_size
                total = sum(f.stat().st_size for f in (self.path / "files").rglob("*") if f.is_file())
                if (size <= 0 or total + size > MAX_ARTIFACTS
                        or shutil.disk_usage(self.path).free < DISK_RESERVE + size):
                    raise ReceiptError("正式文件超过断点预算")
                if stage == "html":
                    parser = InlineReport()
                    with source.open(encoding="utf-8") as page:
                        for chunk in iter(lambda: page.read(256 * 1024), ""):
                            parser.feed(chunk)
                    parser.close()
                dest = _safe(self.path / "files" / rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
                recorded[key] = [rel.as_posix(), _hash(dest), size]
            self.writer(stage, {"files": recorded, "view": value})
        except (ReceiptError, OSError, ValueError):
            self.open = False

    def restore_files(self, stage, out, value, *, verify_only=False):
        if not isinstance(value, dict) or not isinstance(value.get("files"), dict) or len(value["files"]) > MAX_FILES:
            raise ReceiptError("断点产物清单无效")
        paths = {}
        prefix = {"xlsx": "ledger"}.get(stage, stage)
        for key, (name, sha, size) in value["files"].items():
            rel = _relative(name)
            if rel.parts[0] != prefix:
                raise ReceiptError("断点产物与格式不符")
            src = _safe(self.path / "files" / rel)
            if not src.is_file() or src.stat().st_size != size or _hash(src) != sha:
                raise ReceiptError("断点产物校验失败，请重新开始")
            if not verify_only:
                target = _safe(out / rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
                paths[key] = target
        return paths

    def verify(self):
        for stage in self.meta["stages"]:
            value = self.reader(stage)
            if stage not in ("metrics", "narrative"):
                self.restore_files(stage, None, value, verify_only=True)

    def set_status(self, status):
        with self._mutex:
            if self.meta:
                before = self.meta["status"]
                self.meta["status"] = status
                try:
                    self.persist()
                except Exception:
                    self.meta["status"] = before
                    raise

    def clear_staging(self, root):
        name = self.meta.get("staging")
        if isinstance(name, str) and re.fullmatch(r"job-[A-Za-z0-9_]+", name):
            prior = _safe(root.resolve() / "outputs" / ".report-writing" / name)
            if prior.is_dir():
                shutil.rmtree(prior)

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def discard(self):
        self.close()
        shutil.rmtree(_safe(self.path))
