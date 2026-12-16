from __future__ import annotations

import json
import time
from contextlib import ExitStack, closing
from functools import partial
from itertools import chain
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from urllib.parse import quote

from elasticsearch import ApiError, Elasticsearch, NotFoundError, TransportError
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from terminator.config.settings import Settings
from terminator.data import es_client
from terminator.logger import get_logger

logger = get_logger()


class BackupDownload(StreamingResponse):
    media_type = "application/x-ndjson"

    def __init__(self, file: BinaryIO, name: str, count: int):
        self.file = file
        size = file.tell()
        file.seek(0)
        filename = f"{name}_backup_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
        super().__init__(
            iter(partial(file.read, 256 * 1024), b""),
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
                "Content-Length": str(size),
                "X-Backup-Records": str(count),
                "Cache-Control": "no-store",
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        with self.file:
            await super().__call__(scope, receive, send)


def _write_records(es: Elasticsearch, index: str, output: BinaryIO) -> int:
    query = {"query": {"match_all": {}}, "sort": ["_doc"], "size": 1000, "track_total_hits": True}
    count = 0
    with closing(es_client.scroll_pages(es, index, query)) as pages:
        try:
            first = next(pages)
        except NotFoundError as exc:
            raise HTTPException(404, f"索引 {index} 不存在，没有可备份的数据。") from exc
        total = first["hits"]["total"]
        if total["relation"] != "eq":
            raise es_client.IncompleteSearch("inexact total")
        for page in chain((first,), pages):
            if page.get("terminated_early") or page["_shards"]["successful"] != page["_shards"]["total"]:
                raise es_client.IncompleteSearch("partial page")
            for hit in page["hits"]["hits"]:
                if not hit.get("_id") or not isinstance(hit.get("_source"), dict):
                    raise es_client.IncompleteSearch("missing record")
                record = {"_id": hit["_id"], "_source": hit["_source"]}
                output.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
                count += 1
        if count != total["value"]:
            raise es_client.IncompleteSearch("record count mismatch")
    return count


def export_index(name: str, index: str, settings: Settings) -> BackupDownload:
    try:
        with ExitStack() as stack:
            file = stack.enter_context(SpooledTemporaryFile(max_size=8 * 1024 * 1024))
            with closing(es_client.create_es_client(settings)) as es:
                count = _write_records(es, index, file)
            response = BackupDownload(file, name, count)
            stack.pop_all()
            return response
    except (ApiError, TransportError, es_client.IncompleteSearch, OSError, KeyError, TypeError) as exc:
        logger.warning("无法完成索引备份 (%s)", type(exc).__name__)
        raise HTTPException(503, "未能完整导出备份，请检查数据源和临时存储后重试，暂勿重建索引。") from exc
