from __future__ import annotations

from terminator.api.app import _describe_failure


def test_fielddata_error_is_translated():
    exc = RuntimeError(
        "Metric lib_summary failed: {'root_cause': [{'type': 'illegal_argument_exception', "
        "'reason': 'Fielddata is disabled on [district_name] in [mock_library_loans]. Text fields "
        "are not optimised for operations that require per-document field data like aggregations "
        "and sorting, so these operations are disabled by default. Please use a keyword field "
        "instead.'}], 'type': 'search_phase_execution_exception'}"
    )
    msg = _describe_failure(exc)

    assert "district_name" in msg, "必须说出是哪个字段"
    assert "lib_summary" in msg, "必须说出是哪个指标"
    assert "keyword" in msg, "必须给出可执行的改法"
    assert "{" not in msg, "不能把原始 dict 结构直接甩给用户"
    assert len(msg) < 200, f"应该是一句话，实际 {len(msg)} 字符"


def test_connection_error_is_translated():
    exc = RuntimeError("Connection error ('127.0.0.1', 9200)")
    assert "Elasticsearch" in _describe_failure(exc)


def test_missing_index_is_translated():
    """mock_cafe 实际撞上的：profile 配的索引在 ES 里根本不存在。"""
    exc = RuntimeError(
        "Metric x failed: NotFoundError(404, 'index_not_found_exception', "
        "'no such index [mock_cafe_orders]', mock_cafe_orders, index_or_alias)"
    )
    msg = _describe_failure(exc)
    assert "mock_cafe_orders" in msg, "必须说出是哪个索引"
    assert "索引" in msg


def test_unknown_error_keeps_type_and_truncates():
    """认不出的错误不要硬编成「未知错误」—— 保留类型和原文，截断即可。"""
    exc = ValueError("x" * 900)
    msg = _describe_failure(exc)

    assert msg.startswith("ValueError"), "保留类型，排障时能搜"
    assert len(msg) < 340, "要截断，不能把 900 字符整段塞进响应"

# 说明：这里只测「把异常说成人话」这一半。
# 另一半（接口真的把 mock_reason 带出去、前端真的显示）
# 只在真实运行的页面里验过 —— 用 TestClient 造出来的 mock 不算数。


def test_date_histogram_text_error_is_translated():
    exc = RuntimeError(
        "Metric lib_summary failed: {'root_cause': [{'type': 'illegal_argument_exception', "
        "'reason': 'Field [created_at] of type [text] is not supported for aggregation "
        "[date_histogram]'}], 'type': 'search_phase_execution_exception', "
        "'reason': 'all shards failed', 'phase': 'query', 'grouped': True, 'failed_sh…"
    )
    msg = _describe_failure(exc)

    assert "created_at" in msg, "必须说出是哪个字段"
    assert "lib_summary" in msg, "必须说出是哪个指标"
    assert "{" not in msg, "不能把原始 dict 结构甩给用户"
    assert len(msg) < 260, f"应该是一句话，实际 {len(msg)} 字符"


def test_shard_connection_lost_is_not_reported_as_unreachable():
    """分片间通信断了 ≠ 连不上 ES。

    这条的请求**已经成功到达** ES（否则不会进到 analyze_profile），
    说成「连不上」会让人去查网络和进程，方向完全错。
    """
    exc = RuntimeError(
        "Metric lib_org_dist failed: search_phase_execution_exception: "
        "connection between shard and node lost while computing aggregations"
    )
    msg = _describe_failure(exc)

    assert "连不上" not in msg, f"不该说连不上，实际: {msg}"


def test_query_timeout_is_distinguished_from_unreachable():
    exc = RuntimeError("RequestError: timeout of 30000ms exceeded")
    msg = _describe_failure(exc)

    assert "连不上" not in msg, f"超时不该说连不上，实际: {msg}"
    assert "超时" in msg, "要说清是超时"


def test_real_connection_error_still_says_unreachable():
    """真连不上时还得说连不上 —— 上面两条不能把这条也顺手改没了。"""
    for exc in (
        RuntimeError("ConnectionError(('127.0.0.1', 9200))"),
        RuntimeError("Connection refused"),
        RuntimeError("[WinError 10061] No connection could be made"),
    ):
        msg = _describe_failure(exc)
        assert "连不上" in msg, f"{exc!r} 应该翻成连不上，实际: {msg}"
