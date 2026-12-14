"""FastAPI 薄壳：把 CLI 能力暴露成 HTTP 接口，不改动原有业务链路。"""

from terminator.api.app import app, create_app

__all__ = ["app", "create_app"]
