"""Resolve one declared archive file for its owner and keep the UI on that exact version."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from terminator.api.workbook_preview import WorkbookPreview, preview_workbook
from terminator.report_history import manifest_path
from terminator.report_findings import FindingReview, recorded_review

from terminator.api.operations import digest, target_for

ArchiveFormat = Literal["html", "markdown", "docx", "xlsx"]
_FORMATS = {
    "html": ("html", {".html", ".htm"}),
    "markdown": ("markdown", {".md", ".markdown"}),
    "docx": ("docx", {".docx"}),
    "xlsx": ("ledger", {".xlsx"}),
}


class ArchiveSelection(BaseModel):
    profile: str
    archive: str
    filename: str
    format: ArchiveFormat
    title: str
    generatedAt: str
    month: str | None
    size: int
    version: str
    findingReview: FindingReview | None = None


def _basename(value: str) -> bool:
    return bool(value and value == value.strip() and value not in {".", ".."}
                and not re.search(r"[/\\:\x00-\x1f]", value))


def _normal_member(root: Path, relative: str) -> Path | None:
    rel = PurePosixPath(relative)
    if rel.is_absolute() or relative != rel.as_posix() or not all(_basename(part) for part in rel.parts):
        return None
    item = root.joinpath(*rel.parts)
    try:
        if item.resolve() != item or any(p.is_symlink() for p in (item, *item.parents) if p.is_relative_to(root)):
            return None
        return item if item.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def select_archive(
    outputs: Path, profile: str, archive: str, kind: ArchiveFormat, filename: str | None,
) -> tuple[ArchiveSelection, Path]:
    if not _basename(archive) or filename is not None and not _basename(filename):
        raise HTTPException(400, "只接受成品列表里的归档标识和文件名，不接受任意路径")
    base = outputs.resolve()
    directory = base / archive
    manifest = manifest_path(directory)
    try:
        if directory.resolve() != directory or not directory.is_dir() or manifest.resolve() != manifest:
            raise ValueError
        with manifest.open("rb") as stream:
            raw = stream.read(262_145)
        if len(raw) > 262_144:
            raise ValueError
        record = json.loads(raw)
        if (not isinstance(record, dict) or record.get("profile") != profile or
                record.get("generated_at_source") not in {None, "manifest"} or not isinstance(record.get("files"), dict)):
            raise ValueError
        generated = record.get("generated_at")
        if not isinstance(generated, str):
            raise ValueError
        datetime.fromisoformat(generated)
    except (OSError, UnicodeError, ValueError, RuntimeError, TypeError):
        raise HTTPException(404, "找不到属于当前方案且有可核对生成版本的归档成品") from None

    folder, extensions = _FORMATS[kind]
    candidates = set()
    for relative in record["files"].values():
        if not isinstance(relative, str):
            continue
        parts = PurePosixPath(relative).parts
        if len(parts) < 2 or parts[0] != folder or PurePosixPath(relative).suffix.lower() not in extensions:
            continue
        if filename is not None and parts[-1] != filename:
            continue
        if member := _normal_member(directory, relative):
            candidates.add(member)
    if len(candidates) > 1:
        raise HTTPException(409, "此版本有多份相同格式的文件，请按文件名再选一份")
    if not candidates:
        raise HTTPException(404, "这个版本没有匹配且仍存在的成品文件")
    (file,) = candidates
    try:
        stat = file.stat()
    except OSError:
        raise HTTPException(404, "选中的成品已找不到，请重新核对") from None
    if not stat.st_size:
        raise HTTPException(404, "选中的成品是空文件，不能打开")
    # Exact local generation identity; mtime/size alone cannot stand in for a generated manifest.
    version = digest([record, file.relative_to(directory).as_posix(),
                      stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])
    return ArchiveSelection(
        profile=profile, archive=archive, filename=file.name, format=kind,
        title=str(record.get("title") or archive), generatedAt=generated,
        month=record.get("report_month") if isinstance(record.get("report_month"), str) else None,
        size=stat.st_size, version=version, findingReview=recorded_review(record),
    ), file


def archive_selection_router(profiles: Path, outputs: Path) -> APIRouter:
    router = APIRouter(prefix="/api/profiles/{profile}/archive-selection")

    def resolve(profile: str, archive: str, kind: ArchiveFormat, filename: str | None,
                version: str | None = None) -> tuple[ArchiveSelection, Path]:
        target_for(profiles, profile)
        match, file = select_archive(outputs, profile, archive, kind, filename)
        if version is not None and match.version != version:
            raise HTTPException(409, "成品版本已变化，重新核对后才能打开")
        return match, file

    @router.get("", response_model=ArchiveSelection)
    def choose(profile: str, archive: str, kind: ArchiveFormat, filename: str | None = None,
               version: str | None = None) -> ArchiveSelection:
        return resolve(profile, archive, kind, filename, version)[0]

    @router.get("/file", response_class=FileResponse)
    def selected_file(profile: str, archive: str, kind: ArchiveFormat, filename: str,
                      version: str = Query(pattern=r"^[a-f0-9]{64}$")):
        match, file = resolve(profile, archive, kind, filename, version)
        return FileResponse(file, filename=match.filename, content_disposition_type="attachment",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @router.get("/sheets", response_model=WorkbookPreview)
    def selected_sheet(profile: str, archive: str, filename: str,
                       version: str = Query(pattern=r"^[a-f0-9]{64}$"), sheet: int = 0) -> WorkbookPreview:
        return preview_workbook(resolve(profile, archive, "xlsx", filename, version)[1], sheet)

    return router
