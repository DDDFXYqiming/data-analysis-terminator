"""Count-only, source-bound chapter terminology checks. No sampled rows are returned."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic
from typing import Any

from terminator.analysis.portable.elasticsearch import _check_mapping, _filter
from terminator.analysis.portable.query import primary_query
from terminator.data.es_reuse import observable_revision
from terminator.data.es_snapshot import PointInTime
from terminator.data.query_scope import query_context
from terminator.data.revisions import digest


@dataclass(frozen=True)
class Scope:
    index: str
    query: dict
    stamp: str
    data: dict
    typed: Any = None


def bind_scope(context, definition):
    data = context.get("data_profile") or {}
    index = context.get("es_index")
    if not isinstance(index, str) or not index or index == "_all" or any(c in index for c in "*,?/:\\ "):
        raise ValueError("术语核对需要具体可读索引")
    start, end = context.get("start_date"), context.get("end_date")
    if data.get("row_filters"):
        typed = primary_query({"data_profile": data, "start_date": start, "end_date": end})
        where = _filter(typed)
    else:
        typed = None
        # Do not accept a module's `scope: all` override or caller-provided DSL.
        where = query_context(start, end, data, index)["query"]
    stamp = digest(["chapter-terminology-v1", data, index, where, start, end,
                    definition.id, definition.params, definition.inputs])
    return Scope(index, where, stamp, data, typed)


def allowed_fields(definition, data, defaults):
    explicit = definition.text_list_param("tag_fields")
    field = definition.text_param("content_field", default="content")
    tags = explicit or list(defaults)
    if len(tags) > 8 or len(set(tags)) != len(tags):
        raise ValueError("术语核对最多使用八个不重复的标签列")
    if data.get("connected_read_only") is True:
        declared = data.get("field_types") or {}
        display = data.get("field_roles") or {}
        accessible = {name for name, kind in declared.items()
                      if kind in {"string", "keyword", "text"} and display.get(name) not in {"display"}}
        if field not in accessible or explicit and not set(explicit) <= accessible:
            raise ValueError("候选字段未在本连接方案授权范围内")
        tags = [tag for tag in tags if tag in accessible]
    return field, tags


def assert_access(es, scope: Scope):
    from terminator.api.profile_sources import verify_saved_source

    verify_saved_source(scope.data, es)
    if scope.typed is not None:
        mapping = es.options(request_timeout=3, max_retries=0).indices.get_mapping(
            index=scope.index, expand_wildcards="none")
        if set(mapping) != {scope.index}:
            raise ValueError("无法核对行级范围的具体来源")
        _check_mapping(mapping[scope.index]["mappings"].get("properties") or {}, scope.typed)


class ScopedCounter:
    def __init__(self, snapshot, scope: Scope):
        self.snapshot, self.scope = snapshot, scope
        self.deadline = monotonic() + 20

    def count(self, *, index, query):
        if monotonic() > self.deadline:
            raise TimeoutError("术语计数已到运行时限")
        return self.snapshot.count(index=index, query={"bool": {"filter": [self.scope.query, query]}})


@contextmanager
def current_counter(es, scope: Scope, *, expected=None, prove=False):
    """Use the same snapshot for all checks, and verify permission/version before returning."""
    assert_access(es, scope)
    bounded = es.options(request_timeout=4, max_retries=0)
    before = observable_revision(es, scope.index, index_local=True) if prove or expected else None
    if expected is not None and expected != before:
        raise ValueError("数据版本或授权已变化，不能补核旧段落")
    with PointInTime(bounded, scope.index) as snapshot:
        counter = ScopedCounter(snapshot, scope)
        yield counter, before
        snapshot.check()
        assert_access(es, scope)
        if before is not None and observable_revision(es, scope.index, index_local=True) != before:
            raise ValueError("核对期间数据版本或授权变化，未沿用原判定")
