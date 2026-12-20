"""
tests/test_run_assembly.py
--------------------------
One QC run = one verdict, even though it is stored per level.

Covers the Dec 2026 fix in QC Entry: when Level 2 of a run is submitted after
Level 1 was already saved, the engine now sees both levels (so 2-2s
within-run / R-4s can fire) and the already-saved level gets its verdict
refreshed. Also covers the monthly-report run counting (a 2-level rejected
run is ONE rejected run).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import QCPoint
from core.quality_summary import LevelSummary
from core.run_assembly import count_runs, merge_run_points, run_key


def rec(level, result, mean=100.0, sd=3.0, date="2026-12-01", run=1, rid=None, status="in_control"):
    return {"id": rid or f"{level}-{date}-{run}", "level_id": level, "date": date, "run_number": run,
            "result": result, "mean_used": mean, "sd_used": sd, "overall_status": status}


def test_merge_includes_previously_saved_levels():
    entered = {"level_2": QCPoint("level_2", "2026-12-01", 1, 218.0, 200.0, 6.0)}
    merged = merge_run_points(entered, [rec("level_1", 107.0)])
    assert set(merged) == {"level_1", "level_2"}
    assert merged["level_1"].result == 107.0
    assert merged["level_1"].mean == 100.0 and merged["level_1"].sd == 3.0


def test_entered_value_wins_over_a_stored_record():
    entered = {"level_1": QCPoint("level_1", "2026-12-01", 1, 101.0, 100.0, 3.0)}
    merged = merge_run_points(entered, [rec("level_1", 150.0)])
    assert merged["level_1"].result == 101.0


def test_merged_run_makes_within_run_rule_fire():
    from core.westgard_engine import evaluate_run
    entered = {"level_2": QCPoint("level_2", "2026-12-01", 1, 218.0, 200.0, 6.0)}  # z=+3
    stored = [rec("level_1", 107.0)]                                              # z=+2.33
    merged = list(merge_run_points(entered, stored).values())
    ev = evaluate_run(merged, [])
    assert any(v.rule_id == "2_2s_within_run" for v in ev.violations)


def test_merge_with_nothing_stored_is_just_the_entered_points():
    entered = {"level_1": QCPoint("level_1", "2026-12-01", 1, 100.0, 100.0, 3.0)}
    assert set(merge_run_points(entered, [])) == {"level_1"}


def test_count_runs_counts_a_two_level_run_once():
    s1 = LevelSummary(test_id="glu", test_name="Glucose", unit="mg/dL", level_id="l1",
                      control_name="L1", n_runs=1, n_reject=1, n_warning=0, lot_number="A",
                      target_mean=100.0, sigma=None, trend=None,
                      run_keys=[run_key("glu", "2026-12-01", 1)],
                      rejected_run_keys=[run_key("glu", "2026-12-01", 1)])
    s2 = LevelSummary(test_id="glu", test_name="Glucose", unit="mg/dL", level_id="l2",
                      control_name="L2", n_runs=1, n_reject=1, n_warning=0, lot_number="A",
                      target_mean=200.0, sigma=None, trend=None,
                      run_keys=[run_key("glu", "2026-12-01", 1)],
                      rejected_run_keys=[run_key("glu", "2026-12-01", 1)])
    assert count_runs([s1, s2]) == {"runs": 1, "rejected_runs": 1}


def test_count_runs_keeps_tests_and_runs_apart():
    s1 = LevelSummary(test_id="glu", test_name="Glucose", unit="", level_id="l1",
                      control_name="L1", n_runs=2, n_reject=0, n_warning=0, lot_number="A",
                      target_mean=100.0, sigma=None, trend=None,
                      run_keys=[run_key("glu", "2026-12-01", 1), run_key("glu", "2026-12-02", 1)])
    s2 = LevelSummary(test_id="creat", test_name="Creatinine", unit="", level_id="l1",
                      control_name="L1", n_runs=1, n_reject=0, n_warning=0, lot_number="B",
                      target_mean=1.0, sigma=None, trend=None,
                      run_keys=[run_key("creat", "2026-12-01", 1)])
    assert count_runs([s1, s2])["runs"] == 3
