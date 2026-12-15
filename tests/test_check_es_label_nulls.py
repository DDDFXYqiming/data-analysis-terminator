import sys
from pathlib import Path
from unittest.mock import Mock


def test_samples_use_only_the_requested_fields(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import check_es_label_nulls as script

    es = Mock()
    es.info.return_value = {"cluster_name": "test"}
    es.count.return_value = {"count": 1}
    es.search.return_value = {"hits": {"hits": [{"_source": {"branch": "北馆", "extra": "未选择"}}]}}
    monkeypatch.setattr(script, "create_es_client", lambda settings: es)
    monkeypatch.setenv("ES_INDEX", "loans")
    monkeypatch.setattr(sys, "argv", [
        "check_es_label_nulls.py", "--label-field", "category", "--label", "文学",
        "--field", "branch", "--field", "author",
    ])

    script.main()

    es.search.assert_called_once_with(
        index="loans", query={"term": {"category": "文学"}}, size=5, _source=["branch", "author"],
    )
    output = capsys.readouterr().out
    assert "北馆" in output and "<缺失>" in output
    assert "未选择" not in output
