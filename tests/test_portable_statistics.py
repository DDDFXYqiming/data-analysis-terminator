import pytest

from terminator.analysis.portable import AnalysisSpec
from terminator.analysis.portable.query import bind
from terminator.analysis.portable.statistics import columns, compute


def evaluate(measures, rows):
    spec = AnalysisSpec.model_validate({"measures": [{"op": op, "key": op, **args} for op, args in measures.items()]})
    query = bind(spec, {"data_profile": {"field_types": dict(x="number", w="number", a="string", b="string")}})
    source = [((), tuple(row.get(k) for k in columns(query)), 1) for row in rows]
    return compute(query, "measure", source, "duckdb")["values"]


def test_interpolation_and_stable_variance():
    measures = {op: dict(field="x", precision=10) for op in ("var_pop", "var_samp", "stddev_samp", "avg", "min", "max")}
    measures["percentile"] = dict(field="x", percentile=50)
    for offset in (0, 1000000):
        result = evaluate(measures, [dict(x=x + offset) for x in (1, 3, 5)] + [{}])
        assert result["percentile"] == result["avg"] == offset + 3
        assert result["var_pop"] == pytest.approx(8 / 3)
        assert result["var_samp"] == 4 and result["stddev_samp"] == 2
    assert evaluate(measures, [dict(x=0)])["var_samp"] is None
    assert all(v is None for v in evaluate(measures, [{}]).values())
    measures["percentile"]["percentile"] = 90.5
    assert evaluate(measures, [dict(x=0), dict(x=10)])["percentile"] == 9.05


def test_key_boundaries_and_local_filter():
    measures = dict(key_distinct=dict(keys=["a", "b"]), key_missing=dict(keys=["a", "b"]),
                    count={}, present=dict(field="x", where=[dict(field="x", op="gte", value=0)]))
    result = evaluate(measures, [dict(a="a-b", b="c", x=0), dict(a="a", b="b-c", x=-1), dict(a=" ", b="c")])
    assert result == dict(key_distinct=2, key_missing=1, count=3, present=1)


def test_weighted_average_pair_scope():
    measures = {op: dict(field="x", weight="w") for op in ("weighted_avg", "weight_total", "weighted_sum", "pair_missing")}
    rows = [dict(x=80, w=10), dict(x=100, w=15), dict(x=100, w=15), dict(x=20, w=0), dict(w=50)]
    assert evaluate(measures, rows) == dict(weighted_avg=95, weight_total=40, weighted_sum=3800, pair_missing=1)
    assert evaluate(measures, [dict(x=2, w=0)])["weighted_avg"] is None
    with pytest.raises(ValueError, match="负值"):
        evaluate(measures, [dict(x=2, w=-1)])
