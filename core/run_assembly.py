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


def is_same_press(existing: Dict[str, Any], result: float, operator: str, now: str,
                  seconds: int = 60) -> bool:
    """True when a stored record is what this very button press has just saved: the same
    value, by the same person, moments ago. Saving takes a second or two on GitHub and a
    second tap runs the page again: it answered "already exists, nothing was saved" and
    took the verdict (a REJECT too) off the screen."""
    from datetime import datetime
    try:
        age = (datetime.fromisoformat(now) - datetime.fromisoformat(existing["timestamp"])).total_seconds()
    except (KeyError, TypeError, ValueError):
        return False
    return (0 <= age <= seconds and existing.get("operator") == operator
            and existing.get("result") == result)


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


def verdicts_of_run(records: List[Dict[str, Any]], history: List[Dict[str, Any]],
                     extended_rules: bool = False) -> Dict[str, Dict[str, Any]]:
    """Verdict of each stored record of ONE run, judged again from scratch:
    {record id: {"overall_status", "violated_rules"}}."""
    from core.westgard_engine import evaluate_run, status_by_level
    if not records:
        return {}
    ev = evaluate_run([point_from_record(r) for r in records],
                      [point_from_record(h) for h in history], extended_rules=extended_rules)
    by_level = status_by_level(ev, [r["level_id"] for r in records])
    return {r["id"]: by_level[r["level_id"]] for r in records}


def later_runs_affected(records: List[Dict[str, Any]], after_date: str, after_run: int) -> List[Dict[str, Any]]:
    """Runs AFTER (date, run) whose saved verdict no longer matches the corrected history.

    `records` = every record of one test and branch, as they stand after the correction.
    Nothing is changed: a verdict already acted on stays as it was signed, and the
    person who corrected the value is told which runs to look at again.
    """
    runs: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in records:
        runs.setdefault((r["date"], int(r["run_number"])), []).append(r)
    out = []
    for key in sorted(k for k in runs if k > (after_date, int(after_run))):
        recs = runs[key]
        history = [h for k, hs in runs.items() if k < key for h in hs]
        now = verdicts_of_run(recs, history, any(r.get("extended_rules_enabled") for r in recs))
        changed = [r for r in recs if now[r["id"]]["overall_status"] != r.get("overall_status")]
        if changed:
            out.append({"date": key[0], "run_number": key[1],
                        "was": sorted({r.get("overall_status", "") for r in changed}),
                        "now": sorted({now[r["id"]]["overall_status"] for r in changed})})
    return out
