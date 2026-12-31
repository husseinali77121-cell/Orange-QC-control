"""
core/followup.py
----------------
Rejected runs whose investigation (CAPA) is not closed yet, whatever month they are from.
Pure functions: the pages load the records, and count them the same way.
"""
import re
from typing import Any, Dict, List, Tuple

Run = Tuple[str, str, int]          # (test_id, date, run_number)

# An investigation can't be closed without these: who, why, what was done, and the control run that shows it worked.
REQUIRED_TO_CLOSE = (("responsible_person", "Responsible person"), ("root_cause", "Root cause"),
                     ("corrective_action", "Corrective action"), ("recheck_qc", "Recheck QC result"))


def missing_to_close(capa: Dict[str, Any], before: Dict[str, Any]) -> List[str]:
    """The fields still empty ("-" or "." counts as empty). `before` = what was saved: an investigation that was
    closed with an empty field, before this rule, can still be saved as it is."""
    def empty(c, k):
        return len(re.findall(r"\w", str(c.get(k) or ""))) < 2
    old = before.get("status") == "closed"
    return [label for k, label in REQUIRED_TO_CLOSE if empty(capa, k) and not (old and empty(before, k))]


def group_runs(records: List[Dict[str, Any]]) -> Dict[Run, List[Dict[str, Any]]]:
    """Per-level records back into RUNS. `records` = one branch."""
    runs: Dict[Run, List[Dict[str, Any]]] = {}
    for r in records:
        runs.setdefault((r["test_id"], r["date"], r["run_number"]), []).append(r)
    return runs


def worst_status(recs: List[Dict[str, Any]]) -> str:
    if any(x["overall_status"] == "reject" for x in recs):
        return "reject"
    if any(x["overall_status"] == "warning" for x in recs):
        return "warning"
    return "in_control"


def capa_open(recs: List[Dict[str, Any]]) -> bool:
    """A rejected run needs attention if ANY of its rejected level-records
    has no CAPA yet, or has a CAPA that isn't closed."""
    return any((x.get("capa") or {}).get("status") != "closed"
               for x in recs if x["overall_status"] == "reject")


def open_runs(records: List[Dict[str, Any]]) -> List[Tuple[Run, List[Dict[str, Any]]]]:
    """The rejected runs still to be closed, the oldest first."""
    return sorted(((k, v) for k, v in group_runs(records).items() if capa_open(v)),
                  key=lambda kv: (kv[0][1], kv[0][2], kv[0][0]))
