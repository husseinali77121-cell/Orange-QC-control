"""
core/limits_check.py
--------------------
Does a control lot's mean/SD look mistyped?

Every verdict of the program is a distance from the mean in SDs, so a slipped digit here (SD 30
for 3) makes every later run "in control" and nothing downstream can notice it. Nothing is
refused on suspicion: the page shows the reasons, and an admin confirms the values or corrects them.

Pure logic, no Streamlit / IO. The four numbers below are the laboratory's to change.
"""

from typing import Any, Dict, List, Optional

CV_HIGH = 15.0          # %: a wider SD hides real errors; chemistry controls are mostly 1.5-10
CV_LOW = 1.0            # %: a narrower SD rejects good runs (sodium and chloride come close to it)
MEAN_CHANGE = 25.0      # %: against the lot that this one replaces
CV_CHANGE = 2.0         # times wider or narrower than the lot that this one replaces


def _cv(mean: float, sd: float) -> float:
    return 100 * sd / mean


def suspicious_limits(mean: float, sd: float, previous: Optional[Dict[str, Any]] = None,
                      others: Optional[Dict[str, Dict[str, Any]]] = None) -> List[str]:
    """Reasons to look at these values again; an empty list when nothing stands out.

    previous: {"lot_number", "mean", "sd"} of the lot that is replaced, if there is one.
    others:   {control name: {"mean", "sd"}} of the other levels of the same test.
    """
    if mean <= 0 or sd <= 0:
        return []                       # the page refuses these
    cv = _cv(mean, sd)
    out = []
    if cv > CV_HIGH:
        out.append(f"SD {sd:g} is {cv:.3g}% of the mean {mean:g} (CV above {CV_HIGH:g}%). "
                   "An SD that is too wide accepts wrong results.")
    elif cv < CV_LOW:
        out.append(f"SD {sd:g} is only {cv:.2g}% of the mean {mean:g} (CV below {CV_LOW:g}%). "
                   "An SD that is too narrow rejects good results.")
    for name, o in (others or {}).items():
        if o["mean"] == mean and o["sd"] == sd:
            out.append(f"The mean and SD are the same as {name}.")
        elif previous and abs(o["mean"] - previous["mean"]) > 0.05 * previous["mean"] \
                and abs(mean - o["mean"]) < 0.5 * abs(mean - previous["mean"]):
            out.append(f"The mean {mean:g} is closer to {name} ({o['mean']:g}) than to this level's "
                       f"last lot ({previous['mean']:g}).")
    if previous and previous["mean"] > 0 and previous["sd"] > 0:
        lot = f"lot {previous['lot_number']}"
        change = 100 * (mean - previous["mean"]) / previous["mean"]
        if abs(change) > MEAN_CHANGE:
            out.append(f"The mean moved {change:+.0f}% from {lot} ({previous['mean']:g} to {mean:g}).")
        ratio = cv / _cv(previous["mean"], previous["sd"])
        if ratio >= CV_CHANGE:
            out.append(f"The SD is {ratio:.2g} times wider than in {lot}, relative to the mean "
                       f"({previous['mean']:g} ± {previous['sd']:g} to {mean:g} ± {sd:g}).")
        elif ratio <= 1 / CV_CHANGE:
            out.append(f"The SD is {1/ratio:.2g} times narrower than in {lot}, relative to the mean "
                       f"({previous['mean']:g} ± {previous['sd']:g} to {mean:g} ± {sd:g}).")
    return out


def out_of_order(levels: List[Dict[str, Any]]) -> List[str]:
    """Levels are named low, normal, high: a mean below the level before it may be a swap."""
    return [f"{b['name']} has a mean ({b['mean']:g}) below {a['name']} ({a['mean']:g})."
            for a, b in zip(levels, levels[1:]) if b["mean"] < a["mean"]]


def replaced_version(level, effective_from: str):
    """The lot in force just before `effective_from`, or None."""
    before = [v for v in level.versions if v.effective_from < effective_from]
    return max(before, key=lambda v: v.effective_from) if before else None


def saved_lot_reasons(test, level_id: str, version) -> List[str]:
    """The same check on a lot that is already saved; empty once an admin has confirmed its values."""
    if is_confirmed(test, level_id, version):
        return []
    previous = replaced_version(test.levels[level_id], version.effective_from)
    others = {}
    for other_id, other in test.levels.items():
        v = other.active_version(version.effective_from)
        if other_id != level_id and v:
            others[other.control_name] = v.to_dict()
    return suspicious_limits(version.mean, version.sd, previous.to_dict() if previous else None, others)


def confirmation(level_id: str, version, by: str, at: str) -> Dict[str, Any]:
    """Who looked at these exact values and said that they are right."""
    return {"level_id": level_id, "effective_from": version.effective_from, "lot_number": version.lot_number,
            "mean": version.mean, "sd": version.sd, "by": by, "at": at}


def is_confirmed(test, level_id: str, version) -> bool:
    return any(c.get("level_id") == level_id and c.get("effective_from") == version.effective_from
               and c.get("mean") == version.mean and c.get("sd") == version.sd
               for c in test.limits_confirmed)
