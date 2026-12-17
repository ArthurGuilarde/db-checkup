"""Comparação do estado da tabela antes e depois da manutenção."""

from __future__ import annotations

from dbcheckup.interventions.maintenance import compare

State = dict[str, str | int | None]


def test_compare_marks_each_field_that_changed() -> None:
    before: State = {"last_analyze": None, "n_dead_tup": 40, "n_live_tup": 100}
    after: State = {"last_analyze": "2026-12-16T10:00:00", "n_dead_tup": 40, "n_live_tup": 100}
    report = compare("analyze", "postgresql", ("public", "orders"), before, after)
    assert report["available"] is True
    assert report["changed"] == 1
    by_field = {c["field"]: c for c in report["changes"]}
    assert by_field["last_analyze"] == {
        "field": "last_analyze",
        "before": None,
        "after": "2026-12-16T10:00:00",
        "changed": True,
    }
    assert by_field["n_dead_tup"]["changed"] is False


def test_compare_with_nothing_changed() -> None:
    state: State = {"stats_n_rows": 10, "data_free": 0}
    report = compare("analyze", "mysql", ("shop", "orders"), state, dict(state))
    assert report["available"] is True
    assert report["changed"] == 0


def test_compare_without_a_state_is_unavailable() -> None:
    report = compare("vacuum", "postgresql", ("public", "gone"), None, {"n_dead_tup": 0})
    assert report["available"] is False
    assert report["changes"] == []
