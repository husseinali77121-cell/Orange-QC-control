"""
tests/test_data_manager_loading.py
----------------------------------
The report / Sigma pages ask for overlapping month windows and QC Entry needs
the history of every control level. In GitHub mode each month file is an HTTP
round-trip, so reading the same month twice is real waiting on every render.
These tests pin "one read per month" and that the multi-level scan returns
exactly what the single-level loader returns.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import data_manager


def rec(level, d, run=1, result=100.0, test="GLU", branch="Diamond"):
    return {"id": f"{level}-{d}-{run}", "test_id": test, "level_id": level, "branch": branch,
            "date": d, "run_number": run, "result": result, "mean_used": 100.0, "sd_used": 1.0}


def test_load_qc_records_by_month_reads_each_month_once(monkeypatch):
    calls = []
    data = {"2026-10": [rec("l1", "2026-10-01")], "2026-11": [rec("l1", "2026-11-01")]}

    def fake_load(m):
        calls.append(m)
        return data.get(m, [])

    monkeypatch.setattr(data_manager, "load_qc_records", fake_load)
    got = data_manager.load_qc_records_by_month(["2026-11", "2026-10", "2026-11"])
    assert calls == ["2026-11", "2026-10"]
    assert set(got) == {"2026-10", "2026-11"}


def test_multi_level_history_contains_everything_the_single_level_loader_returns(monkeypatch):
    months = {
        "2026-12": [rec("l1", "2026-12-10"), rec("l2", "2026-12-10"),
                    rec("l1", "2026-12-11"), rec("l1", "2026-12-11", run=2)],
        "2026-11": [rec("l1", "2026-11-10"), rec("l2", "2026-11-10")],
        "2026-10": [rec("l1", "2026-10-10")],
        "2026-09": [rec("l1", "2026-09-10")],
        "2026-08": [rec("l1", "2026-08-10")],
        "2026-07": [rec("l1", "2026-07-10")],
        "2026-06": [rec("l1", "2026-06-10")],
    }
    monkeypatch.setattr(data_manager, "load_qc_records", lambda m: months.get(m, []))

    kwargs = dict(before_date="2026-12-11", before_run=2, min_points=3, max_months_back=12)
    multi = data_manager.load_qc_history_for_levels("GLU", ["l1", "l2"], "Diamond", **kwargs)
    for level in ("l1", "l2"):
        single = data_manager.load_qc_history_for_level("GLU", level, "Diamond", **kwargs)
        multi_keys = [(r["date"], r["run_number"]) for r in multi[level]]
        single_keys = [(r["date"], r["run_number"]) for r in single]
        # The shared scan may go back further (it stops when EVERY level has
        # enough points), never less far: the newest points must agree exactly.
        assert set(single_keys) <= set(multi_keys)
        assert multi_keys[-len(single_keys):] == single_keys
        assert multi_keys == sorted(multi_keys)


def test_multi_level_history_reads_each_month_once(monkeypatch):
    calls = []
    months = {"2026-12": [rec("l1", "2026-12-10"), rec("l2", "2026-12-10")]}

    def fake_load(m):
        calls.append(m)
        return months.get(m, [])

    monkeypatch.setattr(data_manager, "load_qc_records", fake_load)
    data_manager.load_qc_history_for_levels("GLU", ["l1", "l2"], "Diamond",
                                            before_date="2026-12-11", before_run=1,
                                            min_points=1, max_months_back=3)
    assert len(calls) == len(set(calls)), f"a month was read twice: {calls}"


def test_multi_level_history_stops_on_empty_streak(monkeypatch):
    calls = []
    monkeypatch.setattr(data_manager, "load_qc_records",
                        lambda m: (calls.append(m), [])[1])
    got = data_manager.load_qc_history_for_levels("GLU", ["l1"], "Diamond",
                                                  before_date="2026-12-11", before_run=1,
                                                  min_points=15, max_months_back=36,
                                                  max_empty_streak=6)
    assert got == {"l1": []}
    assert len(calls) == 6
