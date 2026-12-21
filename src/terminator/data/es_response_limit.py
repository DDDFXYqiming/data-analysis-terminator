"""Bound only opted-in ES response bodies before JSON decoding."""
from contextlib import contextmanager
from contextvars import ContextVar
from types import SimpleNamespace

from elastic_transport import Urllib3HttpNode

_cap = ContextVar("es_response_byte_cap", default=None)


class ResponseLimitExceeded(ValueError):
    """The reader must not continue a PIT if it could not read its latest ID."""


@contextmanager
def limit_response(max_bytes):
    token = _cap.set(max_bytes)
    try:
        yield
    finally:
        _cap.reset(token)


class _BoundedPool:
    def __init__(self, delegate):
        self.delegate = delegate

    def __getattr__(self, key):
        return getattr(self.delegate, key)

    def urlopen(self, *args, **kwargs):
        limit = _cap.get()
        if limit is None:
            return self.delegate.urlopen(*args, **kwargs)
        headers = kwargs["headers"].copy()
        headers["accept-encoding"] = "identity"
        response = self.delegate.urlopen(*args, **{**kwargs, "headers": headers, "preload_content": False})
        complete = False
        try:
            if (response.headers.get("content-encoding") or "identity").lower() != "identity":
                raise ResponseLimitExceeded("ES 中间连接未提供可核对字节上限的分页响应；未返回部分结果")
            claimed = response.headers.get("content-length", "")
            if (claimed.isdecimal() and int(claimed) > limit):
                raise ResponseLimitExceeded("ES 单次明细响应超过读取硬上限；请调低分页行数或缩小范围，未返回部分结果")
            data = response.read(limit + 1, decode_content=False)
            if len(data) > limit:
                raise ResponseLimitExceeded("ES 单次明细响应超过读取硬上限；请调低分页行数或缩小范围，未返回部分结果")
            complete = True
            return SimpleNamespace(headers=response.headers, status=response.status, data=data)
        finally:
            if not complete:
                response.close()
            response.release_conn()


class BoundedResponseNode(Urllib3HttpNode):
    def __init__(self, config):
        super().__init__(config)
        # The standard node still owns credentials, timeouts, TLS and retries.
        self.pool = _BoundedPool(self.pool)
