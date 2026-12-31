"""
31 Dec 2026: the home page read the current month only, so a run rejected on the 31st, with its
investigation still open, disappeared from it on the 1st.
"""
import base64
import json
import os
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.followup import missing_to_close, open_runs  # noqa: E402

pytest.importorskip("streamlit")
from core import data_manager as dm  # noqa: E402
from tests.test_pages_smoke import _page, _record, _seed, app_env  # noqa: E402,F401
from tests.test_review_2026_12_24 import _Resp, github  # noqa: E402,F401

TODAY = date.today()
LAST_MONTH = TODAY.replace(day=1) - timedelta(days=1)            # "31 December" seen from January
OLD = (LAST_MONTH.replace(day=1) - timedelta(days=40)).replace(day=5)


def bad(day, level="level_1", run=1, capa=None, **kw):
    r = _record(level, 112, 100.0, 3.0, day.isoformat(), run=run, status="reject", rules=["1_3s"])
    return {**r, "capa": {"status": capa} if capa else None, **kw}


def good(day, level="level_2", run=1):
    return _record(level, 200, 200.0, 6.0, day.isoformat(), run=run)


def text(at):
    return "\n".join(e.value for kind in (at.warning, at.caption, at.markdown) for e in kind)


DONE = {"Responsible person": "Tester", "Root cause": "Old calibrator", "Corrective action": "New calibration",
        "Recheck QC result": "Run 2 in control"}


def fill(at, **values):
    for label, value in values.items():
        next(e for e in [*at.text_input, *at.text_area] if e.label.startswith(label)).set_value(value)


def history(app_env, *records):
    _seed(app_env, list(records))
    at = _page("pages/4_QC_History.py")
    at.session_state["history_from"] = OLD.isoformat()
    return at.run()


def save(at, status):
    next(s for s in at.selectbox if s.label == "Status" and "closed" in s.options).set_value(status)
    next(b for b in at.button if "Save investigation" in b.label).click().run()
    assert not at.exception
    return [e.value for e in at.error]


def saved(day=TODAY):
    return [r.get("capa") for r in dm.load_qc_records(day.strftime("%Y-%m")) if r["overall_status"] == "reject"]


def metric(at):
    return next(m.value for m in at.metric if "CAPA open" in m.label)


def test_a_run_is_one_whatever_its_levels_and_the_oldest_is_first():
    got = open_runs([bad(LAST_MONTH), bad(LAST_MONTH, "level_2"), good(TODAY), bad(OLD), bad(TODAY, capa="closed"),
                     bad(TODAY, run=2, capa="investigating")])
    assert [k for k, _ in got] == [("glucose", OLD.isoformat(), 1), ("glucose", LAST_MONTH.isoformat(), 1),
                                   ("glucose", TODAY.isoformat(), 2)]


def test_the_home_page_keeps_an_open_investigation_after_the_month_ends(app_env):  # noqa: F811
    _seed(app_env, [bad(LAST_MONTH), good(LAST_MONTH), bad(OLD), bad(OLD, run=2, capa="closed"), good(TODAY, "level_1"), good(TODAY)])
    at = _page("app.py").run()
    assert not at.exception
    seen = text(at)
    assert metric(at) == "2" and "2** of them from before this month" in seen
    assert f"{LAST_MONTH.isoformat()} · run 1" in seen and f"{OLD.isoformat()} · run 1" in seen
    assert f"{OLD.isoformat()} · run 2" not in seen                       # closed: it is finished
    # the counts of the month stay the month's
    assert [m.value for m in at.metric][:3] == ["1", "0", "0"]


def test_another_branch_is_not_shown(app_env):  # noqa: F811
    _seed(app_env, [bad(LAST_MONTH, branch="Elsewhere"), good(TODAY)])
    at = _page("app.py").run()
    assert metric(at) == "0" and not at.warning


def test_before_the_first_run_of_the_month_the_last_one_is_said(app_env):  # noqa: F811
    _seed(app_env, [bad(LAST_MONTH), good(LAST_MONTH)])
    seen = text(_page("app.py").run())
    assert "no QC entered yet this month" in seen and f"last run {LAST_MONTH.isoformat()} (run 1): 🔴 REJECT" in seen


def test_the_button_opens_history_from_the_oldest_and_closing_it_clears_the_home_page(app_env):  # noqa: F811
    _seed(app_env, [bad(OLD), bad(LAST_MONTH, capa="closed"), good(TODAY)])
    at = _page("app.py").run()
    next(b for b in at.button if "QC History" in b.label).click().run()
    assert not at.exception
    hist = _page("pages/4_QC_History.py")
    hist.session_state["history_from"] = OLD.isoformat()
    hist.run()
    assert not hist.exception and hist.date_input[0].value == OLD
    pick = next(s for s in hist.selectbox if s.label == "Select rejected run")
    pick.set_value(next(o for o in pick.options if OLD.isoformat() in o)).run()
    fill(hist, **DONE)
    next(s for s in hist.selectbox if s.label == "Status" and "closed" in s.options).set_value("closed")
    next(b for b in hist.button if "Save investigation" in b.label).click().run()
    assert not hist.exception
    assert metric(_page("app.py").run()) == "0"


def test_history_opens_on_thirty_days_when_nobody_sent_a_date(app_env):  # noqa: F811
    _seed(app_env, [good(TODAY)])
    at = _page("pages/4_QC_History.py").run()
    assert at.date_input[0].value == TODAY - timedelta(days=30)


def test_on_github_a_past_month_is_downloaded_once_until_it_changes(github, monkeypatch):  # noqa: F811
    files = {"qc_records_2026-12.json": {"records": [{"id": "a"}]}, "qc_records_2026-10.json": {"records": [{"id": "b"}]},
             "qc_records_2025-11.json": {"records": [{"id": "too old"}]}, "test_definitions.json": {}}
    calls = []

    def get(url, headers=None, params=None, timeout=None):
        name = url.rsplit("/", 1)[1]
        calls.append(name)
        if name == "data":
            return _Resp(200, [{"name": n, "type": "file", "sha": f"{n}-{json.dumps(c)}"} for n, c in files.items()])
        return _Resp(200, {"content": base64.b64encode(json.dumps(files[name]).encode()).decode(), "sha": "s"})

    monkeypatch.setattr(dm.requests, "get", get)
    dm._gh_get_version.clear()
    assert [r["id"] for r in dm.load_past_records("2027-01")] == ["a", "b"]
    assert calls == ["data", "qc_records_2026-12.json", "qc_records_2026-10.json"]      # no call for a month without a file
    dm.refresh_reads()
    calls.clear()
    files["qc_records_2026-12.json"] = {"records": [{"id": "a", "capa": {"status": "closed"}}]}
    assert dm.load_past_records("2027-01")[0]["capa"]["status"] == "closed"
    assert calls == ["data", "qc_records_2026-12.json"]


def test_a_data_repo_with_no_folder_yet(github, monkeypatch):  # noqa: F811
    monkeypatch.setattr(dm.requests, "get", lambda *a, **k: _Resp(404))
    assert dm.load_past_records("2027-01") == []


def test_an_investigation_is_not_closed_with_empty_fields(app_env):  # noqa: F811
    at = history(app_env, bad(TODAY))
    errors = save(at, "closed")
    assert len(errors) == 1 and all(x in errors[0] for x in DONE) and saved() == [None]
    fill(at, **{**DONE, "Root cause": "  ", "Recheck QC result": "-"})
    errors = save(at, "closed")
    assert "Root cause, Recheck QC result**" in errors[0] and "Responsible" not in errors[0] and saved() == [None]
    fill(at, **DONE)                                                       # what was typed is still there
    assert save(at, "closed") == [] and saved()[0]["status"] == "closed" and saved()[0]["root_cause"] == "Old calibrator"
    assert metric(_page("app.py").run()) == "0"


@pytest.mark.parametrize("status", ["open", "investigating"])
def test_an_investigation_that_stays_open_can_be_saved_empty(app_env, status):  # noqa: F811
    at = history(app_env, bad(TODAY))
    assert save(at, status) == [] and saved()[0]["status"] == status


def test_what_was_closed_empty_before_stays_as_it_is(app_env):  # noqa: F811
    at = history(app_env, bad(TODAY, capa="closed"))
    assert saved() == [{"status": "closed"}] and metric(_page("app.py").run()) == "0"
    fill(at, **{"Preventive action": "Added later"})
    assert save(at, "closed") == [] and saved()[0]["preventive_action"] == "Added later"
    old = {"status": "closed", "root_cause": "Old calibrator"}
    assert missing_to_close({**old, "root_cause": ""}, old) == ["Root cause"]                      # but nothing is emptied
    assert len(missing_to_close({"status": "closed"}, {"status": "investigating"})) == 4           # reopened: the rule holds


def test_text_typed_for_one_run_does_not_move_to_the_next(app_env):  # noqa: F811
    at = history(app_env, bad(TODAY), bad(LAST_MONTH))
    fill(at, **{**DONE, "Recheck QC result": ""})
    assert save(at, "closed")                                              # refused, and the text is kept for this run only
    pick = next(s for s in at.selectbox if s.label == "Select rejected run")
    pick.set_value(next(o for o in pick.options if o != pick.value)).run()
    assert not at.exception and next(e for e in at.text_area if e.label == "Root cause").value == ""
