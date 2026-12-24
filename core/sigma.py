"""
core/sigma.py
-------------
Sigma-metric calculation and Westgard Sigma Rules recommendation.

    Sigma = (TEa% - |Bias%|) / CV%

- TEa  : allowable total error for the test. Many CLIA 2024/2025 limits are
         "X% or Y units, whichever is greater" — so the effective TEa% depends
         on the concentration being evaluated (see `effective_tea_percent`).
- Bias : either entered manually (from EQA / peer-group data — preferred) or
         estimated as (observed mean - control target mean) / target mean.
- CV   : observed CV% of the control results for the period, or the CV% of
         the configured Mean/SD when there are too few points.

The recommendation returned here is ADVISORY ONLY. It never changes the
rules the Westgard engine actually applies at QC Entry: changing the QC
rule set per test is a QA decision that needs the lab director's sign-off.

Pure logic, no Streamlit / IO — unit tested in tests/test_sigma.py.
"""

import re
from dataclasses import dataclass, field
from statistics import mean as _mean, stdev as _stdev
from typing import Dict, List, Optional

# Minimum points before an observed CV/bias is considered reliable.
# CLSI C24 / Westgard suggest ~20 points to establish imprecision.
MIN_POINTS_RELIABLE = 20
MIN_POINTS_ANY = 3

# ---------------------------------------------------------------------------
# CLIA acceptance limits (final rule, in force since July 2024; Westgard.com
# labels them "CLIA 2025"). Offered as SUGGESTIONS in Test Setup — the admin
# must confirm the unit matches before saving. abs_value is in abs_unit.
# Keys are lowercase aliases matched against the test name.
# ---------------------------------------------------------------------------
CLIA_2024_SUGGESTIONS: Dict[str, Dict] = {
    "alt":           {"label": "ALT",              "pct": 15.0, "abs_value": 6.0,  "abs_unit": "U/L"},
    "ast":           {"label": "AST",              "pct": 15.0, "abs_value": 6.0,  "abs_unit": "U/L"},
    "albumin":       {"label": "Albumin",          "pct": 8.0,  "abs_value": None, "abs_unit": ""},
    "alp":           {"label": "ALP",              "pct": 20.0, "abs_value": None, "abs_unit": ""},
    "bilirubin":     {"label": "Bilirubin, total", "pct": 20.0, "abs_value": 0.4,  "abs_unit": "mg/dL"},
    "calcium":       {"label": "Calcium, total",   "pct": None, "abs_value": 1.0,  "abs_unit": "mg/dL"},
    "chloride":      {"label": "Chloride",         "pct": 5.0,  "abs_value": None, "abs_unit": ""},
    "cholesterol":   {"label": "Cholesterol",      "pct": 10.0, "abs_value": None, "abs_unit": ""},
    "hdl":           {"label": "HDL",              "pct": 20.0, "abs_value": 6.0,  "abs_unit": "mg/dL"},
    "ldl":           {"label": "LDL (direct)",     "pct": 20.0, "abs_value": None, "abs_unit": ""},
    "creatinine":    {"label": "Creatinine",       "pct": 10.0, "abs_value": 0.2,  "abs_unit": "mg/dL"},
    "ggt":           {"label": "GGT",              "pct": 15.0, "abs_value": 5.0,  "abs_unit": "U/L"},
    "glucose":       {"label": "Glucose",          "pct": 8.0,  "abs_value": 6.0,  "abs_unit": "mg/dL"},
    "hba1c":         {"label": "HbA1c",            "pct": 8.0,  "abs_value": None, "abs_unit": ""},
    "iron":          {"label": "Iron, total",      "pct": 15.0, "abs_value": None, "abs_unit": ""},
    "phosphorus":    {"label": "Phosphorus",       "pct": 10.0, "abs_value": 0.3,  "abs_unit": "mg/dL"},
    "potassium":     {"label": "Potassium",        "pct": None, "abs_value": 0.3,  "abs_unit": "mmol/L"},
    "sodium":        {"label": "Sodium",           "pct": None, "abs_value": 4.0,  "abs_unit": "mmol/L"},
    "total_protein": {"label": "Total protein",    "pct": 8.0,  "abs_value": None, "abs_unit": ""},
    "triglycerides": {"label": "Triglycerides",    "pct": 15.0, "abs_value": None, "abs_unit": ""},
    "urea":          {"label": "Urea nitrogen (BUN)", "pct": 9.0, "abs_value": 2.0, "abs_unit": "mg/dL (as BUN)",
                      "note": "CLIA's limit is for urea NITROGEN (BUN). 2 mg/dL BUN is about 4.3 mg/dL urea "
                              "(urea = BUN x 2.14) — convert the absolute part if you report urea."},
    "uric_acid":     {"label": "Uric acid",        "pct": 10.0, "abs_value": None, "abs_unit": ""},
    "crp":           {"label": "CRP (hs)",         "pct": 30.0, "abs_value": 1.0,  "abs_unit": "mg/L"},
    "ferritin":      {"label": "Ferritin",         "pct": 20.0, "abs_value": None, "abs_unit": ""},
    "amylase":       {"label": "Amylase",          "pct": 20.0, "abs_value": None, "abs_unit": ""},
    "ck":            {"label": "CK (total)",       "pct": 20.0, "abs_value": None, "abs_unit": ""},
    "ldh":           {"label": "LDH",              "pct": 15.0, "abs_value": None, "abs_unit": ""},
    "magnesium":     {"label": "Magnesium",        "pct": 15.0, "abs_value": None, "abs_unit": ""},
}

_ALIASES = {
    "alt": ["alt", "sgpt", "gpt"],
    "ast": ["ast", "sgot", "got"],
    "albumin": ["albumin", "alb"],
    "alp": ["alp", "alkaline"],
    "bilirubin": ["bilirubin t", "total bilirubin", "bilirubin total", "t.bil", "tbil", "bili t"],
    "calcium": ["calcium", "ca"],
    "chloride": ["chloride", "cl"],
    # HDL/LDL must come before cholesterol ("HDL cholesterol")
    "hdl": ["hdl"],
    "ldl": ["ldl"],
    "cholesterol": ["cholesterol", "chol"],
    "creatinine": ["creatinine", "creat"],
    "ggt": ["ggt", "gamma"],
    "glucose": ["glucose", "glu"],
    "hba1c": ["hba1c", "a1c"],
    "iron": ["iron", "fe"],
    "phosphorus": ["phosphorus", "phosphate", "po4"],
    "potassium": ["potassium"],
    "sodium": ["sodium"],
    "total_protein": ["total protein", "t.protein", "t protein", "tp"],
    "triglycerides": ["triglyceride", "trigs", "trig", "tgs", "tg"],
    "urea": ["urea", "bun"],
    "uric_acid": ["uric"],
    "crp": ["crp"],
    "ferritin": ["ferritin"],
    "amylase": ["amylase"],
    "ck": ["ck", "cpk", "creatine kinase"],
    "ldh": ["ldh", "lactate dehydrogenase"],
    "magnesium": ["magnesium", "mg"],
}

def suggest_clia_tea(test_name: str) -> Optional[Dict]:
    """Best-effort match of a test name to a CLIA 2024 suggestion.

    Returns None if nothing matches. Direct bilirubin is deliberately not
    matched (CLIA lists total bilirubin only)."""
    name = (test_name or "").strip().lower()
    if not name:
        return None
    if "direct" in name or "bili d" in name or "d.bil" in name:
        return None
    # "CA 125" / "CA 19-9" are tumour markers, not calcium; urine albumin is not serum albumin
    if re.search(r"(?<![a-z])ca[ -]?\d", name) or "micro" in name \
            or re.search(r"(?<![a-z])(mb|tibc|uibc|urine|csf)(?![a-z])", name):
        return None
    for key, aliases in _ALIASES.items():
        for a in aliases:
            if re.search(r"(?<![a-z0-9])" + re.escape(a) + r"s?(?![a-z0-9])", name):
                return dict(CLIA_2024_SUGGESTIONS[key], key=key)
    return None


def effective_tea_percent(
    tea_percent: Optional[float],
    tea_abs: Optional[float],
    concentration: float,
) -> Optional[float]:
    """Effective TEa% at a given concentration for 'X% or Y units, whichever
    is greater' limits. Either part may be None. Returns None if neither
    is usable."""
    candidates = []
    if tea_percent and tea_percent > 0:
        candidates.append(float(tea_percent))
    if tea_abs and tea_abs > 0 and concentration and concentration > 0:
        candidates.append(float(tea_abs) / float(concentration) * 100.0)
    return max(candidates) if candidates else None


def sigma_metric(tea_pct: float, bias_pct: float, cv_pct: float) -> Optional[float]:
    """(TEa - |bias|) / CV. Returns None if CV is not positive."""
    if cv_pct is None or cv_pct <= 0 or tea_pct is None:
        return None
    return (tea_pct - abs(bias_pct or 0.0)) / cv_pct


@dataclass
class SigmaRecommendation:
    category: str            # "world_class" | "excellent" | "good" | "marginal" | "poor" | "unacceptable"
    label: str               # short label, e.g. "6σ+ World class"
    rules: str               # rule set text, e.g. "1-3s"
    n_controls: str          # e.g. "N=2, R=1"
    advice: str              # plain-language advice


def recommend_rules(sigma: Optional[float]) -> Optional[SigmaRecommendation]:
    """Westgard Sigma Rules (two control levels per run) — advisory."""
    if sigma is None:
        return None
    if sigma >= 6:
        return SigmaRecommendation(
            "world_class", "≥6σ World class", "1-3s", "N=2, R=1",
            "Very low risk. A single 1-3s rule is enough; extra rules mainly add false rejections.",
        )
    if sigma >= 5:
        return SigmaRecommendation(
            "excellent", "5–6σ Excellent", "1-3s / 2-2s / R-4s", "N=2, R=1",
            "Good performance. Use 1-3s/2-2s/R-4s with two levels per run.",
        )
    if sigma >= 4:
        return SigmaRecommendation(
            "good", "4–5σ Good", "1-3s / 2-2s / R-4s / 4-1s", "N=4, R=1 (or N=2, R=2)",
            "Acceptable. Add 4-1s and increase the number of control measurements.",
        )
    if sigma >= 3:
        return SigmaRecommendation(
            "marginal", "3–4σ Marginal", "1-3s / 2-2s / R-4s / 4-1s / 8x", "N=4, R=2 (or N=2, R=4)",
            "Full multirule and more frequent QC needed. Look for ways to cut imprecision or bias.",
        )
    if sigma >= 2:
        return SigmaRecommendation(
            "poor", "2–3σ Poor", "Full multirule, maximum QC", "N≥6",
            "Method is hard to control by QC alone. Investigate bias/imprecision, consider "
            "recalibration, reagent/method review, or replicate testing.",
        )
    return SigmaRecommendation(
        "unacceptable", "<2σ Unacceptable", "Not controllable by QC", "-",
        "Method does not meet the quality requirement. Fix the method (calibration, reagent, "
        "instrument) before relying on its results; escalate to the lab director.",
    )


@dataclass
class SigmaResult:
    n: int
    observed_mean: Optional[float]
    observed_sd: Optional[float]
    observed_cv: Optional[float]
    target_mean: float
    cv_used: Optional[float]
    cv_source: str               # "observed" | "configured"
    bias_used: Optional[float]
    bias_source: str             # "manual" | "observed_vs_target" | "none"
    tea_used: Optional[float]
    sigma: Optional[float]
    recommendation: Optional[SigmaRecommendation]
    reliable: bool
    warnings: List[str] = field(default_factory=list)


def compute_sigma_for_level(
    results: List[float],
    target_mean: float,
    configured_sd: float,
    tea_percent: Optional[float],
    tea_abs: Optional[float] = None,
    manual_bias_percent: Optional[float] = None,
) -> SigmaResult:
    """Compute sigma for one control level from its results (single lot,
    same target mean). Falls back sensibly when data are sparse."""
    warnings: List[str] = []
    vals = [float(r) for r in results if r is not None]
    n = len(vals)

    obs_mean = _mean(vals) if n >= 1 else None
    obs_sd = _stdev(vals) if n >= 2 else None
    obs_cv = (obs_sd / obs_mean * 100.0) if (obs_sd is not None and obs_mean) else None

    # CV: observed if we have enough points, else configured Mean/SD.
    if obs_cv is not None and n >= MIN_POINTS_ANY and obs_cv > 0:
        cv_used, cv_source = obs_cv, "observed"
    elif target_mean and configured_sd and configured_sd > 0:
        cv_used, cv_source = configured_sd / target_mean * 100.0, "configured"
        warnings.append(f"Only {n} result(s) — CV taken from the configured Mean/SD, not from data.")
    else:
        cv_used, cv_source = None, "configured"

    # Bias: manual (EQA/peer) wins; else observed mean vs control target.
    if manual_bias_percent is not None:
        bias_used, bias_source = float(manual_bias_percent), "manual"
    elif obs_mean is not None and target_mean:
        bias_used, bias_source = (obs_mean - target_mean) / target_mean * 100.0, "observed_vs_target"
        warnings.append(
            "Bias estimated against the control's target mean. If that mean is your own "
            "established mean (not the insert/peer value), bias will look close to 0 — "
            "enter EQA/peer bias in Test Setup for a true sigma."
        )
    else:
        bias_used, bias_source = 0.0, "none"

    conc = obs_mean if obs_mean else target_mean
    tea_used = effective_tea_percent(tea_percent, tea_abs, conc)
    if tea_used is None:
        warnings.append("No TEa set for this test — sigma cannot be calculated.")

    sig = sigma_metric(tea_used, bias_used, cv_used) if tea_used is not None else None
    reliable = (n >= MIN_POINTS_RELIABLE) and cv_source == "observed"
    if sig is not None and not reliable and n >= MIN_POINTS_ANY:
        warnings.append(f"{n} points (< {MIN_POINTS_RELIABLE}) — treat this sigma as preliminary.")

    return SigmaResult(
        n=n, observed_mean=obs_mean, observed_sd=obs_sd, observed_cv=obs_cv,
        target_mean=target_mean, cv_used=cv_used, cv_source=cv_source,
        bias_used=bias_used, bias_source=bias_source, tea_used=tea_used,
        sigma=sig, recommendation=recommend_rules(sig), reliable=reliable, warnings=warnings,
    )
