"""
pages/5_🖨️_Reports.py
------------------------
Generate a printable PDF QC summary for a test + control level over a
date range: control info, results log with Z-scores/status, the
Levey-Jennings chart, a violation summary, and sign-off lines.

Fixed after review:
  - PDF generation no longer crashes on the em-dash / subscript rule
    names — see core/pdf_report.py (now embeds a Unicode font).
  - This page reads the SAVED status/violated_rules from each record
    instead of re-running the Westgard engine, so the PDF always matches
    exactly what QC Entry showed at the time (see Levey-Jennings page for
    the full explanation of why recomputation was unsafe).
  - Branch is now a single required selection (not "All") for the PDF,
    since mixing two branches' independent QC into one printed summary
    would be misleading for a document meant to be signed off.
"""

import datetime as dt

import streamlit as st

from core.date_utils import lab_today
from core import auth, data_manager
from core.models import TestDefinition
from core.westgard_engine import rule_display_name
from core.charts import build_lj_matplotlib, build_lj_matplotlib_zscore
from core.pdf_report import generate_qc_summary_pdf, generate_monthly_qc_pdf
from core.quality_summary import build_level_summaries
from core.run_assembly import count_runs
from core.text_sanitize import has_non_latin_text

st.set_page_config(page_title="Reports — Orange Lab QC", page_icon="🖨️", layout="wide")

if not auth.require_login():
    st.stop()
auth.logout_button()

st.title("🖨️ QC Summary Report (PDF)")

defs = data_manager.load_test_definitions().get("tests", {})
if not defs:
    st.info("No tests configured yet.")
    st.stop()

report_type = st.radio("Report type", ["Monthly report (all tests)", "Single test / level"],
                       horizontal=True)

# ---------------------------------------------------------------------------
# Monthly report — every test/level for one branch and one month
# ---------------------------------------------------------------------------
if report_type.startswith("Monthly"):
    today = lab_today()
    first_this_month = today.replace(day=1)
    last_month = (first_this_month - dt.timedelta(days=1)).replace(day=1)
    month_options = [first_this_month]
    d = last_month
    for _ in range(11):
        month_options.append(d)
        d = (d - dt.timedelta(days=1)).replace(day=1)

    m1, m2 = st.columns(2)
    month_start = m1.selectbox("Month", month_options, index=1,
                               format_func=lambda x: x.strftime("%B %Y"))
    m_branch = m2.selectbox("Branch", auth.get_branches(), index=auth.branch_index(),
                            key="monthly_branch")
    m3, m4 = st.columns(2)
    sigma_months = m3.slider("CV / bias / Sigma window (months, ending with this month)", 1, 12, 6,
                             help="With one control a month, a single month is too few points. "
                                  "6–12 months gives a more reliable Sigma.")
    trend_months = m4.slider("Trend (EWMA/CUSUM) history (months)", 3, 24, 12)
    s1, s2 = st.columns(2)
    signer_1 = s1.text_input("Prepared by — title", value="Shift Manager")
    signer_2 = s2.text_input("Approved by", value="C.O.O — Dr. Hussein Ali")
    m_lab_name = st.text_input("Lab name on report header", value="Orange Lab", key="monthly_lab")
    include_charts = st.checkbox("Add EWMA/CUSUM charts for levels on Alert or Watch", value=True)

    if has_non_latin_text(signer_1, signer_2, m_lab_name, auth.current_operator()):
        st.info("ℹ️ Arabic text isn't supported by the PDF font yet — it will show as "
                "[non-Latin text]. Use Latin spelling for names on the report.")

    if st.button("📄 Generate monthly PDF", type="primary"):
        month_key = month_start.strftime("%Y-%m")
        anchor = month_start.isoformat()
        month_recs = data_manager.load_qc_records(month_key)
        # The Sigma window and the trend window overlap; load each month file
        # once instead of downloading the overlap twice.
        sigma_window = data_manager.last_n_months(sigma_months, anchor)
        trend_window = data_manager.last_n_months(trend_months, anchor)
        pool = data_manager.load_qc_records_by_month(sorted(set(sigma_window) | set(trend_window)))
        sigma_recs = [r for m in sigma_window for r in pool.get(m, [])]
        trend_recs = [r for m in trend_window for r in pool.get(m, [])]

        rows = build_level_summaries(defs, month_recs, branch=m_branch,
                                     trend_records=trend_recs, sigma_records=sigma_recs)
        if not rows:
            st.warning("No QC results found for this branch in the selected windows.")
            st.stop()

        ran = {r.test_id for r in rows if r.n_runs > 0}
        without_qc = sorted(
            t["test_name"] for tid, t in defs.items() if t.get("active", True) and tid not in ran
        )

        charts = {}
        if include_charts:
            from core.trend_charts import build_trend_matplotlib
            for r in rows:
                if r.trend.status in ("alert", "watch") and r.trend.ewma is not None:
                    label = f"{r.test_name} — {r.control_name}"
                    charts[label] = build_trend_matplotlib(r.trend, r.dates, title=label)

        pdf_bytes = generate_monthly_qc_pdf(
            lab_name=m_lab_name, branch=m_branch,
            month_label=month_start.strftime("%B %Y"),
            sigma_window_label=f"the last {sigma_months} month(s)",
            summaries=rows, tests_without_qc=without_qc, trend_charts=charts,
            prepared_by=auth.current_operator(),
            signer_1_title=signer_1, signer_2_title=signer_2,
        )
        st.success(f"Monthly report ready — {count_runs(rows)['runs']} runs, "
                   f"{len(rows)} control levels.")
        st.download_button(
            "⬇️ Download monthly PDF", data=pdf_bytes,
            file_name=f"OrangeLab_QC_Monthly_{m_branch}_{month_key}.pdf".replace(" ", "_"),
            mime="application/pdf",
        )
    st.stop()

# ---------------------------------------------------------------------------
# Single test / level report (original report)
# ---------------------------------------------------------------------------

c1, c2 = st.columns(2)
test_id = c1.selectbox("Test", list(defs.keys()), format_func=lambda k: defs[k]["test_name"])
td = TestDefinition.from_dict(defs[test_id])
level_id = c2.selectbox("Control level", list(td.levels.keys()),
                         format_func=lambda k: td.levels[k].control_name)

c3, c4 = st.columns(2)
date_from = c3.date_input("From", value=lab_today().replace(day=1))
date_to = c4.date_input("To", value=lab_today())

branch = st.selectbox("Branch", auth.get_branches(), index=auth.branch_index(),
                       help="A signed report covers one branch's QC — pick the branch this "
                            "report is for.")
chart_mode = st.radio(
    "Chart mode", ["Standardized Z-score (recommended)", "Raw result units"],
    index=0, horizontal=True,
)
director_name = st.text_input("Reviewed & approved by (Laboratory Director)", value="Dr. Tarek El-Shafei")
lab_name = st.text_input("Lab name on report header", value="Orange Lab")
prepared_by = auth.current_operator()

if has_non_latin_text(director_name, lab_name, prepared_by):
    st.info(
        "ℹ️ One of the name fields contains Arabic text. The embedded PDF font doesn't include "
        "Arabic glyphs yet, so that field will show as **[non-Latin text]** in the PDF instead of "
        "crashing. Use Latin spelling for now if you need the name to appear correctly — "
        "Arabic branding is on the roadmap (see README)."
    )

if st.button("📄 Generate PDF", type="primary"):
    months = data_manager.months_between(date_from.isoformat(), date_to.isoformat())
    raw = data_manager.load_qc_records_range(months)
    raw = [r for r in raw if r["test_id"] == test_id and r["level_id"] == level_id and r["branch"] == branch]
    raw = [r for r in raw if date_from.isoformat() <= r["date"] <= date_to.isoformat()]
    raw.sort(key=lambda r: (r["date"], r["run_number"]))

    if not raw:
        st.warning("No QC results found for this test/level/branch/date range.")
        st.stop()

    lvl = td.levels[level_id]
    # Same fallback as the Levey-Jennings page: a report must still print when
    # no lot is active TODAY (e.g. every lot is dated in the future), using the
    # lot the printed results were scored against instead of crashing.
    latest_version = lvl.reference_version(fallback_records=raw)
    if latest_version is None:
        ref_lot, ref_mean, ref_sd = raw[-1]["lot_number"], raw[-1]["mean_used"], raw[-1]["sd_used"]
    else:
        ref_lot, ref_mean, ref_sd = latest_version.lot_number, latest_version.mean, latest_version.sd
    spans_multiple_lots = len({(r["mean_used"], r["sd_used"]) for r in raw}) > 1
    if spans_multiple_lots and chart_mode == "Raw result units":
        st.warning("⚠️ This range spans more than one control lot — the raw-unit chart in the "
                   "PDF will reference the CURRENT lot's Mean/SD only. Consider switching to "
                   "Standardized Z-score for an always-correct chart.")

    # Build report rows straight from the SAVED verdict — no re-evaluation.
    points_for_chart = []
    for r in raw:
        z = (r["result"] - r["mean_used"]) / r["sd_used"] if r["sd_used"] else 0.0
        points_for_chart.append({
            "date": r["date"], "run_number": r["run_number"], "result": r["result"],
            "z": z, "status": r["overall_status"],
            "rule_names": [rule_display_name(rid) for rid in r.get("violated_rules", [])],
        })

    title = f"{td.test_name} — {lvl.control_name}"
    if chart_mode.startswith("Standardized"):
        chart_png = build_lj_matplotlib_zscore(points_for_chart, title=title)
    else:
        chart_png = build_lj_matplotlib(points_for_chart, ref_mean, ref_sd, title=title)

    # Not all runs in range necessarily used the same extended_rules
    # setting — reflect that honestly in the report instead of assuming.
    extended_flags = {r.get("extended_rules_enabled", False) for r in raw}
    extended_note = (
        extended_flags.pop() if len(extended_flags) == 1
        else True  # mixed settings: show as ON so the reader knows to check individual rows
    )

    pdf_bytes = generate_qc_summary_pdf(
        lab_name=lab_name, branch=branch,
        test_name=td.test_name, unit=td.unit, control_name=lvl.control_name,
        lot_number=ref_lot, mean=ref_mean, sd=ref_sd,
        date_range=f"{date_from.isoformat()} → {date_to.isoformat()}",
        records=points_for_chart, chart_png_bytes=chart_png,
        prepared_by=prepared_by, director_name=director_name,
        extended_rules_enabled=extended_note,
    )

    st.success(f"Report generated — {len(raw)} runs included.")
    st.download_button(
        "⬇️ Download PDF",
        data=pdf_bytes,
        file_name=f"OrangeLab_QC_{td.test_id}_{level_id}_{date_from}_{date_to}.pdf",
        mime="application/pdf",
    )
