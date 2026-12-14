from __future__ import annotations

from typing import Any

from elasticsearch import Elasticsearch

from terminator.config.settings import Settings
from terminator.logger import get_logger

logger = get_logger()


def _resolve_loopback(url: str) -> str:
    if "://" not in url:
        return url.replace("localhost", "127.0.0.1", 1)
    scheme, _, rest = url.partition("://")
    host, sep, tail = rest.partition("/")
    if host == "localhost" or host.startswith("localhost:"):
        host = host.replace("localhost", "127.0.0.1", 1)
    return f"{scheme}://{host}{sep}{tail}"


def create_es_client(settings: Settings | None = None) -> Elasticsearch:
    from terminator.config.settings import get_settings

    s = settings or get_settings()

    kwargs: dict[str, Any] = {
        "hosts": [_resolve_loopback(s.es_url)],
        "verify_certs": s.es_verify_certs,
        "request_timeout": 120,
    }

    if s.es_user and s.es_password:
        kwargs["basic_auth"] = (s.es_user, s.es_password)

    if not s.es_verify_certs:
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass

    return Elasticsearch(**kwargs)


def ensure_index(
    es: Elasticsearch,
    index: str,
    mapping_path: str | None = None,
    mapping: dict[str, Any] | None = None,
) -> bool:
    if es.indices.exists(index=index):
        logger.info(f"Index {index} already exists")
        return False

    body = None
    if mapping_path:
        import json
        from pathlib import Path

        p = Path(mapping_path)
        if p.exists():
            body = json.loads(p.read_text(encoding="utf-8"))
    elif mapping:
        body = mapping

    try:
        es.indices.create(index=index, body=body)
        logger.info(f"Created index {index}")
        return True
    except Exception as e:
        logger.error(f"Failed to create index {index}: {e}")
        raise

