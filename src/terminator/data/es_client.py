from __future__ import annotations

from collections.abc import Generator
from typing import Any

from elasticsearch import Elasticsearch

from terminator.config.settings import Settings
from terminator.data.es_response_limit import BoundedResponseNode
from terminator.logger import get_logger
from terminator.progress import cleanup_observer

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
        "node_class": BoundedResponseNode,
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



class IncompleteSearch(RuntimeError):
    pass


def check_search_result(response: Any) -> None:
    if error := response.get("error"):
        raise IncompleteSearch(str(error))
    if response.get("timed_out") or response.get("_shards", {}).get("failed"):
        raise IncompleteSearch("Elasticsearch returned incomplete search results")


def exact_hit_count(hits: dict[str, Any]) -> int | None:
    total = hits.get("total")
    if isinstance(total, dict) and total.get("relation") == "eq":
        value = total.get("value")
        if type(value) is not int or value < 0:
            raise IncompleteSearch("Elasticsearch 查询总数无效")
        return value
    return None


def _scroll_hits(page: Any) -> dict[str, Any]:
    check_search_result(page)
    shards = page.get("_shards")
    if page.get("terminated_early") or (shards is not None and shards.get("successful") != shards.get("total")):
        raise IncompleteSearch("Elasticsearch 分页结果不完整")
    return page["hits"]


def scroll_pages(es: Elasticsearch, index: str, body: dict[str, Any]) -> Generator[dict[str, Any], None, None]:
    # Capture the report callback on first use; later pages can run in a worker.
    cleanup = cleanup_observer.get()
    page = es.search(index=index, body=body, scroll="2m")
    scroll_id = page.get("_scroll_id")
    try:
        hits = _scroll_hits(page)
        exact = exact_hit_count(hits)
        total = hits.get("total")
        minimum = total["value"] if isinstance(total, dict) and total.get("relation") == "gte" else 0
        scanned = 0
        while hits["hits"]:
            scanned += len(hits["hits"])
            if exact is not None and scanned > exact:
                raise IncompleteSearch("Elasticsearch 分页数量和查询总数不一致")
            if not page.get("_scroll_id"):
                if scanned != exact:
                    raise IncompleteSearch("Elasticsearch 分页缺少游标，无法确认明细完整")
                yield dict(page)
                return
            yield dict(page)
            page = es.scroll(scroll_id=scroll_id, scroll="2m")
            scroll_id = page.get("_scroll_id") or scroll_id
            hits = _scroll_hits(page)
        if (exact is not None and scanned != exact) or scanned < minimum:
            raise IncompleteSearch("Elasticsearch 分页提前停止，未使用不完整结果")
        if not scanned:
            yield dict(page)
    finally:
        if scroll_id:
            try:
                es.clear_scroll(scroll_id=scroll_id)
            except Exception as exc:
                category = type(exc).__name__
                logger.warning("清理 Elasticsearch 分页失败 (%s)", category)
                if cleanup is not None and getattr(exc, "status_code", None) != 404:
                    cleanup("ES scroll", category)
