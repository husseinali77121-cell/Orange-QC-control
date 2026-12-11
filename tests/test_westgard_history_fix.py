"""Dec 2026: history strictly before the run, true R-4s, 4-1s/10x across levels."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import data_manager
from core.models import QCPoint
from core.westgard_engine import evaluate_run, status_by_level, RULE_INFO


def pt(level, d, run, result, mean=100, sd=1):
    return QCPoint(level_id=level, date=d, run_number=run, result=result, mean=mean, sd=sd)


def rec(level, d, run, result, rid=None):
    return {"id": rid or f"{level}-{d}-{run}", "test_id": "GLU", "level_id": level, "branch": "Diamond",
            "date": d, "run_number": run, "result": result, "mean_used": 100, "sd_used": 1}


# ---------------- R-4s ----------------
def test_r4s_range_over_4_but_not_both_beyond_2sd_passes():
    ev = evaluate_run([pt("l1", "2026-08-19", 1, 102.5), pt("l2", "2026-08-19", 1, 98.4)], [])
    assert not any(v.rule_id == "r_4s" for v in ev.violations)
    assert ev.overall_status != "reject"


def test_r4s_one_above_plus2_other_below_minus2_rejects():
    ev = evaluate_run([pt("l1", "2026-08-19", 1, 102.1), pt("l2", "2026-08-19", 1, 97.8)], [])
    assert any(v.rule_id == "r_4s" for v in ev.violations)
    assert ev.overall_status == "reject"


# ---------------- history strictly before the run ----------------
def test_engine_ignores_history_after_the_run():
    later = [pt("l1", "2026-08-25", 1, 102.5)]            # run AFTER the backdated entry
    ev = evaluate_run([pt("l1", "2026-08-10", 1, 102.2)], later)
    assert not any(v.rule_id == "2_2s_across_run" for v in ev.violations)


def test_engine_ignores_same_day_later_run():
    ev = evaluate_run([pt("l1", "2026-08-10", 1, 102.2)], [pt("l1", "2026-08-10", 2, 102.5)])
    assert not any(v.rule_id == "2_2s_across_run" for v in ev.violations)


def test_engine_still_uses_earlier_runs():
    ev = evaluate_run([pt("l1", "2026-08-10", 2, 102.2)], [pt("l1", "2026-08-10", 1, 102.5)])
    assert any(v.rule_id == "2_2s_across_run" for v in ev.violations)


def test_loader_backdated_entry_excludes_later_same_month(monkeypatch):
    month = [rec("l1", "2026-08-03", 1, 100.5), rec("l1", "2026-08-10", 1, 100.5),
             rec("l1", "2026-08-10", 2, 100.5), rec("l1", "2026-08-20", 1, 100.5)]
    monkeypatch.setattr(data_manager, "load_qc_records",
                        lambda m: month if m == "2026-08" else [])
    got = data_manager.load_qc_history_for_level("GLU", "l1", "Diamond", before_date="2026-08-10",
                                                 before_run=2)
    assert [(r["date"], r["run_number"]) for r in got] == [("2026-08-03", 1), ("2026-08-10", 1)]
    got = data_manager.load_qc_history_for_level("GLU", "l1", "Diamond", before_date="2026-08-10")
    assert [(r["date"], r["run_number"]) for r in got] == [("2026-08-03", 1)]


def test_loader_without_before_date_returns_all(monkeypatch):
    month = [rec("l1", "2026-08-03", 1, 100.5), rec("l1", "2026-08-20", 1, 100.5)]
    monkeypatch.setattr(data_manager, "load_qc_records", lambda m: month)
    got = data_manager.load_qc_history_for_level("GLU", "l1", "Diamond", max_months_back=1)
    assert len(got) == 2


def test_runs_on_date(monkeypatch):
    month = [rec("l1", "2026-08-10", 1, 1), rec("l2", "2026-08-10", 2, 1), rec("l1", "2026-08-11", 1, 1)]
    monkeypatch.setattr(data_manager, "load_qc_records", lambda m: month)
    assert data_manager.runs_on_date("GLU", "Diamond", "2026-08-10") == [1, 2]


# ---------------- 4-1s / 10x across levels ----------------
def test_4_1s_across_two_levels_two_runs():
    hist = [pt("l1", "2026-08-18", 1, 101.3), pt("l2", "2026-08-18", 1, 101.5)]
    new = [pt("l1", "2026-08-19", 1, 101.2), pt("l2", "2026-08-19", 1, 101.4)]
    ev = evaluate_run(new, hist)
    assert any(v.rule_id == "4_1s_across_levels" for v in ev.violations)
    assert not any(v.rule_id == "4_1s" for v in ev.violations)
    assert ev.overall_status == "reject"


def test_10x_across_levels_five_runs():
    hist = [pt(lv, f"2026-08-{10 + i:02d}", 1, 100.4) for i in range(4) for lv in ("l1", "l2")]
    new = [pt("l1", "2026-08-19", 1, 100.3), pt("l2", "2026-08-19", 1, 100.2)]
    ev = evaluate_run(new, hist)
    assert any(v.rule_id == "10x_across_levels" for v in ev.violations)


def test_within_level_4_1s_unchanged_and_not_duplicated():
    hist = [pt("l1", f"2026-08-{16 + i:02d}", 1, 101.3) for i in range(3)]
    ev = evaluate_run([pt("l1", "2026-08-19", 1, 101.3)], hist)
    ids = [v.rule_id for v in ev.violations]
    assert "4_1s" in ids and "4_1s_across_levels" not in ids


def test_across_levels_needs_same_side():
    hist = [pt("l1", "2026-08-18", 1, 101.3), pt("l2", "2026-08-18", 1, 98.5)]
    new = [pt("l1", "2026-08-19", 1, 101.2), pt("l2", "2026-08-19", 1, 101.4)]
    ev = evaluate_run(new, hist)
    assert not any(v.rule_id == "4_1s_across_levels" for v in ev.violations)


def test_status_by_level():
    ev = evaluate_run([pt("l1", "2026-08-19", 1, 103.5), pt("l2", "2026-08-19", 1, 100.1)], [])
    v = status_by_level(ev, ["l1", "l2"])
    assert v["l1"] == {"overall_status": "reject", "violated_rules": ["1_3s"]}
    assert v["l2"] == {"overall_status": "in_control", "violated_rules": []}


def test_new_rules_have_ascii_names():
    for rid in ("4_1s_across_levels", "10x_across_levels"):
        RULE_INFO[rid]["name_ascii"].encode("ascii")


# ---------------- delete / batch update (local mode) ----------------
def test_delete_and_update_local(tmp_path, monkeypatch):
    monkeypatch.setattr(data_manager, "LOCAL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_manager, "_github_configured", lambda: False)
    data_manager.append_qc_records("2026-08", [rec("l1", "2026-08-10", 1, 0, "a"),
                                               rec("l2", "2026-08-10", 1, 101, "b")], "x")
    data_manager.update_qc_records("2026-08", {"a": {"result": 100.2}}, "fix", actor="admin")
    r = {x["id"]: x for x in data_manager.load_qc_records("2026-08")}
    assert r["a"]["result"] == 100.2 and r["a"]["audit_events"][0]["old_value"] == 0
    data_manager.delete_qc_record("2026-08", "b", "wrong level", "del", actor="admin")
    assert [x["id"] for x in data_manager.load_qc_records("2026-08")] == ["a"]
    raw = data_manager._local_read_or_default(data_manager._month_path("2026-08"), {})
    assert raw["deleted_records"][0]["record"]["id"] == "b"
