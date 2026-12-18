import pytest

from terminator.analysis.portable.definition import AnalysisSpec, Measure
from terminator.analysis.portable.elasticsearch import _check_mapping
from terminator.analysis.portable.query import bind


def _query(operation, field_type):
    return bind(
        AnalysisSpec(measures=[Measure(key="metric", op=operation, field="amount")]),
        {"data_profile": {"field_types": {"amount": field_type}}},
    )


@pytest.mark.parametrize("field_type", ["float", "number"])
@pytest.mark.parametrize("operation", ["sum", "count", "present"])
def test_single_precision_keeps_rejection_with_actionable_message(field_type, operation):
    query = _query(operation, field_type)
    with pytest.raises(ValueError, match=r"「amount」.*单精度.*无法保证与本地同口径") as caught:
        _check_mapping({"amount": {"type": "float"}}, query)
    assert "保留旧索引" in str(caught.value)
    assert "原始表" in str(caught.value)
    assert "keyword" not in str(caught.value)
    # The ES wizard may store the floating-point declaration but creates a
    # genuine double mapping; don't reject that supported case.
    _check_mapping({"amount": {"type": "double"}}, query)


@pytest.mark.parametrize("mapping", [
    {"type": "keyword"},
    {"type": "double", "doc_values": False},
    {"type": "float", "doc_values": False},
])
def test_other_mapping_rejections_keep_the_original_message(mapping):
    with pytest.raises(ValueError, match="keyword 子列") as caught:
        _check_mapping({"amount": mapping}, _query("sum", "float"))
    assert "单精度" not in str(caught.value)
