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


def expected_levels(definition: Dict[str, Any], date: str) -> Dict[str, str]:
    """{level_id: control name} of every level a run of this test needs on `date`:
    the levels that have a control lot in force on that day."""
    out = {}
    for lid, lvl in (definition.get("levels") or {}).items():
        if any(v.get("effective_from", "") <= date for v in lvl.get("versions", [])):
            out[lid] = lvl.get("control_name", lid)
    return out


def missing_levels(expected: Dict[str, str], records: List[Dict[str, Any]]) -> Dict[str, str]:
    """Levels of one run that have no result yet. A run is complete, and its verdict can release
    patient results, only when this is empty: 2-2s within-run and R-4s need every level."""
    have = {r["level_id"] for r in records}
    return {lid: name for lid, name in expected.items() if lid not in have}


def split_pairs(records: List[Dict[str, Any]], expected: Dict[str, str]) -> List[Dict[str, Any]]:
    """One run saved in halves: two consecutive runs of the same day, each short of a level, that
    complete each other. Until Dec 2026 QC Entry numbered a level entered on its own as a new run,
    so the within-run rules never saw both levels.

    `records` = every record of one test and branch. Nothing is changed: returns what the two
    halves say TOGETHER, for the person who signs the QC to look at.
    """
    from core.westgard_engine import evaluate_run
    runs: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in records:
        runs.setdefault((r["date"], int(r["run_number"])), []).append(r)
    out, keys, used = [], sorted(runs), set()
    for first, second in zip(keys, keys[1:]):
        a, b = runs[first], runs[second]
        levels_a, levels_b = {r["level_id"] for r in a}, {r["level_id"] for r in b}
        if first[0] != second[0] or first in used or levels_a & levels_b:
            continue
        if not missing_levels(expected, a) or missing_levels(expected, a + b):
            continue
        used.add(second)
        history = [point_from_record(h) for k in keys if k < first for h in runs[k]]
        together = evaluate_run([point_from_record(r) for r in a + b], history,
                                extended_rules=any(r.get("extended_rules_enabled") for r in a + b))
        order = {"in_control": 0, "warning": 1, "reject": 2}
        was = max((r.get("overall_status", "in_control") for r in a + b), key=lambda v: order.get(v, 0))
        out.append({"date": first[0], "runs": (first[1], second[1]), "was": was,
                    "together": together.overall_status, "rules": sorted({v.rule_id for v in together.violations})})
    return out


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
