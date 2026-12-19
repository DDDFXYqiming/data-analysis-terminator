"""历史报告的归档、查询和归属确认。缺少清单时保留未知归属。"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import stat
from datetime import datetime
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

MANIFEST_NAME = "manifest.json"
FORMAT_DIRS = ("markdown", "html", "docx", "ledger")


def manifest_path(report_dir: Path) -> Path:
    return report_dir / MANIFEST_NAME


def _timestamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).isoformat(timespec="seconds")


def write_manifest(
    report_dir: Path,
    *,
    profile: str,
    title: str = "",
    generated_at: float | None = None,
    outputs: dict[str, Path] | None = None,
    extra: dict[str, Any] | None = None,
) -> Path:
    """生成时只记录相对路径，保证报告目录可以整体搬迁。"""
    files: dict[str, str] = {}
    for key, path in (outputs or {}).items():
        value = Path(path)
        if value.is_relative_to(report_dir):
            files[str(key)] = value.relative_to(report_dir).as_posix()
    formats = {rel.split("/", 1)[0] for rel in files.values()}
    payload = {
        "version": 1,
        "profile": profile,
        "title": title,
        "generated_at": _timestamp(generated_at) if generated_at is not None else datetime.now().isoformat(timespec="seconds"),
        "formats": [name for name in FORMAT_DIRS if name in formats],
        "files": files,
    }
    if extra:
        payload.update({k: v for k, v in extra.items() if k not in payload})
    target = manifest_path(report_dir)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def _record_owner(directory: Path, profile: str, title: str, mtime: float) -> None:
    formats = _formats_from_dirs(directory)
    if not formats:
        raise ValueError("目录里没有可识别的产物（markdown/html/docx/ledger 都没有）")
    payload = {
        "version": 1,
        "profile": profile,
        "title": title,
        "generated_at": _timestamp(mtime),
        "generated_at_source": "mtime",
        "formats": formats,
        "files": {},
    }
    raw = json.dumps(payload, ensure_ascii=False, indent=1)
    target = manifest_path(directory)
    stream = target.open("x", encoding="utf-8")
    try:
        with stream:
            stream.write(raw)
    except OSError:
        target.unlink(missing_ok=True)
        raise


def adopt_report_dir(report_dir: Path, *, profile: str, title: str = "") -> dict[str, Any]:
    directory = Path(report_dir)
    if not directory.is_dir():
        raise FileNotFoundError(f"产物目录不存在: {directory}")
    _record_owner(directory, profile, title, directory.stat().st_mtime)
    return describe_report_dir(directory)


def read_manifest(report_dir: Path) -> dict[str, Any] | None:
    """无法读取或解析的清单不提供归属，也不能据此覆盖原件。"""
    try:
        data = json.loads(manifest_path(report_dir).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _formats_from_dirs(report_dir: Path) -> list[str]:
    return [name for name in FORMAT_DIRS if (report_dir / name).is_dir()]


def _count_files(report_dir: Path, fmt: str) -> int:
    directory = report_dir / fmt
    if not directory.is_dir():
        return 0
    return sum(1 for item in directory.rglob("*") if item.is_file())


def list_files(report_dir: Path) -> list[dict[str, Any]]:
    """只列出成品目录下的文件，排除中间图和清单。"""
    entries: list[dict[str, Any]] = []
    for fmt in _formats_from_dirs(report_dir):
        for item in sorted((report_dir / fmt).rglob("*")):
            if item.is_file():
                entries.append({
                    "rel": item.relative_to(report_dir).as_posix(),
                    "name": item.name,
                    "format": fmt,
                    "size": item.stat().st_size,
                })
    return entries


def _check_entry(path: Path) -> None:
    # Python 3.10 的 is_symlink 不识别 Windows junction。
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"导入目录不能包含链接或重解析点: {path.name}")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError(f"只允许普通文件和目录: {path.name}")


def _check_children(directory: str, names: list[str]) -> list[str]:
    for name in names:
        _check_entry(Path(directory) / name)
    return []


def _publish(staging: Path, target: Path, policy: str) -> Path:
    # 同名请求可能同时完成复制。Windows 报 EEXIST，Linux 也可能报 ENOTEMPTY。
    for n in count(1):
        candidate = target if n == 1 else target.with_name(f"{target.name}-{n}")
        if not os.path.lexists(candidate):
            try:
                return staging.rename(candidate)
            except OSError as exc:
                if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                    raise
        if policy == "reject":
            raise FileExistsError(f"outputs/ 里已经有同名目录: {target.name}")


def import_report_dir(
    source: Path,
    outputs_dir: Path,
    *,
    profile: str | None = None,
    title: str = "",
    on_conflict: str = "reject",
) -> dict[str, Any]:
    """只复制成品子目录，全部成功后在同一文件系统内改名就位。"""
    src = Path(source).resolve()
    base = Path(outputs_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"来源目录不存在: {src}")
    if src.is_relative_to(base) or base.is_relative_to(src):
        raise ValueError("来源和 outputs/ 不能相同或互相包含")
    if on_conflict not in ("reject", "rename"):
        raise ValueError("on_conflict 只能是 reject / rename")

    present = []
    for name in FORMAT_DIRS:
        child = src / name
        if os.path.lexists(child):
            _check_entry(child)
            if child.is_dir():
                present.append(name)
    if not present:
        raise ValueError("来源里没有可识别的产物（markdown/html/docx/ledger 都没有）")

    mtime = src.stat().st_mtime
    name = src.name if src.name.startswith("report_") else datetime.fromtimestamp(mtime).strftime("report_%Y%m%d_%H%M%S")
    target = base / name
    if on_conflict == "reject" and os.path.lexists(target):
        raise FileExistsError(f"outputs/ 里已经有同名目录: {name}")

    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".import-", dir=base) as tmp:
        staging = Path(tmp) / "report"
        staging.mkdir()
        for fmt in present:
            shutil.copytree(src / fmt, staging / fmt, symlinks=True, ignore=_check_children)
        if profile:
            _record_owner(staging, profile, title, mtime)
        os.utime(staging, (mtime, mtime))
        result = _publish(staging, target, on_conflict)
    return describe_report_dir(result)


def archive_month(value: Any) -> str:
    compact = str(value or "").strip()
    match = re.fullmatch(r"(20[0-9]{2})-?(0[1-9]|1[0-2])", compact)
    return "-".join(match.groups()) if match else ""


def archive_continuation(report_dir: Path, manifest: dict[str, Any]) -> tuple[str, Path | None]:
    """Use the recorded month and one declared, supported original, never file names or mtimes."""
    month = archive_month(manifest.get("report_month"))
    if not month or month == "2099-12" or manifest.get("mock") is not False or not manifest.get("profile"):
        return "", None
    year, number = map(int, month.split("-"))
    next_month = f"{year + (number == 12):04d}-{number % 12 + 1:02d}"
    files = manifest.get("files")
    if not isinstance(files, dict) or report_dir.is_symlink():
        return next_month, None
    root = report_dir.resolve()
    for fmt, extensions in (("markdown", {".md", ".markdown"}), ("docx", {".docx"})):
        declared = {value for value in files.values() if isinstance(value, str)
                    and Path(value).parts[:1] == (fmt,) and Path(value).suffix.lower() in extensions}
        if len(declared) != 1:
            continue
        path = root / declared.pop()
        try:
            if path.resolve() != path or not path.is_relative_to(root):
                continue
            for item in (path, *[p for p in path.parents if p != root and p.is_relative_to(root)]):
                _check_entry(item)
            if path.is_file() and 0 < path.stat().st_size <= 10_000_000:
                return next_month, path
        except (OSError, ValueError, RuntimeError):
            continue
    return next_month, None


def describe_report_dir(report_dir: Path) -> dict[str, Any]:
    """按磁盘现状列出格式。认领和导入清单里的时间仍是估计值。"""
    manifest = read_manifest(report_dir)
    data = manifest or {}
    formats = _formats_from_dirs(report_dir)
    from terminator.report_findings import recorded_review

    review = recorded_review(data) if not manifest_path(report_dir).is_symlink() else None
    next_month, continuation = archive_continuation(report_dir, data)
    generated_at = data.get("generated_at")
    source = data.get("generated_at_source")
    if source not in ("manifest", "mtime"):
        source = "manifest" if generated_at else "mtime"
    return {
        "name": report_dir.name,
        "path": str(report_dir),
        "profile": data.get("profile"),
        "title": data.get("title") or "",
        "generated_at": generated_at or _timestamp(report_dir.stat().st_mtime),
        "generated_at_source": source,
        "formats": formats,
        "file_counts": {name: _count_files(report_dir, name) for name in formats},
        "has_manifest": manifest is not None,
        "report_month": archive_month(data.get("report_month")) or None,
        "next_month": next_month or None,
        "continuation_file": continuation.name if continuation else None,
        "findingGaps": len(review["missing"]) if review else None,
    }


def scan_history(outputs_dir: Path, *, profile: str | None = None) -> list[dict[str, Any]]:
    """按时间倒序筛选历史记录，未知归属不匹配任何指定方案。"""
    base = Path(outputs_dir)
    if not base.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for child in base.iterdir():
        if not child.is_dir() or not child.name.startswith("report_"):
            continue
        info = describe_report_dir(child)
        if profile and info["profile"] != profile:
            continue
        entries.append(info)
    entries.sort(key=lambda item: str(item.get("generated_at") or ""), reverse=True)
    return entries
