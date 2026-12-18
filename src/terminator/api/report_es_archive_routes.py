"""Same-archive, trusted-local ES order proof; never consults live order data."""
from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from terminator.api.archive_selection import select_archive
from terminator.api.operations import target_for
from terminator.config.profile import ProfileError, read_profile
from terminator.config.settings import get_settings
from terminator.report_archive_orders import file_identity
from terminator.report_es_archive import JOB, config_matches, grants_for, load, purge_expired
from terminator.report_history import manifest_path


class OrderPoint(BaseModel):
    store: str
    base: int
    complaints: int
    rate: str


class ArchiveOrderView(BaseModel):
    status: Literal["ready", "not_applicable", "not_retained", "not_authorized", "expired", "unavailable"]
    month: str = ""
    metric: str = ""
    points: list[OrderPoint] = Field(default_factory=list)


class ArchiveOrderRow(BaseModel):
    order: str
    day: str
    store: str
    cancelled: bool
    complaint: bool


class OrderPageRequest(BaseModel):
    store: str = Field(default="", max_length=128)
    cohort: Literal["all", "base", "complaints", "cancelled"] = "all"
    page: int = Field(default=1, ge=1, le=10000)


class ArchiveOrderPage(BaseModel):
    page: int
    total: int
    rows: list[ArchiveOrderRow]


_GENERATION = re.compile(r"/api/(?:reports/run|operations/[a-f0-9]{32}/confirm)")
_generation_principal = ContextVar("es_archive_generation_principal", default=None)


def authenticated(scope, capability):
    """Only an upstream trusted ASGI authentication integration may set this.
    HTTP headers, local sockets, and caller-provided claims are not identity.
    """
    from starlette.authentication import AuthCredentials, BaseUser

    user, auth = scope.get("user"), scope.get("auth")
    if not isinstance(user, BaseUser) or not isinstance(auth, AuthCredentials):
        return None
    if not user.is_authenticated or capability not in auth.scopes:
        return None
    try:
        identity = user.identity
    except (NotImplementedError, AttributeError):
        return None
    return identity if isinstance(identity, str) and identity and len(identity) <= 128 else None


class OrderEvidenceGenerationPrincipal:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        principal = None
        path = scope.get("path", "")
        mount = scope.get("root_path", "")
        if mount and path.startswith(mount + "/"):
            path = path[len(mount):]
        if scope["type"] == "http" and scope.get("method") == "POST" and _GENERATION.fullmatch(path):
            principal = authenticated(scope, "dat:archive-orders:capture")
        token = _generation_principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            _generation_principal.reset(token)


def generation_principal():
    return _generation_principal.get()


def evidence_lifespan(data_dir):
    from terminator.analysis.preview_worker import preview_lifespan

    @asynccontextmanager
    async def lifespan(app):
        async def sweep():
            while True:
                await asyncio.to_thread(purge_expired, data_dir)
                await asyncio.sleep(60)

        async with preview_lifespan(app):
            task = asyncio.create_task(sweep())
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    return lifespan


def _point(store, rows):
    base = sum(not row[3] for row in rows)
    complaints = sum(bool(row[4]) for row in rows)
    rate = str((Decimal(complaints) * 100 / base).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)) if base else ""
    return OrderPoint(store=store, base=base, complaints=complaints, rate=rate)


def es_evidence_router(profiles: Path, outputs: Path, data_dir: Path):
    router = APIRouter(prefix="/api/profiles/{profile}/archive-order-evidence")

    def bound(profile, archive, filename, version, request):
        target = target_for(profiles, profile)
        match, file = select_archive(outputs, profile, archive, "html", filename)
        if match.version != version:
            raise HTTPException(409, "成品版本已变化")
        # Serve only the existing exact historical artifact; opening or
        # guessing a report identifier is not an order access grant.
        principal = authenticated(request.scope, "dat:archive-orders:read")
        try:
            directory = outputs.resolve() / archive
            manifest = manifest_path(directory)
            # The existing archive resolver already enforces the same
            # manifest's ownership and approved file membership.
            with manifest.open("rb") as stream:
                raw = stream.read(262_145)
            if len(raw) > 262_144 or manifest.resolve() != manifest:
                return "unavailable", None
            record = json.loads(raw)
            job = record.get("job_id")
            if record.get("profile") != profile or record.get("engine") != "elasticsearch" or record.get("mock") is not False:
                return "not_applicable", None
            if not isinstance(job, str) or not JOB.fullmatch(job):
                return "not_retained", None
            if not (data_dir / "private-es-archive-orders" / (job + ".json")).is_file():
                return "not_retained", None
            # Do not read the private snapshot if the service grant is absent.
            if not principal:
                return "not_authorized", None
            cfg = read_profile(str(target))
            index = cfg["data"].get("es_index") or get_settings().es_index
            matching = {grant.identity: grant for grant in grants_for(target, data_dir)
                        if principal in grant.read_principals and config_matches(grant, cfg, index)}
            if not matching:
                return "not_authorized", None
            value = load(data_dir, job)
            grant = matching.get(value["policy"])
            if not grant or (value["profile"], value["month"], value["archive"], value["metric"]) != (
                profile, grant.month, archive, grant.metric
            ):
                return "not_authorized", None
            if value["expires"] <= time.time():
                return "expired", None
            expected = value["files"].get(file.relative_to(directory).as_posix())
            if not expected:
                return "not_retained", None
            if file_identity(file)[1] != expected:
                return "unavailable", None
            fresh = grants_for(target, data_dir)
            exact, _ = select_archive(outputs, profile, archive, "html", filename)
            if exact.version != version or not any(g.identity == grant.identity and principal in g.read_principals for g in fresh):
                return "not_authorized", None
            if value["expires"] <= time.time():
                return "expired", None
            return "ready", value
        except FileNotFoundError:
            return "not_retained", None
        except (KeyError, ValueError, TypeError, OSError, RuntimeError, ProfileError):
            return "unavailable", None

    @router.get("", response_model=ArchiveOrderView)
    def summary(profile: str, archive: str, filename: str, request: Request, response: Response,
                version: str = Query(pattern=r"^[a-f0-9]{64}$")):
        response.headers["Cache-Control"] = "no-store"
        status, value = bound(profile, archive, filename, version, request)
        if value is None:
            return ArchiveOrderView(status=status)
        rows = value["rows"]
        point = _point("", rows)
        if (point.base, point.complaints) != (value["base"], value["complaints"]):
            return ArchiveOrderView(status="unavailable")
        stores = {}
        for row in rows:
            stores.setdefault(row[2], []).append(row)
        points = [point, *(_point(store, members) for store, members in sorted(stores.items()))]
        return ArchiveOrderView(status="ready", month=value["month"], metric=value["metric"], points=points)

    @router.post("/orders", response_model=ArchiveOrderPage)
    def details(profile: str, archive: str, filename: str, body: OrderPageRequest, request: Request, response: Response,
                version: str = Query(pattern=r"^[a-f0-9]{64}$")):
        response.headers["Cache-Control"] = "no-store"
        store, cohort, page = body.store, body.cohort, body.page
        status, value = bound(profile, archive, filename, version, request)
        if value is None:
            code = {"not_applicable": 404, "not_retained": 410, "expired": 410, "not_authorized": 403, "unavailable": 503}[status]
            raise HTTPException(code, "无权查看该版订单" if code == 403 else "该版历史明细不可用；请保留原成品，不用当前数据替代")
        rows = value["rows"]
        if store and not any(row[2] == store for row in rows):
            raise HTTPException(404, "该版没有这家门店的依据")
        found = [row for row in rows if (not store or store == row[2]) and (
            cohort == "all" or (cohort == "base" and not row[3]) or
            (cohort == "complaints" and row[4]) or (cohort == "cancelled" and row[3])
        )]
        selected = found[(page-1)*50:page*50]
        return ArchiveOrderPage(page=page, total=len(found), rows=[
            ArchiveOrderRow(order=key, day=day, store=shop, cancelled=cancelled, complaint=complaint)
            for key, day, shop, cancelled, complaint in selected
        ])

    return router
