"""
pages/4_📋_QC_History.py
--------------------------
Filterable audit trail of every QC run, plus a structured investigation
(CAPA) workflow for rejected runs — required for ISO 15189-style
traceability and useful when Dr. Tarek reviews the QC log.

Fixed after review:
  - CAPA used to be a single free-text box that got overwritten with no
    trace of the previous value. It's now a structured record (incident
    status, immediate action, root cause, corrective action, preventive
    action, recheck QC, responsible person, opened/closed by+when), and
    every edit is captured in an audit trail (see
    core/data_manager.update_qc_record) instead of silently replacing the
    old value.
  - Uses the centralized data_manager.months_between() instead of a
    page-local copy, so this can't silently drift from the other pages'
    date-range logic.
"""

import datetime as dt

import pandas as pd
import streamlit as st

from core.date_utils import lab_now, lab_today
from core import auth, data_manager
from core.followup import REQUIRED_TO_CLOSE, missing_to_close
from core.run_assembly import expected_levels, restart_text, split_pairs, verdicts_of_run

st.set_page_config(page_title="QC History — Orange Lab QC", page_icon="📋", layout="wide")

if not auth.require_login():
    st.stop()
auth.logout_button()

st.title("📋 QC History")

defs = data_manager.load_test_definitions().get("tests", {})

c1, c2, c3, c4 = st.columns(4)
# the home page sends the date of the oldest investigation that is still open
_since = st.session_state.pop("history_from", None)
if _since:
    st.session_state["hist_from"] = min(dt.date.fromisoformat(_since), lab_today() - dt.timedelta(days=30))
st.session_state.setdefault("hist_from", lab_today() - dt.timedelta(days=30))
date_from = c1.date_input("From", key="hist_from")
date_to = c2.date_input("To", value=lab_today())
test_filter = c3.selectbox("Test", ["All"] + list(defs.keys()),
                            format_func=lambda k: "All" if k == "All" else defs[k]["test_name"])
status_filter = c4.selectbox("Status", ["All", "reject", "warning", "in_control"])
branch_filter = st.selectbox("Branch", ["All"] + auth.get_branches())

months = data_manager.months_between(date_from.isoformat(), date_to.isoformat())
records = data_manager.load_qc_records_range(months)
records = [r for r in records if date_from.isoformat() <= r["date"] <= date_to.isoformat()]
if test_filter != "All":
    records = [r for r in records if r["test_id"] == test_filter]
if branch_filter != "All":
    records = [r for r in records if r["branch"] == branch_filter]

# Runs whose levels were saved as two runs (see run_assembly.split_pairs) and that are worse
# together than what was signed. Nothing is changed here: the verdicts stay as they were saved.
_halves = []
for _tid, _br in sorted({(r["test_id"], r["branch"]) for r in records}):
    _own = [r for r in records if (r["test_id"], r["branch"]) == (_tid, _br)]
    for _p in split_pairs(_own, expected_levels(defs.get(_tid, {}), date_to.isoformat())):
        if _p["together"] == "reject" and _p["was"] != "reject":
            _halves.append({"Date": _p["date"], "Branch": _br, "Test": _own[0]["test_name"],
                            "Runs": f"{_p['runs'][0]} + {_p['runs'][1]}", "Saved as": _p["was"].upper(),
                            "Together": "REJECT", "Rule(s)": ", ".join(_p["rules"])})
if _halves:
    st.warning(f"⚠️ {len(_halves)} run(s) were saved in two halves, one level each, and are a REJECT when the "
               "levels are read together. The saved verdicts were not changed — review them:")
    st.dataframe(pd.DataFrame(_halves), width="stretch", hide_index=True)

if status_filter != "All":
    records = [r for r in records if r["overall_status"] == status_filter]
records.sort(key=lambda r: (r["date"], r["run_number"]), reverse=True)

if not records:
    st.info("No QC records match this filter.")
    st.stop()


def _capa_status(r):
    capa = r.get("capa")
    if capa:
        return capa.get("status", "open").upper()
    if r.get("capa_note"):  # legacy free-text note from before this workflow existed
        return "NOTE (legacy)"
    return "-"


df = pd.DataFrame([{
    "Date": r["date"], "Run": r["run_number"], "Branch": r["branch"],
    "Test": r["test_name"], "Level": r["control_name"], "Lot": r.get("lot_number") or "-", "Result": r["result"],
    "Z": round((r["result"] - r["mean_used"]) / r["sd_used"], 2) if r["sd_used"] else 0,
    "Status": r["overall_status"].upper(),
    "Rule(s)": ", ".join(r.get("violated_rules", [])) or "-",
    "Before this run": restart_text(r) or "-",
    "Operator": r["operator"],
    "CAPA": _capa_status(r),
} for r in records])


def highlight(row):
    color = {"REJECT": "#fdecea", "WARNING": "#fff8e1"}.get(row["Status"], "")
    return [f"background-color: {color}"] * len(row)


st.dataframe(df.style.apply(highlight, axis=1), width="stretch", hide_index=True, height=420)
st.download_button("⬇️ Export as CSV", df.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"orange_lab_qc_history_{date_from}_{date_to}.csv")

st.divider()
st.subheader("📝 Investigation / CAPA for a rejected run")

rejected = [r for r in records if r["overall_status"] == "reject"]
if not rejected:
    st.caption("No rejected runs in this filtered range.")
else:
    def _label(r):
        capa_flag = "🟢" if (r.get("capa") or {}).get("status") == "closed" else "🔴"
        return (f"{capa_flag} {r['date']} · run {r['run_number']} · {r['branch']} · "
                f"{r['test_name']} / {r['control_name']} · {', '.join(r.get('violated_rules', []))}")

    options = {_label(r): r for r in rejected}
    choice = st.selectbox("Select rejected run", list(options.keys()))
    rec = options[choice]
    existing_capa = rec.get("capa") or {}
    # Its own boxes for every record: what was typed for one run must not show up under the next one.
    k = f"{rec['id']}_{len(rec.get('audit_events') or [])}"

    with st.form("capa_form"):
        st.caption("To close it: " + ", ".join(label for _, label in REQUIRED_TO_CLOSE) + ".")
        cc1, cc2 = st.columns(2)
        status = cc1.selectbox("Status", ["open", "investigating", "closed"],
                                index=["open", "investigating", "closed"].index(existing_capa.get("status", "open")), key=f"capa_status_{k}")
        responsible = cc2.text_input("Responsible person", value=existing_capa.get("responsible_person", ""), key=f"capa_responsible_person_{k}")
        immediate_action = st.text_area("Immediate action taken", value=existing_capa.get("immediate_action", ""), key=f"capa_immediate_action_{k}")
        root_cause = st.text_area("Root cause", value=existing_capa.get("root_cause", ""), key=f"capa_root_cause_{k}")
        corrective_action = st.text_area("Corrective action", value=existing_capa.get("corrective_action", ""), key=f"capa_corrective_action_{k}")
        preventive_action = st.text_area("Preventive action", value=existing_capa.get("preventive_action", ""), key=f"capa_preventive_action_{k}")
        recheck_qc = st.text_input("Recheck QC result (e.g. \"Repeated 2026-08-20 run 1 — IN CONTROL\")",
                                    value=existing_capa.get("recheck_qc", ""), key=f"capa_recheck_qc_{k}")
        save_capa = st.form_submit_button("💾 Save investigation")

    if save_capa:
        now = lab_now().isoformat()
        capa = {
            "incident_id": existing_capa.get("incident_id", f"CAPA-{rec['id']}"),
            "status": status,
            "responsible_person": responsible,
            "immediate_action": immediate_action,
            "root_cause": root_cause,
            "corrective_action": corrective_action,
            "preventive_action": preventive_action,
            "recheck_qc": recheck_qc,
            "opened_by": existing_capa.get("opened_by", auth.current_operator()),
            "opened_at": existing_capa.get("opened_at", now),
            "closed_by": auth.current_operator() if status == "closed" else existing_capa.get("closed_by", ""),
            "closed_at": now if status == "closed" else existing_capa.get("closed_at", ""),
        }
        if status == "closed" and (missing := missing_to_close(capa, existing_capa)):
            st.error(f"⛔ Not closed, and nothing was saved. Still empty: **{', '.join(missing)}**. "
                     "Fill it in, or save it as open / investigating.")
            st.stop()
        yyyymm = rec["date"][:7]
        try:
            data_manager.update_qc_record(
                yyyymm, rec["id"], {"capa": capa},
                commit_message=f"CAPA update: {rec['test_name']} {rec['date']} run {rec['run_number']} -> {status}",
                actor=auth.current_operator(),
            )
        except Exception as exc:
            st.error(f"⛔ The investigation was NOT saved: {exc}")
            st.stop()
        st.success("Investigation saved.")
        st.rerun()

    audit_events = rec.get("audit_events", [])
    if audit_events:
        with st.expander(f"🕓 Change history ({len(audit_events)})"):
            for ev in sorted(audit_events, key=lambda e: e["timestamp"], reverse=True):
                st.markdown(
                    f"**{ev['timestamp'][:19].replace('T', ' ')}** · {ev['actor']} changed **{ev['field']}**"
                )
                st.caption(f"Before: {ev['old_value']}")
                st.caption(f"After: {ev['new_value']}")
                st.markdown("---")

# ---------------------------------------------------------------------------
# Admin: correct or delete ONE wrongly entered result (QC Entry blocks
# re-entering the same run, and points here). A correction re-computes the
# verdict of that run with the same engine, using only results strictly
# before it; every change goes into the record's audit trail, and a deleted
# record is kept in the month file under `deleted_records`.
# ---------------------------------------------------------------------------
st.divider()
st.subheader("✏️ Correct / delete a result (admin)")

with st.expander("Open (admin password required)"):
    if auth.require_admin():
        from core.westgard_engine import ENGINE_VERSION

        def _rlabel(r):
            return (f"{r['date']} · run {r['run_number']} · {r['branch']} · {r['test_name']} / "
                    f"{r['control_name']} · result {r['result']:g} · {r['overall_status'].upper()}")

        for _line in st.session_state.pop("fix_notice", []):
            st.warning(_line)

        def _tell_later_runs(rec):
            """After a correction: which LATER runs were judged with the old value?"""
            hit = data_manager.later_runs_to_review(rec["test_id"], rec["branch"], rec["date"], rec["run_number"])
            if hit:
                st.session_state["fix_notice"] = [
                    "These later runs were judged with the old value; their saved verdict was NOT changed. "
                    "Look at them again: " + "; ".join(
                        f"{h['date']} run {h['run_number']} ({'/'.join(h['was'])} → {'/'.join(h['now'])})"
                        for h in hit[:10])]

        opts = {_rlabel(r): r for r in records}
        pick = st.selectbox("Result", list(opts.keys()), key="fix_pick")
        target = opts[pick]
        action = st.radio("Action", ["Correct the value", "Delete this result"], horizontal=True,
                          key="fix_action")
        # Keyed per record: with one shared key, a reason typed for record A
        # stayed in the box when record B was selected, and the confirmation
        # checkbox stayed ticked — so B could be changed (or deleted) with A's
        # reason and without anyone confirming B.
        reason = st.text_input("Reason (required)", key=f"fix_reason_{target['id']}")

        if action == "Correct the value":
            new_val = st.number_input("Correct result", value=float(target["result"]), step=0.01,
                                      format="%.3f", key=f"fix_val_{target['id']}")
            confirm = st.checkbox(f"I confirm changing {target['result']:g} → {new_val:g}",
                                   key=f"fix_ok_{target['id']}")
            if st.button("💾 Save correction", disabled=not (confirm and reason.strip()),
                         key=f"fix_save_{target['id']}"):
                month = target["date"][:7]
                same_run = [r for r in data_manager.load_qc_records(month)
                            if r["test_id"] == target["test_id"] and r["branch"] == target["branch"]
                            and r["date"] == target["date"] and r["run_number"] == target["run_number"]]
                # every level of the test, not only those of this run: 4-1s, 10x and 2-2s read across
                # levels, and a correction judged on one level's history could clear a reject
                past = [h for recs in data_manager.load_qc_history_for_levels(
                    test_id=target["test_id"],
                    level_ids=sorted(set(defs.get(target["test_id"], {}).get("levels", {}))
                                     | {r["level_id"] for r in same_run}),
                    branch=target["branch"], before_date=target["date"],
                    before_run=int(target["run_number"])).values() for h in recs]
                fresh = verdicts_of_run(
                    [{**r, "result": new_val} if r["id"] == target["id"] else r for r in same_run],
                    past, bool(target.get("extended_rules_enabled")))
                verdicts = {r["level_id"]: fresh[r["id"]] for r in same_run}
                patches = {}
                for r in same_run:
                    patch = {**verdicts[r["level_id"]], "engine_version": ENGINE_VERSION}
                    if r["id"] == target["id"]:
                        patch["result"] = new_val
                        patch["correction_reason"] = reason.strip()
                    patches[r["id"]] = patch
                try:
                    data_manager.update_qc_records(
                        month, patches,
                        commit_message=(f"QC correction: {target['test_name']} {target['date']} run "
                                        f"{target['run_number']} {target['control_name']} "
                                        f"{target['result']:g} -> {new_val:g}"),
                        actor=auth.current_operator())
                except Exception as exc:
                    st.error(f"⛔ The correction was NOT saved: {exc}")
                    st.stop()
                _tell_later_runs(target)
                st.toast(f"Corrected. New verdict for this level: "
                         f"{verdicts[target['level_id']]['overall_status'].upper()}.", icon="✅")
                st.rerun()
        else:
            confirm = st.checkbox("I confirm deleting this result (it is kept in the deleted-records log)",
                                  key=f"del_ok_{target['id']}")
            if st.button("🗑️ Delete result", type="primary", disabled=not (confirm and reason.strip()),
                         key=f"del_go_{target['id']}"):
                try:
                    data_manager.delete_qc_record(
                        target["date"][:7], target["id"], reason.strip(),
                        commit_message=(f"QC delete: {target['test_name']} {target['date']} run "
                                        f"{target['run_number']} {target['control_name']}"),
                        actor=auth.current_operator())
                except Exception as exc:
                    st.error(f"⛔ The delete was NOT saved: {exc}")
                    st.stop()
                # the other level(s) of this run keep a verdict that included the deleted
                # result (an R-4s or a within-run 2-2s): judge what is left again
                month = target["date"][:7]
                rest = [r for r in data_manager.load_qc_records(month)
                        if r["test_id"] == target["test_id"] and r["branch"] == target["branch"]
                        and r["date"] == target["date"] and r["run_number"] == target["run_number"]]
                if rest:
                    past = [h for recs in data_manager.load_qc_history_for_levels(
                        test_id=target["test_id"],
                        level_ids=sorted(set(defs.get(target["test_id"], {}).get("levels", {}))
                                         | {r["level_id"] for r in rest} | {target["level_id"]}),
                        branch=target["branch"], before_date=target["date"],
                        before_run=int(target["run_number"])).values() for h in recs]
                    fresh = verdicts_of_run(rest, past, bool(target.get("extended_rules_enabled")))
                    patches = {r["id"]: {**fresh[r["id"]], "engine_version": ENGINE_VERSION} for r in rest
                               if (r["overall_status"], r.get("violated_rules")) !=
                               (fresh[r["id"]]["overall_status"], fresh[r["id"]]["violated_rules"])}
                    if patches:
                        try:
                            data_manager.update_qc_records(
                                month, patches, actor=auth.current_operator(),
                                commit_message=f"QC verdict refresh after a delete: {target['test_name']} "
                                               f"{target['date']} run {target['run_number']}")
                        except Exception as exc:
                            st.error(f"⛔ Deleted, but the verdict of the other level was not refreshed: {exc}")
                            st.stop()
                _tell_later_runs(target)
                st.toast("Deleted.", icon="🗑️")
                st.rerun()
