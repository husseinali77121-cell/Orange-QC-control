"""
core/quality_summary.py
-----------------------
Builds one summary row per (test, control level) for a branch and period:
QC counts and saved verdicts, observed Mean/SD/CV, bias, TEa, Sigma-metric
with the advisory Westgard Sigma Rules, and EWMA/CUSUM trend status.

Used by the "Sigma & Trends" page and the monthly PDF report, so both
always show the same numbers.

Rules followed (same as the rest of the app):
  - Reject/warning counts come from the SAVED `overall_status` of each
    record; nothing here re-runs the Westgard engine.
  - Sigma uses only the CURRENT lot's results (records sharing the latest
    record's mean_used/sd_used), because CV and bias are lot-specific.
  - EWMA/CUSUM start again after a calibration or corrective action that
    was written down in QC Entry (`series_restart`).
  - EWMA/CUSUM use lot-safe Z-scores, so they can span a lot change,
    but they can be restricted to the current lot (`trend_current_lot_only`).

Pure logic, no Streamlit / IO — unit tested in tests/test_quality_summary.py.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.models import TestDefinition
from core.run_assembly import run_key
from core.sigma import SigmaResult, compute_sigma_for_level
from core.trend_monitor import TrendSummary, summarize


@dataclass
class LevelSummary:
    test_id: str
    test_name: str
    unit: str
    level_id: str
    control_name: str
    n_runs: int
    n_reject: int
    n_warning: int
    lot_number: str
    target_mean: Optional[float]
    sigma: SigmaResult
    trend: TrendSummary
    z_scores: List[float] = field(default_factory=list)
    dates: List[str] = field(default_factory=list)
    # Distinct run identities covered by this level in the reported period.
    # A two-level run appears in two summaries but is ONE run — see
    # core.run_assembly.count_runs() and the monthly PDF header.
    run_keys: List[str] = field(default_factory=list)
    rejected_run_keys: List[str] = field(default_factory=list)


def _z(r: Dict[str, Any]) -> float:
    sd = r.get("sd_used") or 0
    return (r["result"] - r["mean_used"]) / sd if sd else 0.0


def _lot(r: Dict[str, Any]):
    """A lot is its number AND its limits: two lots can share a mean and SD."""
    return (r.get("lot_number", ""), r["mean_used"], r["sd_used"])


def build_level_summaries(
    test_defs: Dict[str, Dict[str, Any]],
    records: List[Dict[str, Any]],
    branch: str,
    trend_records: Optional[List[Dict[str, Any]]] = None,
    trend_current_lot_only: bool = True,
    sigma_records: Optional[List[Dict[str, Any]]] = None,
) -> List[LevelSummary]:
    """
    test_defs     : data_manager.load_test_definitions()["tests"]
    records       : QC records for the period being summarized (any branch;
                    filtered here)
    trend_records : optional LONGER history for the trend monitors (with
                    one control a month, a single month has too few points
                    for EWMA/CUSUM). Defaults to `records`.
    sigma_records : optional longer window for CV/bias/Sigma (same reason).
                    Defaults to `records`. Run/reject counts always come
                    from `records`.
    """
    out: List[LevelSummary] = []
    period = [r for r in records if r.get("branch") == branch]
    trend_pool = [r for r in (trend_records if trend_records is not None else records)
                  if r.get("branch") == branch]
    sigma_pool = [r for r in (sigma_records if sigma_records is not None else records)
                  if r.get("branch") == branch]

    for test_id, tdict in test_defs.items():
        td = TestDefinition.from_dict(tdict)
        for level_id, lvl in td.levels.items():
            recs = sorted(
                (r for r in period if r["test_id"] == test_id and r["level_id"] == level_id),
                key=lambda r: (r["date"], r["run_number"]),
            )
            hist = sorted(
                (r for r in trend_pool if r["test_id"] == test_id and r["level_id"] == level_id),
                key=lambda r: (r["date"], r["run_number"]),
            )
            sig_recs = sorted(
                (r for r in sigma_pool if r["test_id"] == test_id and r["level_id"] == level_id),
                key=lambda r: (r["date"], r["run_number"]),
            )
            if not recs and not hist and not sig_recs:
                continue

            # current lot = the lot of the latest record we know about
            latest = max((x for x in (recs, hist, sig_recs) if x), key=lambda x: (x[-1]["date"], x[-1]["run_number"]))[-1]
            lot_key = _lot(latest)
            lot_recs = [r for r in sig_recs if _lot(r) == lot_key]

            sig = compute_sigma_for_level(
                results=[r["result"] for r in lot_recs],
                target_mean=latest["mean_used"],
                configured_sd=latest["sd_used"],
                tea_percent=td.tea_percent,
                tea_abs=td.tea_abs,
                manual_bias_percent=td.bias_percent,
            )

            if trend_current_lot_only:
                hist = [r for r in hist if _lot(r) == lot_key]
            # a shift that was calibrated away is not a shift any more
            restarts = [(r["date"], r["run_number"]) for r in trend_pool
                        if r["test_id"] == test_id and r.get("series_restart")]
            if restarts:
                hist = [r for r in hist if (r["date"], r["run_number"]) >= max(restarts)]
            zs = [_z(r) for r in hist]

            out.append(LevelSummary(
                test_id=test_id, test_name=td.test_name, unit=td.unit,
                level_id=level_id, control_name=lvl.control_name,
                n_runs=len(recs),
                n_reject=sum(1 for r in recs if r.get("overall_status") == "reject"),
                n_warning=sum(1 for r in recs if r.get("overall_status") == "warning"),
                lot_number=latest.get("lot_number", ""),
                target_mean=latest["mean_used"],
                sigma=sig,
                trend=summarize(zs),
                z_scores=zs,
                dates=[r["date"] for r in hist],
                run_keys=sorted({run_key(test_id, r["date"], r["run_number"]) for r in recs}),
                rejected_run_keys=sorted({run_key(test_id, r["date"], r["run_number"])
                                          for r in recs if r.get("overall_status") == "reject"}),
            ))
    return out
