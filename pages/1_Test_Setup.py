"""
pages/1_⚙️_Test_Setup.py
-------------------------
Define tests (analytes) run on the BK-280 and their control levels.

Each control level keeps a HISTORY of mean/SD versions (one per lot). When
you set up a new lot, you add a new version with its own effective_from
date — old QC records keep scoring against the mean/SD that was actually
active when they were entered.

Fixed after review:
  - This page now sits behind an extra admin-password gate (see
    core/auth.require_admin) — every QC verdict downstream depends on the
    Mean/SD/lot values set here, so changing them deserves a higher bar
    than day-to-day QC entry.
  - Registering a new lot now rejects a duplicate effective_from date for
    the same level, and rejects an expiry date before the effective date
    — both were previously unvalidated.
  - The edit view now explicitly flags a level with NO active lot for
    today's date (e.g. every version is dated in the future) instead of
    silently showing nothing.
"""

import datetime as dt

import streamlit as st

from core import auth, data_manager
from core.models import TestDefinition, ControlLevel, LevelVersion
from core.sigma import suggest_clia_tea

st.set_page_config(page_title="Test Setup — Orange Lab QC", page_icon="⚙️", layout="wide")

if not auth.require_login():
    st.stop()
auth.logout_button()

if not auth.require_admin():
    st.stop()

st.title("⚙️ Test Setup")
st.caption("Define analytes and control levels for the BIOBASE BK-280.")

defs = data_manager.load_test_definitions().get("tests", {})

tab_new, tab_edit, tab_lot, tab_goals = st.tabs(
    ["➕ New test", "✏️ View / edit tests", "🧪 New lot for existing level", "🎯 Quality goals (TEa / Bias)"]
)

# ---------------------------------------------------------------------------
# New test
# ---------------------------------------------------------------------------
with tab_new:
    st.subheader("Create a new test")
    with st.form("new_test_form"):
        c1, c2, c3 = st.columns(3)
        test_name = c1.text_input("Test name (e.g. Glucose)")
        unit = c2.text_input("Unit (e.g. mg/dL)")
        method = c3.text_input("Method (optional)")

        n_levels = st.radio("Number of control levels", [1, 2, 3], index=1, horizontal=True)

        st.markdown("**Control level details**")
        level_inputs = []
        default_names = ["Level 1 (Low)", "Level 2 (Normal)", "Level 3 (High)"]
        for i in range(n_levels):
            with st.expander(default_names[i], expanded=True):
                lc1, lc2, lc3, lc4 = st.columns(4)
                lot = lc1.text_input("Lot number", key=f"lot_{i}")
                expiry = lc2.date_input("Expiry date", key=f"exp_{i}", value=None)
                mean = lc3.number_input("Mean", key=f"mean_{i}", step=0.01, format="%.3f")
                sd = lc4.number_input("SD", key=f"sd_{i}", step=0.001, format="%.4f")
                level_inputs.append({"name": default_names[i], "lot": lot, "expiry": expiry,
                                      "mean": mean, "sd": sd})

        effective_from = st.date_input("Effective from", value=dt.date.today())
        submitted = st.form_submit_button("Save test")

    if submitted:
        bad_expiry = [
            li["name"] for li in level_inputs
            if li["expiry"] and li["expiry"] < effective_from
        ]
        test_id = test_name.strip().lower().replace(" ", "_")
        if not test_name.strip():
            st.error("Test name is required.")
        elif test_id in defs:
            # Saving over an existing test_id replaces its whole definition —
            # every control level and every lot version on record. That used to
            # happen silently when someone retyped an existing test name
            # (e.g. "Glucose" twice): the test's lot history disappeared and
            # older QC dates lost their mean/SD. Refuse, and point at the
            # right place for each intent.
            st.error(
                f"⛔ A test with this name already exists (`{test_id}`). Creating it again would "
                "replace its control levels and its whole lot history.\n\n"
                "- Adding a new control lot? Use the **🧪 New lot for existing level** tab.\n"
                "- Fixing a mistake in the existing test? Edit the data file directly, or ask for "
                "a proper edit screen.\n"
                "- A genuinely different analyte? Give it a different name."
            )
        elif any(li["sd"] <= 0 for li in level_inputs):
            st.error("SD must be greater than 0 for every level (needed for Z-score calculation).")
        elif any(li["mean"] <= 0 for li in level_inputs):
            st.error("Mean must be greater than 0 for every level (a control with a target of 0 "
                     "cannot produce a Z-score).")
        elif bad_expiry:
            st.error(f"Expiry date is before the effective date for: {', '.join(bad_expiry)}. "
                     "Fix the dates and try again.")
        else:
            levels = {}
            for i, li in enumerate(level_inputs):
                level_id = f"level_{i+1}"
                version = LevelVersion(
                    effective_from=effective_from.isoformat(),
                    lot_number=li["lot"] or "N/A",
                    expiry_date=li["expiry"].isoformat() if li["expiry"] else None,
                    mean=li["mean"],
                    sd=li["sd"],
                )
                levels[level_id] = ControlLevel(level_id=level_id, control_name=li["name"], versions=[version])

            td = TestDefinition(
                test_id=test_id, test_name=test_name.strip(), unit=unit.strip(), method=method.strip(),
                levels=levels, active=True,
                created_at=dt.datetime.now().isoformat(), updated_at=dt.datetime.now().isoformat(),
            )
            try:
                data_manager.save_test_definition(td.to_dict(), commit_message=f"Add test: {test_name}")
            except Exception as exc:
                st.error(f"⛔ Not saved — the storage write failed: {exc}\n\n"
                         "Nothing was written. Check the connection/secrets and try again.")
                st.stop()
            st.success(f"Saved **{test_name}** with {n_levels} control level(s).")
            st.rerun()

# ---------------------------------------------------------------------------
# View / edit
# ---------------------------------------------------------------------------
with tab_edit:
    if not defs:
        st.info("No tests configured yet.")
    for test_id, t in defs.items():
        td = TestDefinition.from_dict(t)
        with st.expander(f"{td.test_name} ({td.unit})"):
            for level_id, lvl in td.levels.items():
                active = lvl.active_version()
                st.markdown(f"**{lvl.control_name}**")
                if active:
                    st.write(
                        f"Active lot: `{active.lot_number}` · Mean: {active.mean:g} · "
                        f"SD: {active.sd:g} · CV%: {active.cv_percent}% · "
                        f"Effective from: {active.effective_from}"
                        + (f" · Expires: {active.expiry_date}" if active.expiry_date else "")
                    )
                elif lvl.versions:
                    next_start = sorted(v.effective_from for v in lvl.versions)[0]
                    st.error(f"⚠️ No lot is active for today — the earliest configured lot "
                             f"doesn't start until {next_start}. QC Entry will skip this level "
                             f"until then.")
                else:
                    st.warning("No lot configured yet for this level.")
                if len(lvl.versions) > 1:
                    st.caption(f"{len(lvl.versions)} lot versions on record (history preserved for scoring old QC).")
            active_toggle = st.checkbox("Active", value=td.active, key=f"active_{test_id}")
            if active_toggle != td.active:
                td.active = active_toggle
                td.updated_at = dt.datetime.now().isoformat()
                try:
                    data_manager.save_test_definition(
                        td.to_dict(), commit_message=f"Update active flag: {td.test_name}")
                except Exception as exc:
                    st.error(f"⛔ The active flag was NOT saved: {exc}")
                    st.stop()
                st.rerun()

# ---------------------------------------------------------------------------
# New lot version for an existing level
# ---------------------------------------------------------------------------
with tab_lot:
    if not defs:
        st.info("No tests configured yet.")
    else:
        st.subheader("Register a new control lot")
        st.caption(
            "Use this when you open a new control lot / recalibrate. It keeps the OLD mean/SD "
            "for scoring past QC results, and applies the NEW mean/SD from the effective date onward."
        )
        test_id = st.selectbox("Test", list(defs.keys()), format_func=lambda k: defs[k]["test_name"])
        td = TestDefinition.from_dict(defs[test_id])
        level_id = st.selectbox("Control level", list(td.levels.keys()),
                                 format_func=lambda k: td.levels[k].control_name)

        with st.form("new_lot_form"):
            c1, c2, c3, c4 = st.columns(4)
            lot = c1.text_input("New lot number")
            expiry = c2.date_input("Expiry date", value=None)
            mean = c3.number_input("New mean", step=0.01, format="%.3f")
            sd = c4.number_input("New SD", step=0.001, format="%.4f")
            eff = st.date_input("Effective from", value=dt.date.today())
            submitted_lot = st.form_submit_button("Add lot version")

        if submitted_lot:
            if sd <= 0:
                st.error("SD must be greater than 0.")
            elif mean <= 0:
                st.error("Mean must be greater than 0 (a target of 0 cannot produce a Z-score).")
            elif expiry and expiry < eff:
                st.error("Expiry date can't be before the effective date.")
            elif td.levels[level_id].has_duplicate_effective_date(eff.isoformat()):
                st.error(
                    f"A lot version for {td.levels[level_id].control_name} is already effective "
                    f"from {eff.isoformat()}. Pick a different effective date, or edit that entry "
                    "directly in the data file if this was a mistake."
                )
            else:
                version = LevelVersion(
                    effective_from=eff.isoformat(), lot_number=lot or "N/A",
                    expiry_date=expiry.isoformat() if expiry else None, mean=mean, sd=sd,
                )
                td.levels[level_id].versions.append(version)
                td.updated_at = dt.datetime.now().isoformat()
                try:
                    data_manager.save_test_definition(
                        td.to_dict(), commit_message=f"New lot for {td.test_name}/{level_id}: {lot}"
                    )
                except Exception as exc:
                    st.error(f"⛔ The new lot was NOT saved: {exc}")
                    st.stop()
                st.success(f"New lot `{lot}` added for {td.levels[level_id].control_name}, effective {eff}.")
                st.rerun()


# ---------------------------------------------------------------------------
# Quality goals for Sigma-metrics (TEa + EQA/peer bias)
# ---------------------------------------------------------------------------
with tab_goals:
    if not defs:
        st.info("No tests configured yet.")
    else:
        st.subheader("Quality goals per test")
        st.caption(
            "Used by the **Sigma & Trends** page and the monthly report: "
            "Sigma = (TEa% − |Bias%|) / CV%. TEa can be 'X% or Y units, whichever is greater' "
            "(the CLIA format). Bias is best taken from EQA / peer-group results; leave it empty "
            "to estimate it from the control's target mean."
        )
        g_test_id = st.selectbox("Test", list(defs.keys()), format_func=lambda k: defs[k]["test_name"],
                                 key="goals_test")
        gtd = TestDefinition.from_dict(defs[g_test_id])
        sug = suggest_clia_tea(gtd.test_name)
        if sug:
            pct_txt = f"±{sug['pct']:g}%" if sug.get("pct") else ""
            abs_txt = f"±{sug['abs_value']:g} {sug['abs_unit']}" if sug.get("abs_value") else ""
            both = " or ".join(x for x in (pct_txt, abs_txt) if x)
            st.info(
                f"💡 CLIA acceptance limit (in force since July 2024) for **{sug['label']}**: "
                f"{both}{' (whichever is greater)' if pct_txt and abs_txt else ''}. "
                f"Check the unit matches **{gtd.unit or 'your unit'}** before using it."
                + (f"\n\n⚠️ {sug['note']}" if sug.get("note") else "")
            )
        else:
            st.caption("No CLIA suggestion for this test name — enter TEa from your chosen source "
                       "(e.g. EFLM biological variation, RCPA, manufacturer claim).")

        with st.form("goals_form"):
            c1, c2, c3 = st.columns(3)
            tea_pct = c1.number_input("TEa (%)", min_value=0.0, step=0.5, format="%.2f",
                                      value=float(gtd.tea_percent if gtd.tea_percent is not None
                                                  else (sug.get("pct") or 0.0) if sug else 0.0))
            tea_abs = c2.number_input(f"TEa absolute ({gtd.unit or 'test unit'}) — optional",
                                      min_value=0.0, step=0.1, format="%.3f",
                                      value=float(gtd.tea_abs if gtd.tea_abs is not None else 0.0))
            tea_src = c3.text_input("TEa source", value=gtd.tea_source or ("CLIA 2024" if sug else ""))
            c4, c5 = st.columns(2)
            use_bias = c4.checkbox("I have an EQA / peer bias for this test",
                                   value=gtd.bias_percent is not None)
            bias = c4.number_input("Bias (%) — signed, e.g. -2.5", step=0.1, format="%.2f",
                                   value=float(gtd.bias_percent or 0.0))
            bias_src = c5.text_input("Bias source (e.g. 'EQA Oct 2026', 'Peer group')",
                                     value=gtd.bias_source)
            save_goals = st.form_submit_button("Save quality goals")

        if save_goals:
            if tea_pct <= 0 and tea_abs <= 0:
                st.error("Enter a TEa % or an absolute TEa (or both).")
            else:
                gtd.tea_percent = tea_pct if tea_pct > 0 else None
                gtd.tea_abs = tea_abs if tea_abs > 0 else None
                gtd.tea_source = tea_src.strip()
                gtd.bias_percent = float(bias) if use_bias else None
                gtd.bias_source = bias_src.strip() if use_bias else ""
                gtd.updated_at = dt.datetime.now().isoformat()
                try:
                    data_manager.save_test_definition(
                        gtd.to_dict(), commit_message=f"Quality goals for {gtd.test_name}"
                    )
                except Exception as exc:
                    st.error(f"⛔ The quality goals were NOT saved: {exc}")
                    st.stop()
                st.success(f"Saved quality goals for **{gtd.test_name}**.")
                st.rerun()
