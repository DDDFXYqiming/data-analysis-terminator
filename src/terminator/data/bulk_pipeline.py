from __future__ import annotations

from collections import deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import hashlib
import json
import multiprocessing
import os
import sys
from time import monotonic

from elasticsearch.serializer import JSONSerializer

from terminator.logger import get_logger


def _ordered(pool, fn, items, limit):
    pending = deque()
    for item in items:
        pending.append(pool.submit(fn, item))
        if len(pending) >= limit:
            yield pending.popleft().result()
    while pending:
        yield pending.popleft().result()


def _batches(records, derived):
    batch = []
    size = 0
    for record in records:
        batch.append(record)
        size += sum(len(v) for v in record.values() if isinstance(v, str))
        if len(batch) >= 2000 or size >= 2 * 1024**2:
            yield batch, derived
            batch = []
            size = 0
    if batch:
        yield batch, derived


def record_bytes(record, *, default=None):
    return json.dumps(record, ensure_ascii=False, sort_keys=True, default=default, separators=(",", ":")).encode()


def _encode(pair):
    records, derived = pair
    serializer = JSONSerializer()
    encode = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode
    output = []
    start = monotonic()
    for item in records:
        record = derived.apply(item) if derived and derived.rules else item
        try:
            source = encode(record).encode()
            key = hashlib.md5(source).digest()
        except TypeError:
            key = hashlib.md5(record_bytes(record, default=str)).digest()
            source = serializer.dumps(record)
        output.append((key, source))
    return output, monotonic() - start


def encoded_rows(records, derived):
    batches = _batches(records, derived)
    workers = min(4, (os.cpu_count() or 1) // 2)
    if workers < 2 or getattr(sys, "frozen", False) or multiprocessing.current_process().daemon:
        for batch in batches:
            yield from _encode(batch)[0]
        return
    compute = 0.0
    start = monotonic()
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        for rows, elapsed in _ordered(pool, _encode, batches, workers * 2):
            compute += elapsed
            yield from rows
    get_logger().info("ZIP preparation workers=%d cumulative=%.2fs pipeline=%.2fs", workers, compute, monotonic() - start)


def _chunks(actions, chunk_size, max_chunk_bytes):
    lines = bytearray()
    count = 0
    index = None
    for action in actions:
        header = b'{"index":{"_id":"' + action["_id"].encode("ascii") + b'"}}\n'
        body = action["_source"]
        if count and (index != action["_index"] or count >= chunk_size
                      or len(lines) + len(header) + len(body) + 1 > max_chunk_bytes):
            yield index, count, bytes(lines)
            lines.clear()
            count = 0
        index = action["_index"]
        lines.extend(header)
        lines.extend(body)
        lines.append(10)
        count += 1
    if count:
        yield index, count, bytes(lines)


def parallel_bulk(es, actions, *, chunk_size, max_chunk_bytes, thread_count, queue_size):
    def send(batch):
        index, count, payload = batch
        start = monotonic()
        response = es.bulk(index=index, operations=payload, filter_path="errors,took,items.*.status,items.*.error.type")
        items = response["items"]
        if len(items) != count:
            raise RuntimeError("批量写入响应数量与提交行数不一致")
        return items, response.get("took", 0), monotonic() - start

    start = monotonic()
    server = interval = 0.0
    batches = 0
    with ThreadPoolExecutor(max_workers=thread_count) as pool:
        jobs = _chunks(actions, chunk_size, max_chunk_bytes)
        for items, took, seconds in _ordered(pool, send, jobs, thread_count + queue_size):
            batches += 1
            server += took / 1000
            interval += seconds
            for item in items:
                yield 200 <= item["index"]["status"] < 300, item
    get_logger().info("ZIP write requests=%d summed_es=%.2fs summed_http=%.2fs wall=%.2fs",
                      batches, server, interval, monotonic() - start)
