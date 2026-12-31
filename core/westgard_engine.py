"""
core/westgard_engine.py
------------------------
A real Westgard multirule QC engine — not a single-point z-score lookup.

It distinguishes:
  - WITHIN-RUN rules: compare different control LEVELS run together on the
    same run (2_2s within-run, R_4s). These need >=2 levels in the same run.
  - ACROSS-RUN rules: compare consecutive results of the SAME level over
    time (1_3s, 2_2s across-run, 4_1s, 10x, and optional extended rules).

Every rule carries a clinical-style verdict: status (warning/reject),
error type (random/systematic/trend), interpretation, and recommended
action — so the UI never just prints a rule code with no context.

This module has NO Streamlit / GitHub / IO dependency on purpose, so it can
be unit tested in isolation (see tests/test_westgard_engine.py).
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional
from itertools import combinations

from core.models import QCPoint

# Bump this whenever RULE_INFO logic changes in a way that could change a
# verdict. Stored on every QCRecord so historical results stay auditable
# even if the rule set is revised later (see review point P1 "rule
# configuration not stored with the record").
ENGINE_VERSION = "1.4.0"   # 1.4.0: counting starts again on a new control lot and after a corrective action; 1.3.0: a result ON a limit does not violate it; 1.2.0: R-4s = one level >+2SD AND another <-2SD; 4-1s/10x also across levels; history strictly before the run


# ---------------------------------------------------------------------------
# Rule catalogue (data-driven, easy to extend / edit with Dr. Tarek's sign-off)
#
# `name` is the pretty Unicode label used in the Streamlit UI and on the
# Matplotlib chart (both render Unicode fine). `name_ascii` is the
# PDF-safe / CSV-safe plain-text label — fpdf2's core fonts (and some CSV
# viewers) choke on subscript digits and combining marks, so we keep an
# explicit ASCII fallback instead of trying to transliterate on the fly.
# ---------------------------------------------------------------------------

RULE_INFO: Dict[str, Dict[str, str]] = {
    "1_2s": {
        "name": "1\u2082s",
        "name_ascii": "1-2s",
        "status": "warning",
        "error_type": "Screening / trigger rule",
        "interpretation": "One control result exceeded the mean \u00b12SD. "
                           "This rule alone does NOT reject the run — it is a trigger "
                           "to check the other rules before releasing results.",
        "action": "Inspect the other Westgard rules. If none of them are violated, "
                   "the run may be accepted; document the observation and watch the trend.",
    },
    "1_3s": {
        "name": "1\u2083s",
        "name_ascii": "1-3s",
        "status": "reject",
        "error_type": "Random error",
        "interpretation": "One control result exceeded the mean \u00b13SD.",
        "action": "REJECT the run. Do not release patient results. Repeat the control. "
                   "Investigate pipetting, bubbles, mixing, sample/reagent handling, or a "
                   "one-off instrument glitch.",
    },
    "2_2s_within_run": {
        "name": "2\u2082s (within-run)",
        "name_ascii": "2-2s (within-run)",
        "status": "reject",
        "error_type": "Systematic error",
        "interpretation": "Two different control levels in the SAME run both exceeded "
                           "\u00b12SD on the SAME side of their means.",
        "action": "REJECT the run. Investigate calibration, reagent lot, or an instrument bias "
                   "affecting the whole measuring range.",
    },
    "2_2s_across_run": {
        "name": "2\u2082s (across-run)",
        "name_ascii": "2-2s (across-run)",
        "status": "reject",
        "error_type": "Systematic error",
        "interpretation": "This control level exceeded \u00b12SD on the SAME side in two "
                           "consecutive runs.",
        "action": "REJECT the run. Investigate calibration drift, reagent lot change, or "
                   "instrument bias for this analyte.",
    },
    "r_4s": {
        "name": "R\u2084s",
        "name_ascii": "R-4s",
        "status": "reject",
        "error_type": "Random error",
        "interpretation": "Within this run one control level exceeded +2SD and another level "
                           "exceeded \u22122SD (opposite sides).",
        "action": "REJECT the run. Investigate pipetting precision, air bubbles, incomplete "
                   "mixing, or contamination of one of the controls.",
    },
    "4_1s": {
        "name": "4\u2081s",
        "name_ascii": "4-1s",
        "status": "reject",
        "error_type": "Systematic error",
        "interpretation": "Four consecutive results for this level exceeded \u00b11SD on the "
                           "same side of the mean.",
        "action": "REJECT the run. Investigate calibration drift, reagent deterioration, or "
                   "a slow instrument bias — recalibrate if confirmed.",
    },
    "4_1s_across_levels": {
        "name": "4\u2081s (across levels)",
        "name_ascii": "4-1s (across levels)",
        "status": "reject",
        "error_type": "Systematic error",
        "interpretation": "Four consecutive control results (both levels, over the last runs) exceeded "
                           "\u00b11SD on the same side of their means.",
        "action": "REJECT the run. Investigate calibration drift, reagent deterioration, or "
                   "a slow instrument bias \u2014 recalibrate if confirmed.",
    },
    "10x_across_levels": {
        "name": "10x\u0304 (across levels)",
        "name_ascii": "10x (across levels)",
        "status": "reject",
        "error_type": "Systematic error",
        "interpretation": "Ten consecutive control results (both levels, over the last runs) fell on "
                           "the same side of their means.",
        "action": "REJECT the run. Strong evidence of a systematic shift \u2014 check reagent "
                   "lot/expiry, calibration, and consider recalibration.",
    },
    "10x": {
        "name": "10x\u0304",
        "name_ascii": "10x",
        "status": "reject",
        "error_type": "Systematic error",
        "interpretation": "Ten consecutive results for this level fell on the same side of "
                           "the mean (regardless of magnitude).",
        "action": "REJECT the run. Strong evidence of a systematic shift — check reagent "
                   "lot/expiry, calibration, and consider recalibration.",
    },
    "8x": {
        "name": "8x\u0304",
        "name_ascii": "8x",
        "status": "reject",
        "error_type": "Systematic error (extended rule)",
        "interpretation": "Eight consecutive results for this level fell on the same side "
                           "of the mean.",
        "action": "REJECT the run. Investigate systematic shift (extended multirule — "
                   "enable only if your QC SOP specifies N=8/9/12 rules).",
    },
    "9x": {
        "name": "9x\u0304",
        "name_ascii": "9x",
        "status": "reject",
        "error_type": "Systematic error (extended rule)",
        "interpretation": "Nine consecutive results for this level fell on the same side "
                           "of the mean.",
        "action": "REJECT the run. Investigate systematic shift.",
    },
    "12x": {
        "name": "12x\u0304",
        "name_ascii": "12x",
        "status": "reject",
        "error_type": "Systematic error (extended rule)",
        "interpretation": "Twelve consecutive results for this level fell on the same side "
                           "of the mean.",
        "action": "REJECT the run. Investigate systematic shift.",
    },
    "7T": {
        "name": "7T",
        "name_ascii": "7T",
        "status": "reject",
        "error_type": "Trend",
        "interpretation": "Seven consecutive results for this level are steadily trending "
                           "in the same direction (up or down).",
        "action": "REJECT the run. Investigate progressive reagent deterioration, calibrator "
                   "instability, or light source/lamp aging.",
    },
}


@dataclass
class RuleViolation:
    rule_id: str
    rule_name: str
    rule_name_ascii: str
    status: str                      # "warning" | "reject"
    scope: str                       # "within_run" | "across_run"
    levels_involved: List[str]
    error_type: str
    interpretation: str
    action: str


@dataclass
class RunEvaluation:
    overall_status: str              # "in_control" | "warning" | "reject"
    violations: List[RuleViolation] = field(default_factory=list)
    per_level_z: Dict[str, float] = field(default_factory=dict)

    def summary_line(self) -> str:
        if self.overall_status == "reject":
            names = ", ".join(v.rule_name for v in self.violations if v.status == "reject")
            return f"REJECT — {names}"
        if self.overall_status == "warning":
            names = ", ".join(v.rule_name for v in self.violations)
            return f"WARNING — {names}"
        return "IN CONTROL"


def beyond(z: float, limit: float) -> bool:
    """Westgard's rules are written "exceeds the limit": a control lying exactly on
    mean +/- 2SD or 3SD is inside it. The tolerance absorbs binary rounding, so
    0.9 against 0.6 +/- 0.1 is exactly 3SD and not 3.0000000000000004."""
    return abs(z) > limit + 1e-9


def _same_side(z_values: List[float]) -> bool:
    """True if all z-scores are on the same side of the mean (all >0 or all <0)."""
    if not z_values:
        return False
    if any(z == 0 for z in z_values):
        return False
    signs = {z > 0 for z in z_values}
    return len(signs) == 1


def _consecutive_same_side(series_z: List[float], n: int) -> bool:
    if len(series_z) < n:
        return False
    return _same_side(series_z[-n:])


def _is_trend(series_z: List[float], n: int = 7) -> Optional[str]:
    """Return 'up' / 'down' if the last n points are strictly monotonic, else None."""
    if len(series_z) < n:
        return None
    window = series_z[-n:]
    if all(window[i] < window[i + 1] for i in range(len(window) - 1)):
        return "up"
    if all(window[i] > window[i + 1] for i in range(len(window) - 1)):
        return "down"
    return None


def rule_display_name(rule_id: str, ascii_safe: bool = False) -> str:
    """Look up a display name for a stored rule_id without re-running the
    engine — used by History/Levey-Jennings/Reports pages, which must show
    the SAME verdict that was computed (and persisted) at entry time
    rather than recomputing it (see architecture note in README)."""
    info = RULE_INFO.get(rule_id)
    if not info:
        return rule_id
    return info["name_ascii"] if ascii_safe else info["name"]


def _make_violation(rule_id: str, scope: str, levels: List[str]) -> RuleViolation:
    info = RULE_INFO[rule_id]
    return RuleViolation(
        rule_id=rule_id,
        rule_name=info["name"],
        rule_name_ascii=info["name_ascii"],
        status=info["status"],
        scope=scope,
        levels_involved=levels,
        error_type=info["error_type"],
        interpretation=info["interpretation"],
        action=info["action"],
    )


def counted_history(new_points: List[QCPoint], history: List[QCPoint]):
    """The earlier results that the across-run rules may count together with this run.

    Two things start a new series:
      - another control lot (or another mean/SD): nine results above the OLD lot's mean say
        nothing about the new one, yet the new lot's first result at +0.1SD was rejected by 10x;
      - a calibration or another corrective action, written down with the run it was done for:
        the results before it belong to the fault that was fixed.
    1-2s and 1-3s look at the result alone and are not affected.

    Returns ({level_id: its results}, results of all levels for the across-level rules).
    """
    if not new_points or any(p.restart for p in new_points):
        return {}, []
    run_key = min(p.sort_key for p in new_points)
    # Only results STRICTLY BEFORE this run count as history. A backdated
    # entry must not be judged against results that were run after it.
    past = sorted((p for p in history if p.sort_key < run_key), key=lambda p: p.sort_key)
    restarts = [p.sort_key for p in past if p.restart]
    if restarts:
        past = [p for p in past if p.sort_key >= restarts[-1]]
    by_level: Dict[str, List[QCPoint]] = {}
    for p in past:
        by_level.setdefault(p.level_id, []).append(p)
    lot_now = {lid: pts[-1].lot_key for lid, pts in by_level.items()}
    lot_now.update({p.level_id: p.lot_key for p in new_points})
    last_change = None
    for lid, pts in by_level.items():
        other = [i for i, p in enumerate(pts) if p.lot_key != lot_now[lid]]
        if other:
            key = pts[other[-1]].sort_key
            last_change = key if last_change is None else max(last_change, key)
            by_level[lid] = pts[other[-1] + 1:]
    # "Consecutive results of all levels" has no gap in it: it starts after the last change of any lot.
    together = [p for p in past if last_change is None or p.sort_key > last_change]
    return by_level, together


def evaluate_run(
    new_points: List[QCPoint],
    history: List[QCPoint],
    extended_rules: bool = False,
) -> RunEvaluation:
    """
    Evaluate one QC run (one or more control levels entered together)
    against Westgard multirules.

    new_points : the QCPoints just entered for this run (same test, same
                 date/run_number, 1-3 different levels).
    history    : ALL previous QCPoints for this test (any level), NOT
                 including new_points, sorted or unsorted (we sort here).
    extended_rules : if True, also check 8x / 9x / 12x / 7T.
    """
    violations: List[RuleViolation] = []
    per_level_z: Dict[str, float] = {p.level_id: round(p.z, 3) for p in new_points}
    reject_levels_from_across_run = set()

    # ---- WITHIN-RUN rules (need >=2 different levels in this same run) ----
    if len(new_points) >= 2:
        for a, b in combinations(new_points, 2):
            if a.level_id == b.level_id:
                continue
            za, zb = a.z, b.z

            # 2_2s within-run: both beyond 2SD, same side
            if beyond(za, 2) and beyond(zb, 2) and _same_side([za, zb]):
                violations.append(_make_violation(
                    "2_2s_within_run", "within_run", [a.level_id, b.level_id]
                ))
                reject_levels_from_across_run.update([a.level_id, b.level_id])

            # R_4s: one level above +2SD and the other below -2SD in the SAME run
            # (not just a 4SD range: +2.5 / -1.6 is NOT an R-4s violation)
            if beyond(za, 2) and beyond(zb, 2) and (za > 0) != (zb > 0):
                violations.append(_make_violation(
                    "r_4s", "within_run", [a.level_id, b.level_id]
                ))
                reject_levels_from_across_run.update([a.level_id, b.level_id])

    # ---- ACROSS-RUN rules (per level, using chronological history) ----
    history_by_level, history = counted_history(new_points, history)

    for np in new_points:
        series = sorted(
            history_by_level.get(np.level_id, []) + [np], key=lambda p: p.sort_key
        )
        series_z = [p.z for p in series]
        level_has_reject = False

        # 1_3s
        if beyond(np.z, 3):
            violations.append(_make_violation("1_3s", "across_run", [np.level_id]))
            level_has_reject = True

        # 2_2s across-run (last two points at this level)
        if len(series_z) >= 2:
            last_two = series_z[-2:]
            if all(beyond(z, 2) for z in last_two) and _same_side(last_two):
                violations.append(_make_violation("2_2s_across_run", "across_run", [np.level_id]))
                level_has_reject = True

        # 4_1s (last four points at this level)
        if _consecutive_same_side(series_z, 4) and all(beyond(z, 1) for z in series_z[-4:]):
            violations.append(_make_violation("4_1s", "across_run", [np.level_id]))
            level_has_reject = True

        # 10x
        if _consecutive_same_side(series_z, 10):
            violations.append(_make_violation("10x", "across_run", [np.level_id]))
            level_has_reject = True

        if extended_rules:
            if _consecutive_same_side(series_z, 12):
                violations.append(_make_violation("12x", "across_run", [np.level_id]))
                level_has_reject = True
            elif _consecutive_same_side(series_z, 9):
                violations.append(_make_violation("9x", "across_run", [np.level_id]))
                level_has_reject = True
            elif _consecutive_same_side(series_z, 8):
                violations.append(_make_violation("8x", "across_run", [np.level_id]))
                level_has_reject = True

            if _is_trend(series_z, 7) is not None:
                violations.append(_make_violation("7T", "across_run", [np.level_id]))
                level_has_reject = True

        if level_has_reject:
            reject_levels_from_across_run.add(np.level_id)

        # 1_2s — only report as its own (warning) entry if nothing else
        # already rejected this level, to avoid noisy duplicate output.
        if np.level_id not in reject_levels_from_across_run and beyond(np.z, 2):
            violations.append(_make_violation("1_2s", "across_run", [np.level_id]))

    # ---- 4-1s / 10x ACROSS LEVELS (Westgard: consecutive results of all
    # levels, in run order — e.g. 2 levels x 2 runs for 4-1s) ----
    levels_in_run = {p.level_id for p in new_points}
    combined = sorted(history + list(new_points), key=lambda p: (p.sort_key, p.level_id))
    for rule_id, n, need_1sd, same_level_rule in (("4_1s_across_levels", 4, True, "4_1s"),
                                                   ("10x_across_levels", 10, False, "10x")):
        window = combined[-n:]
        if len(window) < n or len({p.level_id for p in window}) < 2:
            continue          # a single-level window is the within-level rule above
        zs = [p.z for p in window]
        if not _same_side(zs) or (need_1sd and not all(beyond(z, 1) for z in zs)):
            continue
        if any(v.rule_id == same_level_rule for v in violations):
            continue          # already rejected by the same rule within one level
        involved = sorted({p.level_id for p in window} & levels_in_run) or sorted(levels_in_run)
        violations.append(_make_violation(rule_id, "across_run", involved))
        for lid in involved:
            if lid not in reject_levels_from_across_run:
                reject_levels_from_across_run.add(lid)
                # drop a now-redundant 1-2s warning for this level
                violations[:] = [v for v in violations
                                 if not (v.rule_id == "1_2s" and v.levels_involved == [lid])]

    # ---- overall status ----
    if any(v.status == "reject" for v in violations):
        overall = "reject"
    elif any(v.status == "warning" for v in violations):
        overall = "warning"
    else:
        overall = "in_control"

    return RunEvaluation(overall_status=overall, violations=violations, per_level_z=per_level_z)


def status_by_level(evaluation: RunEvaluation, level_ids: List[str]) -> Dict[str, Dict[str, object]]:
    """Per-level verdict to store on each QCRecord: {"overall_status", "violated_rules"}.
    Used by QC Entry and by an admin correction in QC History (same logic)."""
    out: Dict[str, Dict[str, object]] = {}
    for lid in level_ids:
        mine = [v for v in evaluation.violations if lid in v.levels_involved]
        if any(v.status == "reject" for v in mine):
            status = "reject"
        elif any(v.status == "warning" for v in mine):
            status = "warning"
        else:
            status = "in_control"
        out[lid] = {"overall_status": status, "violated_rules": [v.rule_id for v in mine]}
    return out
