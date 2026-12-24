"""
pages/6_Sigma_and_Trends.py
---------------------------
Sigma-metrics per test/level (with the advisory Westgard Sigma Rules) and
EWMA / CUSUM trend monitoring for early detection of small shifts.

Everything here is ADVISORY: it never changes a saved Westgard verdict.
Accept/reject is still decided once, at QC Entry.
"""


import pandas as pd
import streamlit as st

from core.date_utils import lab_today
from core import auth, data_manager
from core.quality_summary import build_level_summaries
from core.trend_charts import build_trend_plotly

st.set_page_config(page_title="Sigma & Trends — Orange Lab QC", page_icon="📐", layout="wide")

if not auth.require_login():
    st.stop()
auth.logout_button()

st.title("📐 Sigma-metrics & Trend Monitoring")
st.caption(
    "Sigma = (TEa% − |Bias%|) / CV%. EWMA and CUSUM pick up small, persistent shifts "
    "earlier than the Westgard rules. These are early warnings only and never change a "
    "saved accept/reject decision."
)

defs = data_manager.load_test_definitions().get("tests", {})
if not defs:
    st.info("No tests configured yet.")
    st.stop()

c1, c2, c3 = st.columns(3)
branch = c1.selectbox("Branch", auth.get_branches(), index=auth.branch_index())
sigma_months = c2.slider("Sigma period (months)", 1, 12, 6,
                         help="CV and bias need enough points. With one control a month, "
                              "use 6–12 months.")
trend_months = c3.slider("Trend history (months)", 3, 24, 12)
current_lot_only = st.checkbox("Trend monitors: current lot only", value=True,
                               help="Recommended: restart EWMA/CUSUM when a new lot starts.")

today = lab_today().isoformat()
sigma_window = data_manager.last_n_months(sigma_months, today)
trend_window = data_manager.last_n_months(trend_months, today)
pool = data_manager.load_qc_records_by_month(sorted(set(sigma_window) | set(trend_window)))
sigma_recs = [r for m in sigma_window for r in pool.get(m, [])]
trend_recs = [r for m in trend_window for r in pool.get(m, [])]

rows = build_level_summaries(defs, sigma_recs, branch=branch,
                             trend_records=trend_recs, trend_current_lot_only=current_lot_only)
if not rows:
    st.info("No QC results for this branch in the selected period.")
    st.stop()

missing_tea = sorted({r.test_name for r in rows if r.sigma.tea_used is None})
if missing_tea:
    st.warning("No TEa set for: " + ", ".join(missing_tea) +
               ". Add it in **Test Setup → Quality goals** to get a Sigma value.")

TREND_ICON = {"ok": "🟢 OK", "watch": "🟡 Watch", "alert": "🔴 Alert", "insufficient": "⚪ Too few points"}


def _f(x, nd=2):
    return "-" if x is None else f"{x:.{nd}f}"


table = []
for r in rows:
    s = r.sigma
    table.append({
        "Test": r.test_name,
        "Level": r.control_name,
        "Lot": r.lot_number,
        "N (lot)": s.n,
        "Mean": _f(s.observed_mean),
        "Target": _f(r.target_mean),
        "CV%": _f(s.cv_used) + (" *" if s.cv_source == "configured" else ""),
        "Bias%": _f(s.bias_used) + (" (EQA)" if s.bias_source == "manual" else ""),
        "TEa%": _f(s.tea_used, 1),
        "Sigma": _f(s.sigma, 1),
        "Quality": s.recommendation.label if s.recommendation else "-",
        "Suggested rules": s.recommendation.rules if s.recommendation else "-",
        "Trend": TREND_ICON.get(r.trend.status, r.trend.status),
        "Rejects": r.n_reject,
    })
st.dataframe(pd.DataFrame(table), use_container_width=True, hide_index=True)
st.caption("* CV from the configured Mean/SD (too few results to measure it). "
           "Sigma with fewer than 20 points is preliminary.")

alerts = [r for r in rows if r.trend.status == "alert"]
if alerts:
    st.error("🔴 Trend alerts: " + ", ".join(f"{r.test_name} ({r.control_name})" for r in alerts))

st.divider()
st.subheader("Details")
labels = [f"{r.test_name} — {r.control_name}" for r in rows]
pick = st.selectbox("Test / level", range(len(rows)), format_func=lambda i: labels[i])
r = rows[pick]
s = r.sigma

m1, m2, m3, m4 = st.columns(4)
m1.metric("Sigma", _f(s.sigma, 1))
m2.metric("CV%", _f(s.cv_used))
m3.metric("Bias%", _f(s.bias_used))
m4.metric("TEa%", _f(s.tea_used, 1))

if s.recommendation:
    rec = s.recommendation
    st.markdown(f"**{rec.label}** — suggested rules: `{rec.rules}` ({rec.n_controls})")
    st.write(rec.advice)
    st.caption("Advisory (Westgard Sigma Rules). Changing the rules applied at QC Entry needs "
               "the lab director's approval.")
for w in s.warnings:
    st.caption(f"ℹ️ {w}")

st.markdown(f"**Trend status:** {TREND_ICON.get(r.trend.status)} — {r.trend.message}")
for note in r.trend.notes:
    st.caption(f"• {note}")
if r.trend.ewma is not None:
    st.plotly_chart(build_trend_plotly(r.trend, r.dates, title=labels[pick]),
                    use_container_width=True)
