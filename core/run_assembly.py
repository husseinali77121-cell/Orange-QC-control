"""
core/run_assembly.py
--------------------
Helpers for treating a QC *run* as one thing, even though it is stored as one
record per control level.

Why this module exists
----------------------
A two-level run is saved as two QCRecords. Two separate places used to get
that wrong in the same way:

1. QC Entry only evaluated the levels entered in the current submission. If
   Level 1 had already been saved for that run and Level 2 was entered later,
   the within-run rules (2-2s within-run, R-4s) could never fire for that
   run, and Level 1's stored verdict was left stale. `merge_run_points()`
   assembles the whole run so the engine sees every level at once.

2. The monthly PDF summed per-level records and printed the total as
   "QC runs" / "Rejected runs", so a two-level rejected run counted twice
   (the same overstatement app.py had already been fixed for).
   `run_key()` gives the identity used to count distinct runs.

Pure logic, no Streamlit / IO — unit tested in tests/test_run_assembly.py.
"""

from typing import Any, Dict, List

from core.models import QCPoint


def run_key(test_id: str, date: str, run_number: int) -> str:
    """Identity of one run: one test, one date, one run number, any levels."""
    return f"{test_id}|{date}|{int(run_number)}"


def point_from_record(rec: Dict[str, Any]) -> QCPoint:
    """Rebuild the QCPoint a stored record was scored from (its own mean/SD)."""
    return QCPoint(
        level_id=rec["level_id"],
        date=rec["date"],
        run_number=int(rec["run_number"]),
        result=rec["result"],
        mean=rec["mean_used"],
        sd=rec["sd_used"],
        record_id=rec.get("id"),
    )


def merge_run_points(
    entered: Dict[str, QCPoint],
    existing_records: List[Dict[str, Any]],
) -> Dict[str, QCPoint]:
    """All levels of one run, keyed by level_id.

    `entered` (the levels submitted now) wins over a stored record for the
    same level, so a re-submission is never mixed with the older value.
    """
    merged: Dict[str, QCPoint] = {}
    for rec in existing_records or []:
        merged[rec["level_id"]] = point_from_record(rec)
    for level_id, point in (entered or {}).items():
        merged[level_id] = point
    return merged


def count_runs(summaries: List[Any]) -> Dict[str, int]:
    """Distinct run counts across per-level summaries.

    `summaries` are core.quality_summary.LevelSummary objects, which carry
    `run_keys` / `rejected_run_keys` for their own level. A run covering two
    levels appears once here, which is what a report header should say.
    """
    all_runs, rejected_runs = set(), set()
    for s in summaries:
        all_runs.update(s.run_keys)
        rejected_runs.update(s.rejected_run_keys)
    return {"runs": len(all_runs), "rejected_runs": len(rejected_runs)}
