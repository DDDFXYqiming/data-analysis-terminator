"""Ownership and lifecycle for user-visible formal report jobs (process local)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

from terminator.progress import PreviewCancelled

ACTIVE = ("queued", "running", "cancelling")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _principal(request):
    # Trust only a principal installed by server-side authentication middleware.
    user = request.scope.get("user")
    if user is None or not user.is_authenticated:
        return None
    try:
        identity = user.identity
    except (AttributeError, NotImplementedError):
        identity = getattr(user, "username", None)
    # A display name isn't proof of an account. Leave legacy job status
    # readable, but never grant stop under an unverifiable authenticated user.
    if not isinstance(identity, (str, int)) or not str(identity):
        return False
    return _digest(str(identity))


@dataclass(frozen=True)
class Owner:
    signature: str
    principal: str | None | bool

    @staticmethod
    def cookie(job_id: str) -> str:
        return f"dat_report_stop_{job_id}"

    @classmethod
    def create(cls, request):
        secret = secrets.token_urlsafe(32)
        return cls(_digest(secret), _principal(request)), secret

    def matches(self, request, job_id: str) -> bool:
        received = request.cookies.get(self.cookie(job_id), "")
        return (len(received) == 43 and self.principal is not False and self.principal == _principal(request)
                and hmac.compare_digest(self.signature, _digest(received)))

    @classmethod
    def set_cookie(cls, request, response, job_id: str, secret: str) -> None:
        response.set_cookie(cls.cookie(job_id), secret, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", path=f"/api/reports/jobs/{job_id}")


def source_scope(target, source: dict) -> str:
    from terminator.config.settings import get_settings
    from terminator.data.auxiliary_evidence import connection_stamp
    from terminator.data.revisions import digest
    from terminator.data.source import local

    settings = get_settings()
    connection = None if local(source) else [
        connection_stamp(settings), settings.es_index, settings.es_profile_bind_index,
    ]
    return digest([str(target.resolve()), source, connection])


def stopped(job: dict) -> None:
    now = time.time()
    job.update(status="cancelled", finishedAt=now, updatedAt=now, error=None, outputs=[])
    job["logs"].append("本次生成已停止，既有成品和数据未修改")


def request_stop(job: dict) -> None:
    """Called under the same lock as the publication decision."""
    if job["status"] not in ("queued", "running"):
        return
    job["stopRequestedAt"] = time.time()
    if job["status"] == "queued":
        stopped(job)
    else:
        job.update(status="cancelling", updatedAt=job["stopRequestedAt"])
        job["logs"].append("已请求停止，等待当前步骤退出并清理")


def checkpoint(job: dict) -> None:
    if job["status"] in ("cancelling", "cancelled"):
        raise PreviewCancelled("本次报告生成已请求停止")
