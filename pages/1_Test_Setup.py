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

from core.date_utils import lab_now, lab_today
from core import auth, data_manager
from core.limits_check import confirmation, is_confirmed, out_of_order, saved_lot_reasons, suspicious_limits
from core.models import TestDefinition, ControlLevel, LevelVersion
from core.run_assembly import runs_changed_by_new_limits
from core.sigma import suggest_clia_tea

st.set_page_config(page_title="Test Setup — Orange Lab QC", page_icon="⚙️", layout="wide")

if not auth.require_login():
    st.stop()
auth.logout_button()

if not auth.require_admin():
    st.stop()

st.title("⚙️ Test Setup")
st.caption("Define analytes and control levels for the BIOBASE BK-280.")

# A saved form starts empty again: what was typed for one test or level must not wait in the
# boxes for the next one. The message survives the rerun that clears them.
_round = st.session_state.setdefault("setup_round", 0)
if "setup_saved" in st.session_state:
    st.success(st.session_state.pop("setup_saved"))
if "setup_review" in st.session_state:
    st.warning(st.session_state.pop("setup_review"))


def _store(test, message, commit_message):
    """Save the definition, say so on the next run, and start with empty forms."""
    try:
        data_manager.save_test_definition(test.to_dict(), commit_message=commit_message)
    except Exception as exc:
        st.error(f"⛔ Not saved — the storage write failed: {exc}\n\n"
                 "Reload the page to see whether it was stored, then try again.")
        st.stop()
    for k in ("pending_test", "pending_lot", "pending_fix"):
        st.session_state.pop(k, None)
    st.session_state["setup_saved"] = message
    st.session_state["setup_round"] = _round + 1
    st.rerun()


def _look_again(typed, reasons, key):
    """The values as typed look wrong: show why, and save them only when an admin says so."""
    with st.container(border=True):
        st.warning("### ⚠️ Not saved yet: check the mean and SD against the control insert\n"
                   "المتوسط أو الـ SD شكله مكتوب غلط. راجعه على ورقة الكنترول قبل الحفظ.\n\n"
                   + "\n".join(f"- {r}" for r in reasons))
        st.caption("Typed: " + " · ".join(typed) + ". Wrong value? Correct it in the form above and save again.")
        return st.button("The values match the insert: save them", key=key)


def _lot_text(v):
    """One saved lot in a line, for the change log and the correction form."""
    return (f"lot `{v['lot_number']}` {v['mean']:g} ± {v['sd']:g} from {v['effective_from']}"
            + (f", expires {v['expiry_date']}" if v.get("expiry_date") else ""))


defs = data_manager.load_test_definitions().get("tests", {})

tab_new, tab_edit, tab_lot, tab_goals, tab_fix = st.tabs(
    ["➕ New test", "✏️ View / edit tests", "🧪 New lot for existing level", "🎯 Quality goals (TEa / Bias)",
     "🛠️ Correct a saved lot"]
)

# ---------------------------------------------------------------------------
# New test
# ---------------------------------------------------------------------------
with tab_new:
    st.subheader("Create a new test")
    with st.form("new_test_form"):
        c1, c2, c3 = st.columns(3)
        test_name = c1.text_input("Test name (e.g. Glucose)", key=f"name_{_round}")
        unit = c2.text_input("Unit (e.g. mg/dL)", key=f"unit_{_round}")
        method = c3.text_input("Method (optional)", key=f"method_{_round}")

        n_levels = st.radio("Number of control levels", [1, 2, 3], index=1, horizontal=True)

        st.markdown("**Control level details**")
        level_inputs = []
        default_names = ["Level 1 (Low)", "Level 2 (Normal)", "Level 3 (High)"]
        for i in range(n_levels):
            with st.expander(default_names[i], expanded=True):
                lc1, lc2, lc3, lc4 = st.columns(4)
                lot = lc1.text_input("Lot number", key=f"lot_{_round}_{i}")
                expiry = lc2.date_input("Expiry date", key=f"exp_{_round}_{i}", value=None)
                mean = lc3.number_input("Mean", key=f"mean_{_round}_{i}", step=0.01, format="%.3f")
                sd = lc4.number_input("SD", key=f"sd_{_round}_{i}", step=0.001, format="%.4f")
                level_inputs.append({"name": default_names[i], "lot": lot, "expiry": expiry,
                                      "mean": mean, "sd": sd})

        effective_from = st.date_input("Effective from", value=lab_today())
        submitted = st.form_submit_button("Save test")

    if submitted:
        st.session_state.pop("pending_test", None)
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
                "- Fixing a wrong mean, SD, lot number or date? Use the **🛠️ Correct a saved lot** tab.\n"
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
                created_at=lab_now().isoformat(), updated_at=lab_now().isoformat(),
            )
            reasons = []
            for level_id, lvl in td.levels.items():
                # each level is compared with the ones before it, so a pair is named once
                before = {li["name"]: li for li in level_inputs[:int(level_id[-1]) - 1]}
                found = suspicious_limits(lvl.versions[0].mean, lvl.versions[0].sd, others=before)
                reasons += [f"**{lvl.control_name}**: {r}" for r in found]
            reasons += out_of_order(level_inputs)
            if reasons:
                st.session_state["pending_test"] = {"test": td.to_dict(), "reasons": reasons}
            else:
                _store(td, f"Saved **{td.test_name}** with {n_levels} control level(s).",
                       f"Add test: {td.test_name}")

    pending = st.session_state.get("pending_test")
    if pending and _look_again(
            [f"{lvl['control_name']} {lvl['versions'][0]['mean']:g} ± {lvl['versions'][0]['sd']:g}"
             for lvl in pending["test"]["levels"].values()], pending["reasons"], "confirm_new_test"):
        td = TestDefinition.from_dict(pending["test"])
        td.limits_confirmed = [confirmation(level_id, lvl.versions[0], auth.current_operator(), lab_now().isoformat())
                               for level_id, lvl in td.levels.items()]
        _store(td, f"Saved **{td.test_name}** with {len(td.levels)} control level(s). Mean and SD confirmed by "
                   f"{auth.current_operator()}.", f"Add test: {td.test_name} (unusual mean/SD confirmed)")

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
                    unusual = saved_lot_reasons(td, level_id, active)
                    if unusual:
                        st.warning("⚠️ This lot's mean/SD may be mistyped: check it against the control insert. "
                                   + " ".join(unusual))
                        if st.button("The values match the insert", key=f"confirm_{test_id}_{level_id}"):
                            td.limits_confirmed.append(confirmation(level_id, active, auth.current_operator(),
                                                                    lab_now().isoformat()))
                            td.updated_at = lab_now().isoformat()
                            _store(td, f"Mean and SD of {td.test_name}, {lvl.control_name} confirmed.",
                                   f"Mean/SD confirmed: {td.test_name}/{level_id} lot {active.lot_number}")
                elif lvl.versions:
                    next_start = sorted(v.effective_from for v in lvl.versions)[0]
                    st.error(f"⚠️ No lot is active for today — the earliest configured lot "
                             f"doesn't start until {next_start}. QC Entry will skip this level "
                             f"until then.")
                else:
                    st.warning("No lot configured yet for this level.")
                if len(lvl.versions) > 1:
                    st.caption(f"{len(lvl.versions)} lot versions on record (history preserved for scoring old QC).")
                for c in reversed([c for c in td.lot_changes if c["level_id"] == level_id]):
                    st.caption(f"🛠️ {c['at'][:16].replace('T', ' ')} · {c['by']} corrected {_lot_text(c['old'])} → "
                               f"{_lot_text(c['new'])} · reason: {c['reason']}")
            active_toggle = st.checkbox("Active", value=td.active, key=f"active_{test_id}")
            if active_toggle != td.active:
                td.active = active_toggle
                td.updated_at = lab_now().isoformat()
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

        # Keyed by test and level: with one form for all, the mean and SD typed for one level stayed
        # in the boxes when the level was changed, and were saved on the other one.
        _k = f"{_round}_{test_id}_{level_id}"
        in_force = td.levels[level_id].active_version()
        if in_force:
            st.caption(f"In force now: lot `{in_force.lot_number}`, mean {in_force.mean:g} ± {in_force.sd:g} {td.unit}")
        with st.form(f"new_lot_form_{_k}"):
            c1, c2, c3, c4 = st.columns(4)
            lot = c1.text_input("New lot number", key=f"new_lot_{_k}")
            expiry = c2.date_input("Expiry date", value=None, key=f"new_exp_{_k}")
            mean = c3.number_input("New mean", step=0.01, format="%.3f", key=f"new_mean_{_k}")
            sd = c4.number_input("New SD", step=0.001, format="%.4f", key=f"new_sd_{_k}")
            eff = st.date_input("Effective from", value=lab_today(), key=f"new_eff_{_k}")
            submitted_lot = st.form_submit_button("Add lot version")

        if submitted_lot:
            st.session_state.pop("pending_lot", None)
            if sd <= 0:
                st.error("SD must be greater than 0.")
            elif mean <= 0:
                st.error("Mean must be greater than 0 (a target of 0 cannot produce a Z-score).")
            elif expiry and expiry < eff:
                st.error("Expiry date can't be before the effective date.")
            elif td.levels[level_id].has_duplicate_effective_date(eff.isoformat()):
                st.error(
                    f"A lot version for {td.levels[level_id].control_name} is already effective "
                    f"from {eff.isoformat()}. If its values were typed wrong, correct it in the "
                    "**🛠️ Correct a saved lot** tab. For another new lot, pick a different date."
                )
            else:
                version = LevelVersion(
                    effective_from=eff.isoformat(), lot_number=lot or "N/A",
                    expiry_date=expiry.isoformat() if expiry else None, mean=mean, sd=sd,
                )
                td.levels[level_id].versions.append(version)
                td.updated_at = lab_now().isoformat()
                reasons = saved_lot_reasons(td, level_id, version)
                if reasons:
                    st.session_state["pending_lot"] = {"where": [test_id, level_id], "version": version.to_dict(),
                                                       "reasons": reasons}
                else:
                    _store(td, f"New lot `{version.lot_number}` added for {td.test_name}, "
                               f"{td.levels[level_id].control_name}, effective {eff}.",
                           f"New lot for {td.test_name}/{level_id}: {lot}")

        pending = st.session_state.get("pending_lot")
        if pending and pending["where"] != [test_id, level_id]:
            st.session_state.pop("pending_lot")       # another test or level was picked since
        elif pending and _look_again(
                [f"{td.test_name}, {td.levels[level_id].control_name}, lot {pending['version']['lot_number']}: "
                 f"{pending['version']['mean']:g} ± {pending['version']['sd']:g}"],
                pending["reasons"], "confirm_new_lot"):
            td = TestDefinition.from_dict(defs[test_id])
            version = LevelVersion.from_dict(pending["version"])
            if td.levels[level_id].has_duplicate_effective_date(version.effective_from):
                st.error("A lot with this effective date was saved in the meantime. Nothing was saved.")
                st.stop()
            td.levels[level_id].versions.append(version)
            td.limits_confirmed.append(confirmation(level_id, version, auth.current_operator(), lab_now().isoformat()))
            td.updated_at = lab_now().isoformat()
            _store(td, f"New lot `{version.lot_number}` added for {td.test_name}, {td.levels[level_id].control_name}. "
                       f"Mean and SD confirmed by {auth.current_operator()}.",
                   f"New lot for {td.test_name}/{level_id}: {version.lot_number} (unusual mean/SD confirmed)")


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

        with st.form(f"goals_form_{g_test_id}"):
            c1, c2, c3 = st.columns(3)
            tea_pct = c1.number_input("TEa (%)", key=f"tea_pct_{g_test_id}", min_value=0.0, step=0.5, format="%.2f",
                                      value=float(gtd.tea_percent if gtd.tea_percent is not None
                                                  else (sug.get("pct") or 0.0) if sug else 0.0))
            tea_abs = c2.number_input(f"TEa absolute ({gtd.unit or 'test unit'}) — optional",
                                      key=f"tea_abs_{g_test_id}", min_value=0.0, step=0.1, format="%.3f",
                                      value=float(gtd.tea_abs if gtd.tea_abs is not None else 0.0))
            tea_src = c3.text_input("TEa source", key=f"tea_src_{g_test_id}", value=gtd.tea_source or ("CLIA 2024" if sug else ""))
            c4, c5 = st.columns(2)
            use_bias = c4.checkbox("I have an EQA / peer bias for this test", key=f"use_bias_{g_test_id}",
                                   value=gtd.bias_percent is not None)
            bias = c4.number_input("Bias (%) — signed, e.g. -2.5", key=f"bias_{g_test_id}", step=0.1, format="%.2f",
                                   value=float(gtd.bias_percent or 0.0))
            bias_src = c5.text_input("Bias source (e.g. 'EQA Oct 2026', 'Peer group')", key=f"bias_src_{g_test_id}",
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
                gtd.updated_at = lab_now().isoformat()
                try:
                    data_manager.save_test_definition(
                        gtd.to_dict(), commit_message=f"Quality goals for {gtd.test_name}"
                    )
                except Exception as exc:
                    st.error(f"⛔ The quality goals were NOT saved: {exc}")
                    st.stop()
                st.success(f"Saved quality goals for **{gtd.test_name}**.")
                st.rerun()

# ---------------------------------------------------------------------------
# Correct a lot that was saved with a wrong value
# ---------------------------------------------------------------------------
def _runs_to_look_at(test, level_id, old, new):
    """Saved results that were judged on the wrong limits: named, never changed."""
    later = sorted(v.effective_from for v in test.levels[level_id].versions if v.effective_from > old["effective_from"])
    months = data_manager.months_between(old["effective_from"], lab_today().isoformat())[-24:]
    lines = []
    records = [r for r in data_manager.load_qc_records_range(months) if r["test_id"] == test.test_id]
    for branch in sorted({r["branch"] for r in records}):
        found = runs_changed_by_new_limits([r for r in records if r["branch"] == branch], level_id, old, new,
                                           until=later[0] if later else "")
        if found["judged"]:
            line = f"{branch}: {found['judged']} saved result(s) were judged on the old values."
            if found["runs"]:
                line += " With the corrected ones the verdict would differ in: " + "; ".join(
                    f"{h['date']} run {h['run_number']} ({'/'.join(h['was'])} → {'/'.join(h['now'])})"
                    for h in found["runs"][:15])
                if len(found["runs"]) > 15:
                    line += f"; and {len(found['runs']) - 15} more"
            else:
                line += " The corrected values give the same verdicts."
            lines.append(line)
    return lines


def _save_correction(test, level_id, index, new, reason, confirmed):
    old = test.levels[level_id].versions[index].to_dict()
    test.levels[level_id].versions[index] = LevelVersion.from_dict(new)
    test.lot_changes.append({"level_id": level_id, "at": lab_now().isoformat(), "by": auth.current_operator(),
                             "reason": reason, "old": old, "new": new})
    if confirmed:
        test.limits_confirmed.append(confirmation(level_id, test.levels[level_id].versions[index],
                                                  auth.current_operator(), lab_now().isoformat()))
    test.updated_at = lab_now().isoformat()
    limits_changed = (old["mean"], old["sd"]) != (new["mean"], new["sd"])
    try:
        lines = _runs_to_look_at(test, level_id, old, new) if limits_changed else []
    except Exception as exc:
        lines = [f"The saved results could not be checked against the corrected values: {exc}"]
    if lines:
        st.session_state["setup_review"] = (
            "Saved results and their verdicts were NOT changed. Look at them in QC History:\n\n"
            + "\n".join(f"- {line}" for line in lines))
    _store(test, f"Corrected {test.test_name}, {test.levels[level_id].control_name}: {_lot_text(old)} → {_lot_text(new)}.",
           f"Lot corrected: {test.test_name}/{level_id} {old['lot_number']} {old['mean']:g}/{old['sd']:g} -> "
           f"{new['lot_number']} {new['mean']:g}/{new['sd']:g}")


with tab_fix:
    if not defs:
        st.info("No tests configured yet.")
    else:
        st.subheader("Correct a saved lot")
        st.caption(
            "For a mean, SD, lot number or date that was typed wrong. الأرقام المصححة بتتطبق على النتايج الجاية بس. "
            "Results already saved keep the values and the verdict they were judged with, and the change is logged "
            "with your name. For a real new lot use the **🧪 New lot** tab."
        )
        f1, f2, f3 = st.columns(3)
        fix_test = f1.selectbox("Test", list(defs.keys()), format_func=lambda k: defs[k]["test_name"], key="fix_test")
        ftd = TestDefinition.from_dict(defs[fix_test])
        fix_level = f2.selectbox("Control level", list(ftd.levels.keys()), key=f"fix_level_{fix_test}",
                                 format_func=lambda k: ftd.levels[k].control_name)
        versions = ftd.levels[fix_level].versions
        order = sorted(range(len(versions)), key=lambda i: versions[i].effective_from, reverse=True)
        fix_i = f3.selectbox("Saved lot", order, key=f"fix_lot_{fix_test}_{fix_level}_{_round}",
                             format_func=lambda i: f"{versions[i].lot_number} from {versions[i].effective_from}")
        if fix_i is None:
            st.info("No lot is saved for this level yet.")
        else:
            old = versions[fix_i].to_dict()
            st.caption(f"Saved now: {_lot_text(old)}")
            _f = f"{_round}_{fix_test}_{fix_level}_{old['effective_from']}"
            with st.form(f"fix_lot_form_{_f}"):
                c1, c2, c3, c4 = st.columns(4)
                n_lot = c1.text_input("Correct lot number", value=old["lot_number"], key=f"fix_no_{_f}")
                n_exp = c2.date_input("Correct expiry date", key=f"fix_exp_{_f}",
                                      value=dt.date.fromisoformat(old["expiry_date"]) if old["expiry_date"] else None)
                n_mean = c3.number_input("Correct mean", value=float(old["mean"]), step=0.01, format="%.3f",
                                         key=f"fix_mean_{_f}")
                n_sd = c4.number_input("Correct SD", value=float(old["sd"]), step=0.001, format="%.4f",
                                       key=f"fix_sd_{_f}")
                n_eff = st.date_input("Correct effective date", value=dt.date.fromisoformat(old["effective_from"]),
                                      key=f"fix_eff_{_f}")
                n_reason = st.text_input("Reason (required)", key=f"fix_reason_{_f}")
                submitted_fix = st.form_submit_button("Save the correction")

            if submitted_fix:
                st.session_state.pop("pending_fix", None)
                # a box shows 3 or 4 decimals: a value that was not touched keeps all of its digits
                new = {"effective_from": n_eff.isoformat(), "lot_number": n_lot.strip() or "N/A",
                       "expiry_date": n_exp.isoformat() if n_exp else None, "mean": n_mean, "sd": n_sd}
                others = [v for i, v in enumerate(versions) if i != fix_i]
                if new == old:
                    st.error("Nothing was changed, so nothing was saved.")
                elif not n_reason.strip():
                    st.error("Write the reason: it is kept with the change. Nothing was saved.")
                elif n_sd <= 0 or n_mean <= 0:
                    st.error("Mean and SD must be greater than 0. Nothing was saved.")
                elif n_exp and n_exp < n_eff:
                    st.error("Expiry date can't be before the effective date. Nothing was saved.")
                elif any(v.effective_from == new["effective_from"] for v in others):
                    st.error(f"Another lot of this level already starts on {new['effective_from']}. Nothing was saved.")
                else:
                    was_confirmed = is_confirmed(ftd, fix_level, versions[fix_i])
                    trial = TestDefinition.from_dict(ftd.to_dict())
                    trial.levels[fix_level].versions[fix_i] = LevelVersion.from_dict(new)
                    same_limits = (old["mean"], old["sd"]) == (new["mean"], new["sd"])
                    reasons = [] if same_limits and was_confirmed else saved_lot_reasons(
                        trial, fix_level, trial.levels[fix_level].versions[fix_i])
                    if reasons:
                        st.session_state["pending_fix"] = {"where": [fix_test, fix_level, old], "new": new,
                                                           "why": n_reason.strip(), "reasons": reasons}
                    else:
                        _save_correction(ftd, fix_level, fix_i, new, n_reason.strip(), same_limits and was_confirmed)

            pending = st.session_state.get("pending_fix")
            if pending and pending["where"] != [fix_test, fix_level, old]:
                st.session_state.pop("pending_fix")
            elif pending and _look_again([f"{ftd.test_name}, {ftd.levels[fix_level].control_name}: "
                                          f"{_lot_text(pending['new'])}"], pending["reasons"], "confirm_fix"):
                _save_correction(ftd, fix_level, fix_i, pending["new"], pending["why"], True)
