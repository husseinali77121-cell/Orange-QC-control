"""
core/trend_monitor.py
---------------------
EWMA and CUSUM trend monitors for QC results.

Both run on the lot-safe Z-score of each result, (result - mean_used) /
sd_used, using the mean/SD that was stored on the record at entry time.
A lot change therefore doesn't create a fake shift.

Why add these on top of Westgard rules? Westgard rules catch large errors
quickly but are slow to notice a SMALL persistent shift (about 1SD). EWMA and
CUSUM add up small deviations over time and flag them earlier. That matters
at Orange Lab, where many tests get a control only about once a month.

These monitors are ADVISORY "early warning" signals. They are computed for
display and reporting and never change the saved Westgard verdict of a run
(QC Entry stays the single source of truth for accept/reject).

Pure logic, no Streamlit / IO — unit tested in tests/test_trend_monitor.py.
"""

from dataclasses import dataclass, field
from math import sqrt
from typing import List, Optional

# Defaults widely used for clinical QC (Westgard / Montgomery):
EWMA_LAMBDA = 0.2      # weight of the newest point
EWMA_L = 3.0           # control-limit width in units of the EWMA's SD
CUSUM_K = 0.5          # slack: detects shifts of about 2k = 1 SD
CUSUM_H = 4.0          # decision interval (4 = faster, 5 = fewer false alarms)


@dataclass
class EWMAResult:
    values: List[float]
    ucl: List[float]
    lcl: List[float]
    signal_index: Optional[int]          # first index that crossed a limit, or None
    signal_direction: Optional[str]      # "high" | "low" | None
    last_signal: bool                    # is the LATEST point out of limits?


@dataclass
class CUSUMResult:
    c_plus: List[float]
    c_minus: List[float]
    h: float
    signal_index: Optional[int]
    signal_direction: Optional[str]
    last_signal: bool


def ewma(z_scores: List[float], lam: float = EWMA_LAMBDA, L: float = EWMA_L,
         start: float = 0.0) -> EWMAResult:
    """EWMA on standardized values (target 0, SD 1), with exact time-varying
    control limits: ±L * sqrt(lam/(2-lam) * (1-(1-lam)^(2i)))."""
    if not 0 < lam <= 1:
        raise ValueError("lambda must be in (0, 1]")
    values, ucl, lcl = [], [], []
    prev = start
    signal_index = signal_dir = None
    for i, z in enumerate(z_scores, start=1):
        cur = lam * z + (1 - lam) * prev
        width = L * sqrt(lam / (2 - lam) * (1 - (1 - lam) ** (2 * i)))
        values.append(cur)
        ucl.append(width)
        lcl.append(-width)
        if signal_index is None and abs(cur) > width:
            signal_index = i - 1
            signal_dir = "high" if cur > 0 else "low"
        prev = cur
    last = bool(values) and abs(values[-1]) > ucl[-1]
    return EWMAResult(values, ucl, lcl, signal_index, signal_dir, last)


def cusum(z_scores: List[float], k: float = CUSUM_K, h: float = CUSUM_H) -> CUSUMResult:
    """Tabular (two-sided) CUSUM on standardized values.

    C+_i = max(0, C+_{i-1} + z_i - k)
    C-_i = max(0, C-_{i-1} - z_i - k)
    Signal when either exceeds h. Sums are NOT reset after a signal here,
    since a signal should lead to a corrective action (and normally a new
    lot or recalibration), not just a silent restart.
    """
    cp, cm = [], []
    p = m = 0.0
    signal_index = signal_dir = None
    for i, z in enumerate(z_scores):
        p = max(0.0, p + z - k)
        m = max(0.0, m - z - k)
        cp.append(p)
        cm.append(m)
        if signal_index is None and (p > h or m > h):
            signal_index = i
            signal_dir = "high" if p > h else "low"
    last = bool(cp) and (cp[-1] > h or cm[-1] > h)
    return CUSUMResult(cp, cm, h, signal_index, signal_dir, last)


@dataclass
class TrendSummary:
    n: int
    ewma: Optional[EWMAResult]
    cusum: Optional[CUSUMResult]
    status: str                  # "ok" | "watch" | "alert" | "insufficient"
    message: str
    notes: List[str] = field(default_factory=list)


MIN_POINTS = 5


def summarize(z_scores: List[float]) -> TrendSummary:
    """Combine EWMA + CUSUM into one plain-language status for the UI/PDF.

    - alert : the LATEST point is outside EWMA limits or CUSUM is above h
    - watch : a signal happened earlier in the series but not on the last point,
              or the CUSUM is past half of h on the last point
    - ok    : no signal
    """
    n = len(z_scores)
    if n < MIN_POINTS:
        return TrendSummary(n, None, None, "insufficient",
                            f"Only {n} result(s) — need at least {MIN_POINTS} for trend monitoring.")
    e = ewma(z_scores)
    c = cusum(z_scores)
    notes = []
    if e.last_signal or c.last_signal:
        # the side of the LATEST point: signal_direction is the FIRST crossing, which can
        # be an old high shift while the control is reading low now
        if e.last_signal:
            direction = "high" if e.values[-1] > 0 else "low"
        else:
            direction = "high" if c.c_plus[-1] > c.h else "low"
        side = "upward (results reading HIGH)" if direction == "high" else "downward (results reading LOW)"
        which = " + ".join(x for x, f in (("EWMA", e.last_signal), ("CUSUM", c.last_signal)) if f)
        return TrendSummary(
            n, e, c, "alert",
            f"{which} signal: persistent {side} shift. Check calibration, reagent "
            "(lot/stability/storage), and control handling before it becomes a Westgard reject.",
        )
    if e.signal_index is not None:
        notes.append(f"EWMA crossed its limit earlier (point {e.signal_index + 1}) and has since returned.")
    if c.signal_index is not None:
        notes.append(f"CUSUM crossed h earlier (point {c.signal_index + 1}).")
    near = max(c.c_plus[-1], c.c_minus[-1]) > c.h / 2
    if notes or near:
        if near:
            notes.append("CUSUM is above half of its limit — a small shift may be building up.")
        return TrendSummary(n, e, c, "watch", "Watch: early signs of a shift. Keep monitoring.", notes)
    return TrendSummary(n, e, c, "ok", "No trend or small shift detected.")
