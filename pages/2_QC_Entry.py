"""
pages/2_📝_QC_Entry.py
------------------------
Enter today's control result(s) and get an INSTANT, explained Westgard
verdict — not just a rule code:

    Status: REJECT
    Violated Rule: 1-3s
    Interpretation: Random error suspected
    Recommended Action: Do not release patient results. Investigate ...

If you enter both Level 1 and Level 2 for the same run, within-run rules
(2-2s within-run, R-4s) are checked too.

Fixed after review:
  - History fed to the engine is now filtered by BRANCH as well as test —
    previously two branches' independent QC could be treated as one
    continuous series, which could fire a false 2-2s/4-1s/10x.
  - History window is no longer a fixed "last 3 months" (too short for a
    low-frequency test to ever accumulate 10-12 points) — it now uses
    `data_manager.load_qc_history_for_level`, which searches backward
    until enough points are found.
  - Duplicate submissions (same branch/test/level/date/run entered twice,
    e.g. a double-click) are now blocked with a clear message.
  - Each saved record stores which rule set / engine version produced its
    verdict, and is skipped with a clear warning if no control lot was
    configured yet for the chosen date (instead of silently scoring
    against a lot that didn't exist yet on that date).
"""


import streamlit as st

from core.date_utils import lab_now, lab_today
from core import auth, data_manager
from core.models import TestDefinition, QCRecord, QCPoint
from core.limits_check import saved_lot_reasons
from core.run_assembly import (expected_levels, is_same_press, merge_run_points, missing_levels,
                               point_from_record)
from core.westgard_engine import counted_history, evaluate_run, status_by_level, ENGINE_VERSION

st.set_page_config(page_title="QC Entry — Orange Lab QC", page_icon="📝", layout="wide")

if not auth.require_login():
    st.stop()
auth.logout_button()

st.title("📝 QC Entry")

# Deferred form reset: after a successful save we clear the entry widgets on
# the next rerun, so the technologist can still read the verdict that was
# just saved instead of the page blanking out under them.
# Pressing Save again straight after a save (a double tap) keeps the form: clearing it then
# replaced the verdict with "select at least one level".
# Only the levels that were saved are cleared: the other level of the same run may be what the
# technologist is ticking right now.
_pressed_save = st.session_state.pop("qc_save_pressed", False)
if not _pressed_save:
    _saved = st.session_state.pop("qc_clear_entry_form", ())
    for _k in [k for k in st.session_state
               if _saved and (k.startswith(("run_number_", "restart_")) or k in {f"{p}_{s}" for p in ("inc", "val") for s in _saved})]:
        st.session_state.pop(_k, None)

defs = data_manager.load_test_definitions().get("tests", {})
defs = {k: v for k, v in defs.items() if v.get("active", True)}
if not defs:
    st.info("No active tests configured. Add one on the **Test Setup** page first.")
    st.stop()

branch = auth.current_branch()

test_id = st.selectbox("Test", list(defs.keys()), format_func=lambda k: defs[k]["test_name"])
td = TestDefinition.from_dict(defs[test_id])

c1, c2 = st.columns(2)
run_date = c1.date_input("Date", value=lab_today())
extended_rules = c2.checkbox("Apply extended rules (8x / 9x / 12x / 7T)", value=False,
                              help="Off by default — matches the classic 6-rule Westgard multirule. "
                                   "Turn on only if your QC SOP specifies it.")

# ---------------------------------------------------------------------------
# Load enough history PER LEVEL, isolated to this branch, to safely evaluate
# every rule (including 10x/12x/7T which need up to 12 prior points).
# ---------------------------------------------------------------------------
same_day_runs = data_manager.records_on_date(test_id, branch, run_date.isoformat())
needed = expected_levels(defs[test_id], run_date.isoformat())
last_run = max(same_day_runs, default=0)
waiting = missing_levels(needed, same_day_runs[last_run]) if last_run else {}
# A level entered on its own completes the last run. It used to open a new run, so Level 1 and
# Level 2 entered one after the other were never compared and an R-4s or a 2-2s came out as two
# warnings.
default_run = last_run if waiting else last_run + 1
_run_key = f"run_number_{branch}_{test_id}_{run_date.isoformat()}"
if waiting:
    st.info(f"⏳ Run {last_run} is waiting for **{', '.join(waiting.values())}**. Enter it here and the run "
            "is judged as a whole. For a separate new run, change the run number.")
# Keyed by test, branch and date on purpose: without a key the widget keeps whatever value it
# had, so changing the date left the previous day's run number in the box and
# the run was saved under the wrong number (which then broke the run grouping
# and the across-run rules that depend on run order).
run_number = st.number_input("Run number", min_value=1, value=default_run, step=1,
                              key=_run_key)

# History = results STRICTLY BEFORE this run (earlier dates, or earlier runs
# of the same date). A backdated entry is not judged against later results.
# One backward scan for every level of this test (each month file is read
# once, not once per level — every read is an HTTP call in GitHub mode).
history_by_level = data_manager.load_qc_history_for_levels(
    test_id=test_id, level_ids=list(td.levels), branch=branch,
    before_date=run_date.isoformat(), before_run=int(run_number),
)
history_raw_all = [r for recs in history_by_level.values() for r in recs]

st.markdown("### Enter control result(s) for this run")
level_values = {}
for level_id, lvl in td.levels.items():
    version = lvl.active_version(on_date=run_date.isoformat())
    if not version:
        st.warning(f"⚠️ No control lot is configured for **{lvl.control_name}** effective on "
                   f"{run_date.isoformat()} — check Test Setup. Skipped.")
        continue
    if version.expiry_date and version.expiry_date < run_date.isoformat():
        st.warning(f"⚠️ **{lvl.control_name}** lot `{version.lot_number}` expired on "
                   f"{version.expiry_date}. Verify control integrity before accepting this run.")

    unusual = saved_lot_reasons(td, level_id, version)
    if unusual:
        st.warning(f"⚠️ **{lvl.control_name}**: this lot's mean/SD may be mistyped, so its verdict may be "
                   f"wrong. {' '.join(unusual)} An admin can confirm or replace it in Test Setup.")

    cols = st.columns([2, 1, 1])
    # Unticked + empty by default: a level that was forgotten must NOT be
    # saved as a result of 0 (which would be a false reject).
    include = cols[0].checkbox(f"{lvl.control_name}  ·  lot {version.lot_number}  ·  "
                                f"mean {version.mean:g} ± {version.sd:g}", value=False,
                                key=f"inc_{test_id}_{level_id}")
    # Keyed by test: with one key for all tests, a result typed for Glucose stayed in the box
    # when the test was changed and was saved as Urea.
    val = cols[1].number_input("Result", key=f"val_{test_id}_{level_id}", value=None, step=0.01, format="%.3f",
                                label_visibility="collapsed", placeholder="result")
    if include:
        level_values[level_id] = (val, version)

# A calibration ends the series: without a place to write it down, the ten results that were
# rejected before it went on rejecting every good result after it.
_last_raw = max(history_raw_all, key=lambda r: (r["date"], int(r["run_number"])), default=None)
_last_rejects = [r for r in history_raw_all if _last_raw and r["overall_status"] == "reject"
                 and (r["date"], int(r["run_number"])) == (_last_raw["date"], int(_last_raw["run_number"]))]
if _last_rejects:
    st.info(f"The last run ({_last_raw['date']} run {_last_raw['run_number']}) was a **REJECT**. If the cause was "
            "fixed since then (a calibration, new reagent, a repair), tick the box below. Without it the results "
            "before the fix are still counted with this one.")
_rk = f"{branch}_{test_id}_{run_date.isoformat()}"
restart = st.checkbox("🔧 A calibration or another corrective action was done since the last run  ·  "
                      "اتعملت معايرة أو إجراء تصحيحي بعد آخر run", value=False, key=f"restart_{_rk}",
                      help="The rules that count several runs (2-2s, 4-1s, 10x…) start again from this run. "
                           "1-2s and 1-3s still judge this result. The action is saved with your name.")
restart_what, restart_note = None, ""
if restart:
    r1, r2 = st.columns(2)
    restart_what = r1.selectbox("What was done", ["Calibration", "New reagent", "Maintenance / part replaced", "Other"],
                                index=None, key=f"restart_what_{_rk}", placeholder="choose")
    restart_note = r2.text_input("Note (required for Other)", key=f"restart_note_{_rk}")


def _on_save():
    data_manager.refresh_reads()
    st.session_state["qc_save_pressed"] = True


def _as_new_run(number):
    st.session_state[_run_key] = number


submitted = st.button("🔎 Evaluate & Save", type="primary", width="stretch",
                      on_click=_on_save)

if submitted:
    if not level_values:
        st.error("Select at least one control level and enter a result.")
        st.stop()
    if run_date > lab_today():
        st.error(f"⛔ The date {run_date.isoformat()} is in the future. Nothing was saved — "
                 "pick today's date (a future-dated result would be read as history by later runs).")
        st.stop()
    missing = [td.levels[lid].control_name for lid, (v, _) in level_values.items() if v is None]
    if missing:
        st.error(f"⛔ No result entered for: **{', '.join(missing)}**. Enter the value or untick the "
                 "level. Nothing was saved.")
        st.stop()

    if restart and (not restart_what or (restart_what == "Other" and not restart_note.strip())):
        st.error("⛔ Write what was done (calibration, reagent, repair…) or untick the corrective-action box. "
                 "Nothing was saved.")
        st.stop()

    # ---- duplicate guard: block re-submitting the exact same run ----
    duplicates, just_saved = [], []

    def _my_press(record, value):
        return is_same_press(record, value, auth.current_operator(), lab_now().isoformat())

    for level_id in level_values:
        existing = data_manager.find_existing_record(
            test_id=test_id, level_id=level_id, branch=branch,
            date=run_date.isoformat(), run_number=int(run_number),
        )
        if existing and _my_press(existing, level_values[level_id][0]):
            just_saved.append(level_id)
        elif existing:
            duplicates.append(td.levels[level_id].control_name)
    if duplicates:
        st.error(
            f"⛔ A QC record already exists for {branch} · {td.test_name} · run {run_number} · "
            f"{run_date.isoformat()} for: **{', '.join(duplicates)}**. "
            "Nothing was saved. If you need to correct a result, an admin can correct or delete it "
            "from QC History (section \"Correct / delete a result\") instead of re-entering it."
        )
        st.button(f"➕ It is a repeat: enter it as run {last_run + 1}", on_click=_as_new_run,
                  args=(last_run + 1,), key="qc_as_new_run")
        st.stop()

    yyyymm = run_date.strftime("%Y-%m")
    entered_points = {}
    for level_id, (val, version) in level_values.items():
        entered_points[level_id] = QCPoint(
            level_id=level_id, date=run_date.isoformat(), run_number=int(run_number),
            result=val, mean=version.mean, sd=version.sd, lot=version.lot_number or "", restart=restart)

    # Levels of this SAME run that were saved earlier (e.g. Level 1 entered
    # this morning, Level 2 now). They are part of the run, so the within-run
    # rules must see them — and their stored verdict has to be refreshed,
    # otherwise one run ends up with two different verdicts depending on which
    # level was submitted last.
    existing_same_run = [
        r for r in data_manager.load_qc_records(yyyymm)
        if r["test_id"] == test_id and r["branch"] == branch
        and r["date"] == run_date.isoformat() and int(r["run_number"]) == int(run_number)
        and r["level_id"] not in entered_points
    ]
    # A corrective action belongs to the whole run, whichever level it was ticked with.
    run_restart = next((r["series_restart"] for r in existing_same_run if r.get("series_restart")), None)
    if restart and not run_restart:
        run_restart = {"what": restart_what, "note": restart_note.strip(), "by": auth.current_operator(),
                       "at": lab_now().isoformat()}
    run_points = merge_run_points(entered_points, existing_same_run)
    new_points = list(run_points.values())

    history_points = [point_from_record(r) for r in history_raw_all]

    evaluation = evaluate_run(new_points, history_points, extended_rules=extended_rules)

    def show_verdict(evaluation, points, stored):
        """The verdict of the whole run. A run that still misses a level never releases results."""
        missing_now = {lid: name for lid, name in needed.items() if lid not in points}
        if evaluation.overall_status == "reject":
            st.error("### 🔴 Status: REJECT — do not release patient results")
        elif missing_now:
            st.warning(f"### ⏳ Status: INCOMPLETE — {', '.join(missing_now.values())} not entered yet")
            st.caption(f"Do not release patient results on this level alone. Enter the missing level as run "
                       f"{int(run_number)}: 2-2s within the run and R-4s compare the levels with each other."
                       + (" So far this level is a WARNING." if evaluation.overall_status == "warning" else ""))
        elif evaluation.overall_status == "warning":
            st.warning("### 🟡 Status: WARNING — review before releasing")
        else:
            st.success("### 🟢 Status: IN CONTROL")

        for lid, z in evaluation.per_level_z.items():
            name = td.levels[lid].control_name if lid in td.levels else lid
            st.caption(f"{name}: result = {points[lid].result:g} → Z = {z:+.2f}")
        counted, _ = counted_history(list(points.values()), history_points)
        if any(p.restart for p in points.values()):
            st.caption("🔧 Counting starts again from this run: a corrective action was written down for it.")
        else:
            fresh = [f"{td.levels[lid].control_name} (lot {p.lot or 'N/A'})" for lid, p in points.items()
                     if lid in td.levels and not counted.get(lid)
                     and any(h.level_id == lid for h in history_points)]
            if fresh:
                st.caption("🆕 First result of a new series, so results judged on other limits are not counted with "
                           "it: " + ", ".join(fresh))
        if stored:
            st.caption(
                "ℹ️ This run already had: "
                + ", ".join(sorted(r.get("control_name", r["level_id"]) for r in stored))
                + " saved. The verdict below covers the whole run, and those saved results are updated "
                  "to match it."
            )

        for v in evaluation.violations:
            icon = "🔴" if v.status == "reject" else "🟡"
            with st.container(border=True):
                st.markdown(f"{icon} **Violated Rule: {v.rule_name}**  "
                            f"({'within-run' if v.scope == 'within_run' else 'across-run'})")
                st.markdown(f"**Error type:** {v.error_type}")
                st.markdown(f"**Interpretation:** {v.interpretation}")
                st.markdown(f"**Recommended action:** {v.action}")
        if not evaluation.violations and not missing_now:
            st.info("No Westgard rule violated. Run accepted — patient results may be released.")

    verdict_box = st.empty()
    with verdict_box.container():
        show_verdict(evaluation, run_points, existing_same_run)

    # ---- persist (this is the ONE place a verdict is computed; every
    # other page reads overall_status/violated_rules back, it never
    # recomputes them — see README architecture note) ----
    verdicts = status_by_level(evaluation, list(run_points))

    records_to_save = []
    for level_id, (val, version) in level_values.items():
        rec = QCRecord(
            id=QCRecord.new_id(),
            test_id=td.test_id, test_name=td.test_name,
            level_id=level_id, control_name=td.levels[level_id].control_name,
            branch=branch,
            date=run_date.isoformat(), run_number=int(run_number),
            result=val, unit=td.unit,
            mean_used=version.mean, sd_used=version.sd, lot_number=version.lot_number,
            operator=auth.current_operator(),
            overall_status=verdicts[level_id]["overall_status"],
            violated_rules=verdicts[level_id]["violated_rules"],
            extended_rules_enabled=extended_rules,
            engine_version=ENGINE_VERSION,
            timestamp=lab_now().isoformat(),
            series_restart=run_restart,
        )
        if level_id not in just_saved:
            records_to_save.append(rec.to_dict())

    try:
        if not records_to_save:
            raise data_manager.DuplicateRunError("already saved by this press")
        data_manager.append_qc_records(
            yyyymm, records_to_save,
            commit_message=f"QC entry: {td.test_name} run {run_number} on {run_date.isoformat()} ({branch})"
        )
    except data_manager.DuplicateRunError as exc:
        # the second half of a double tap: the first half has saved exactly these results
        data_manager.refresh_reads()
        stored = [data_manager.find_existing_record(test_id=test_id, level_id=lid, branch=branch,
                                                    date=run_date.isoformat(), run_number=int(run_number))
                  for lid in level_values]
        if not all(r and _my_press(r, level_values[r["level_id"]][0]) for r in stored):
            st.error(f"⛔ Nothing was saved: {exc}. See this run in QC History.")
            st.stop()
    except Exception as exc:
        st.error(f"⛔ The save did not complete: {exc}\n\n"
                 "The verdict above may not be in the QC log: check QC History first. "
                 "Try again; if it keeps failing, check the GitHub token / data repo in the app secrets.")
        st.stop()

    # Read the run back and judge what is really stored. Two people can save Level 1 and Level 2
    # at the same moment, each without seeing the other; whoever is written second finds both here.
    # The stored verdicts that differ are refreshed (update_qc_records audits every change).
    data_manager.refresh_reads()
    try:
        stored_run = data_manager.records_on_date(test_id, branch, run_date.isoformat())[int(run_number)]
    except Exception as exc:
        st.warning(f"⚠️ The result was saved, but the run could not be read back: {exc}. "
                   "Check this run in QC History.")
        stored_run = []
    if {r["level_id"] for r in stored_run} - set(run_points):
        run_points = merge_run_points({}, stored_run)
        evaluation = evaluate_run(list(run_points.values()), history_points, extended_rules=extended_rules)
        verdicts = status_by_level(evaluation, list(run_points))
        with verdict_box.container():
            show_verdict(evaluation, run_points, [r for r in stored_run if r["level_id"] not in entered_points])
    patches = {}
    for r in stored_run:
        new_verdict = verdicts[r["level_id"]]
        if (r.get("overall_status") != new_verdict["overall_status"]
                or r.get("violated_rules") != new_verdict["violated_rules"]):
            patches[r["id"]] = {**new_verdict, "engine_version": ENGINE_VERSION}
        if run_restart and not r.get("series_restart"):
            patches.setdefault(r["id"], {})["series_restart"] = run_restart
    if patches:
        try:
            data_manager.update_qc_records(
                yyyymm, patches,
                commit_message=(f"QC verdict refresh: {td.test_name} run {run_number} on "
                                f"{run_date.isoformat()} ({branch}) — full-run evaluation"),
                actor=auth.current_operator())
        except Exception as exc:
            st.warning(f"⚠️ The new result was saved, but updating the other level(s) of this run "
                       f"failed: {exc}. Their stored verdict is still the old one — re-save this run "
                       "or correct it from QC History.")

    # A level added to an earlier run changes the history of the runs after it.
    if run_date < lab_today() or int(run_number) < last_run:
        later = data_manager.later_runs_to_review(test_id, branch, run_date.isoformat(), int(run_number))
        if later:
            st.warning("These later runs were judged without this result; their saved verdict was NOT changed. "
                       "Look at them again: " + "; ".join(
                           f"{h['date']} run {h['run_number']} ({'/'.join(h['was'])} → {'/'.join(h['now'])})"
                           for h in later[:10]))

    st.toast("Saved to QC log.", icon="✅")
    st.success("Saved. The verdict above is what was written to the QC log — read it before "
               "moving on. The form clears for the next run.")
    # The verdict must stay on screen, so the form is cleared on the NEXT
    # rerun instead of immediately (see the top of this file).
    st.session_state["qc_clear_entry_form"] = [f"{test_id}_{lid}" for lid in level_values]
