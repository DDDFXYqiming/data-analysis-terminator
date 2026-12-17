from threading import Barrier

from terminator.analysis.metrics.execution import execute_metrics


def test_parallel_distinct_samples_preserve_sort_and_order():
    gate = Barrier(3, timeout=5)
    queries = []

    class Client:
        def search(self, index, body):
            queries.append(body)
            gate.wait()
            return {"hits": {"total": {"value": 8}, "hits": [{"_source": {"x": body["size"]}}]}}

    sort = [{"amount": {"order": "desc"}}]
    metrics = [{"id": f"m{i}", "module": "sample_records", "size": size, "fields": ["x"]}
               for i, size in enumerate([1, 1, 2, 3])]
    metrics[-1]["sort"] = sort
    order = tuple(m["id"] for m in metrics)
    result = execute_metrics(Client(), order, metrics, {"es_index": "sample"})
    assert tuple(result) == order
    assert [result[mid]["rows"][0]["x"] for mid in order] == [1, 1, 2, 3]
    assert {q["size"]: q["sort"] for q in queries} == {1: ["_doc"], 2: ["_doc"], 3: sort}
    assert all(q["track_total_hits"] for q in queries)
