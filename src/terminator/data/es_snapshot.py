"""One Elasticsearch point in time for a metric run. Never reopens a lost view."""
from __future__ import annotations

import json
from dataclasses import dataclass
from threading import Event, Lock, Thread
from time import monotonic

from elasticsearch import ApiError, TransportError

from terminator.data.es_client import IncompleteSearch, exact_hit_count
from terminator.data.es_response_limit import limit_response
from terminator.logger import get_logger
from terminator.progress import cleanup_observer

logger = get_logger()
KEEP_ALIVE = "2m"
HEARTBEAT_SECONDS = 30


class SnapshotLost(IncompleteSearch):
    """The task must restart; a new PIT cannot be substituted for this view."""


@dataclass
class PageBudget:
    """One native intake reader: JSON byte budget for pages admitted to collectors."""
    max_rows: int
    page_bytes: int
    row_bytes: int
    wait: float = 0.0
    retries: int = 0
    peak_bytes: int = 0

    def __post_init__(self):
        self.size = min(self.max_rows, 256)

    def accept(self, rows: list[dict]) -> bool:
        if not rows:
            return True
        if len(rows) > self.size:
            raise IncompleteSearch("ES 分页返回超出请求行数；未返回部分结果")
        weight = 0
        for row in rows:
            # Account for ES hit fields as well as the exact projected values.
            # Measure one hit at a time, never by re-encoding the entire page.
            encoded = len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
            if encoded > min(self.row_bytes, self.page_bytes):
                raise IncompleteSearch("单条 ES 明细超出入库读取字节预算；请调整部署预算或统计范围，未返回部分结果")
            weight += encoded
        if weight > self.page_bytes:
            # Same PIT and previous accepted cursor; no consumed record is replayed.
            self.retries += 1
            self.size = max(1, min(self.size - 1, self.size // 2, self.page_bytes * len(rows) // weight))
            return False
        self.peak_bytes = max(self.peak_bytes, weight)
        self.size = max(1, min(self.max_rows, self.page_bytes * len(rows) * 9 // (10 * weight)))
        return True


class PointInTime:
    def __init__(self, client, index: str):
        if not index or index == "_all" or any(c in index for c in "*,?/:\\ "):
            raise ValueError("ES 数据快照需要方案绑定的单个索引")
        self.client = client
        self.index = index
        self._id = None
        self._lock = Lock()
        self._stop = Event()
        self._worker = None
        self._lost = None
        self._started = False

    @property
    def is_open(self) -> bool:
        return self._id is not None

    def __enter__(self):
        if self._started:
            raise RuntimeError("同一 ES 快照不能重新打开")
        self._started = True
        try:
            # ES 8.15 rejects a partial-results argument when opening a PIT
            # and always requires all shards. Newer ES defaults to the same
            # strict behavior; subsequent searches still explicitly disallow partial results.
            reply = self.client.open_point_in_time(index=self.index, keep_alive=KEEP_ALIVE)
        except (ApiError, TransportError) as exc:
            raise IncompleteSearch(f"建立 ES 数据快照失败（{_category(exc)}）；请检查数据连接后重新运行") from None
        self._id = reply.get("id")
        if not self._id or reply.get("_shards", {}).get("failed"):
            self._close()
            raise IncompleteSearch("未能建立完整的 Elasticsearch 数据快照")
        self._worker = Thread(target=self._keep_alive, name="es-metric-snapshot", daemon=True)
        try:
            self._worker.start()
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(self, *_):
        self._stop.set()
        if self._worker is not None:
            self._worker.join()
        self._close()

    def _close(self):
        # Detach before attempting cleanup: double close must not send a new
        # request or mask the exception that unwound the caller.
        pit, self._id = self._id, None
        if not pit:
            return
        try:
            _bounded(self.client).close_point_in_time(id=pit)
        except Exception as exc:
            if getattr(exc, "status_code", None) != 404:
                category = _category(exc)
                logger.warning("清理 ES 数据快照失败（%s）；将按原有效期回收", category)
                if (cleanup := cleanup_observer.get()) is not None:
                    cleanup("ES PIT", category)

    def _check(self):
        if self._lost:
            raise SnapshotLost(self._lost)
        if not self._id:
            raise SnapshotLost("ES 数据快照已结束；请重新运行整个任务")

    def check(self):
        with self._lock:
            self._check()

    def search(self, body: dict, *, phase: str, request_timeout: int | None = None):
        # ES may rotate the ID in any response. A page, optional observation
        # and keepalive must use and advance it serially.
        with self._lock:
            self._check()
            client = _bounded(self.client, request_timeout) if request_timeout is not None else self.client
            try:
                page = client.search(
                    body={**body, "pit": {"id": self._id, "keep_alive": KEEP_ALIVE}},
                    allow_partial_search_results=False,
                )
            except (ApiError, TransportError) as exc:
                status = getattr(exc, "status_code", None)
                if status == 404:
                    self._lost = f"ES 数据快照失效（{phase}）；未切换到新视图，请重新运行整个任务"
                    raise SnapshotLost(self._lost) from None
                raise IncompleteSearch(f"ES 数据快照读取失败（{phase}，{_category(exc)}）") from None
            self._id = page.get("pit_id") or self._id
            if page.get("error") or page.get("timed_out") or page.get("_shards", {}).get("failed"):
                raise IncompleteSearch(f"ES 数据快照未返回完整结果（{phase}）")
            return {key: value for key, value in page.items() if key != "pit_id"}

    def _keep_alive(self):
        while not self._stop.wait(HEARTBEAT_SECONDS):
            try:
                self.search({"size": 0, "track_total_hits": False, "query": {"match_none": {}}},
                            phase="快照续租", request_timeout=5)
            except Exception as exc:
                with self._lock:
                    if not self._lost:
                        self._lost = f"ES 数据快照续租失败（{_category(exc)}）；请重新运行整个任务"
                    reason = self._lost
                logger.warning("%s", reason)
                return

    def _require_index(self, index: str):
        if index != self.index:
            raise ValueError("不能通过报告数据快照读取未绑定的索引")

    def read(self, *, index: str, body: dict):
        self._require_index(index)
        return self.search(body, phase="原生指标查询")

    def count(self, *, index: str, query: dict):
        self._require_index(index)
        page = self.search({"size": 0, "query": query, "track_total_hits": True}, phase="原生指标计数")
        exact = exact_hit_count(page["hits"])
        if page.get("terminated_early") or exact is None:
            raise IncompleteSearch("ES 数据快照的原生计数不精确")
        return {"count": exact, "_shards": page.get("_shards", {})}

    def field_mapping(self, *, index: str, fields):
        # Mapping is metadata, not document contents. Only this already
        # supported read is exposed to native modules, not the raw client.
        self._require_index(index)
        return self.client.indices.get_field_mapping(index=index, fields=fields)

    def pages(self, body: dict, *, budget: PageBudget | None = None, checkpoint=None):
        """Native record scans under the same snapshot as portable queries."""
        sort = body.get("sort") or []
        sort = [sort] if isinstance(sort, (str, dict)) else list(sort)
        query = {**body, "sort": [*sort, {"_shard_doc": "asc"}], "track_total_hits": True}
        exact = None
        scanned = 0
        while True:
            if budget is None:
                page = self.search(query, phase="明细分页")
            else:
                query["size"] = budget.size
                started = monotonic()
                try:
                    # Read the complete response to capture rotated PIT IDs
                    # while under the hard cap; never retry a cut-off response.
                    with limit_response(budget.page_bytes * 2 + 64 * 1024):
                        page = self.search(query, phase="明细分页", request_timeout=30)
                finally:
                    budget.wait += monotonic() - started
            shards = page.get("_shards")
            hits = page["hits"]
            if (page.get("terminated_early")
                    or (shards is not None and shards.get("successful") != shards.get("total"))):
                raise IncompleteSearch("ES 数据快照的明细分页不完整")
            total = exact_hit_count(hits)
            if total is None or (exact is not None and total != exact):
                raise IncompleteSearch("ES 数据快照的明细总数不确切或发生变化")
            exact = total
            if budget is not None and not budget.accept(hits["hits"]):
                del page, hits
                if checkpoint is not None:
                    checkpoint()
                continue
            scanned += len(hits["hits"])
            if scanned > exact or not hits["hits"] and scanned != exact:
                raise IncompleteSearch("ES 数据快照的明细分页未覆盖全部记录")
            yield dict(page)
            if scanned == exact:
                return
            cursor = hits["hits"][-1].get("sort")
            if not isinstance(cursor, list) or len(cursor) != len(query["sort"]) or cursor == query.get("search_after"):
                raise IncompleteSearch("ES 数据快照的明细分页游标无效")
            query["search_after"] = cursor


def _bounded(client, seconds=5):
    options = getattr(client, "options", None)
    return options(request_timeout=seconds, max_retries=0) if options else client


def _category(exc):
    status = getattr(exc, "status_code", None)
    return f"HTTP {status}" if type(status) is int else type(exc).__name__
