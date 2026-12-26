"""Levels of one run entered together or one after the other must give the same verdict.

Drives the real pages. Until Dec 2026 a level entered on its own opened a new run, so an R-4s or
a within-run 2-2s came out as two yellow warnings.
"""
import copy
import json
import os
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import data_manager  # noqa: E402
from core.run_assembly import expected_levels, missing_levels, split_pairs  # noqa: E402
from test_pages_smoke import BRANCH, _defs, _page, _record, _seed, app_env  # noqa: E402,F401

TODAY = date.today().isoformat()
ENTRY = next(os.path.join("pages", f) for f in os.listdir(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pages")) if f.startswith("2_"))
HISTORY = ENTRY.replace("2_QC_Entry", "4_QC_History").replace("2_📝", "4_📋").replace("QC_Entry", "QC_History")
L1, L2 = "level_1", "level_2"          # 100 ± 3 and 200 ± 6


def ok(at):
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]
    return at


def widget(seq, prefix, level):
    return next(w for w in seq if str(w.key).startswith(prefix) and str(w.key).endswith(level))


def fill(at, **values):
    for level, v in values.items():
        widget(at.checkbox, "inc_", level).check()
        ok(at.run())
        widget(at.number_input, "val_", level).set_value(v)
        ok(at.run())
    return at


def save(at, **values):
    fill(at, **values)
    at.button[0].click()
    return ok(at.run())


def stored(app_env, day=TODAY):
    path = app_env / f"qc_records_{day[:7]}.json"
    return json.loads(path.read_text())["records"] if path.exists() else []


def verdicts(app_env):
    return {r["level_id"]: (r["run_number"], r["overall_status"], sorted(r["violated_rules"]))
            for r in stored(app_env) if r["date"] == TODAY}


def said(at):
    return " ".join(e.value for kind in (at.error, at.warning, at.success, at.info, at.caption) for e in kind)


def days_ago(n):
    return (date.today() - timedelta(days=n)).isoformat()


HIST = {
    "none": [],
    "41s across levels": [_record(L1, 100.6, 100, 3, days_ago(2)), _record(L2, 209, 200, 6, days_ago(2)),
                          _record(L1, 104.5, 100, 3, days_ago(1)), _record(L2, 209, 200, 6, days_ago(1))],
    "high for days": [_record(lv, m + s * 0.5, m, s, days_ago(d)) for d in range(1, 6)
                      for lv, m, s in ((L1, 100, 3), (L2, 200, 6))],
}


@pytest.mark.parametrize("history", HIST)
@pytest.mark.parametrize("v1,v2,expected", [
    (107.0, 214.0, "reject"),       # both +2.33 SD: 2-2s within the run
    (107.0, 186.0, "reject"),       # +2.33 and -2.33 SD: R-4s
    (110.0, 200.0, "reject"),       # 1-3s on one level
    (107.0, 200.0, None),           # 1-2s warning on one level
    (100.5, 201.0, None),
])
def test_together_or_apart_same_verdict(app_env, history, v1, v2, expected):
    results = []
    for order in ("together", "low first", "high first"):
        for f in app_env.glob("*.json"):
            f.unlink()
        _seed(app_env, copy.deepcopy(HIST[history]))
        at = ok(_page(ENTRY).run())
        if order == "together":
            save(at, level_1=v1, level_2=v2)
        else:
            steps = [{"level_1": v1}, {"level_2": v2}]
            for step in steps if order == "low first" else reversed(steps):
                save(at, **step)
        results.append(verdicts(app_env))
    assert results[0] == results[1] == results[2]
    assert set(results[0]) == {L1, L2}
    if expected:
        assert max(v[1] for v in results[0].values()) == expected


def test_one_level_alone_does_not_release_results(app_env):
    _seed(app_env, [])
    at = save(ok(_page(ENTRY).run()), level_1=100.5)
    assert "INCOMPLETE" in said(at) and "Level 2" in said(at)
    assert "may be released" not in said(at) and "IN CONTROL" not in said(at)
    home = ok(_page("app.py").run())
    line = next(m.value for m in home.markdown if "Glucose" in m.value)
    assert "INCOMPLETE" in line and "🟢" not in line
    save(at, level_2=201.0)
    assert "may be released" in said(at)
    home = ok(_page("app.py").run())
    assert "🟢" in next(m.value for m in home.markdown if "Glucose" in m.value)


def test_one_level_alone_that_fails_is_still_a_reject(app_env):
    _seed(app_env, [])
    at = save(ok(_page(ENTRY).run()), level_1=112.0)
    assert any("REJECT" in e.value for e in at.error)
    home = ok(_page("app.py").run())
    assert "🔴" in next(m.value for m in home.markdown if "Glucose" in m.value)


def test_a_test_with_one_level_is_complete_with_it(app_env):
    defs = _defs()
    del defs["tests"]["glucose"]["levels"][L2]
    _seed(app_env, [], defs)
    assert "may be released" in said(save(ok(_page(ENTRY).run()), level_1=100.5))


def test_a_level_whose_lot_starts_later_is_not_waited_for(app_env):
    defs = _defs()
    defs["tests"]["glucose"]["levels"][L2]["versions"][0]["effective_from"] = days_ago(-30)
    _seed(app_env, [], defs)
    assert "may be released" in said(save(ok(_page(ENTRY).run()), level_1=100.5))


def test_a_repeat_of_the_same_level_becomes_a_new_run_on_one_press(app_env):
    _seed(app_env, [])
    at = save(ok(_page(ENTRY).run()), level_1=107.0)
    at.run()
    save(at, level_1=101.0)
    assert "Nothing was saved" in said(at) and len(stored(app_env)) == 1
    at.button(key="qc_as_new_run").click()
    ok(at.run())
    at.button[0].click()
    ok(at.run())
    assert [(r["run_number"], r["result"]) for r in stored(app_env)] == [(1, 107.0), (2, 101.0)]


def test_two_people_saving_the_two_levels_at_the_same_moment(app_env, monkeypatch):
    _seed(app_env, [])
    real = data_manager.append_qc_records
    other = {**_record(L2, 214.0, 200, 6, TODAY), "overall_status": "warning", "violated_rules": ["1_2s"]}

    def append(month, records, commit_message):
        monkeypatch.setattr(data_manager, "append_qc_records", real)
        real(month, [other], "the other phone")          # lands between our check and our save
        real(month, records, commit_message)

    monkeypatch.setattr(data_manager, "append_qc_records", append)
    at = save(ok(_page(ENTRY).run()), level_1=107.0)
    assert any("REJECT" in e.value for e in at.error)
    assert {v[1] for v in verdicts(app_env).values()} == {"reject"}


def test_the_other_level_can_be_ticked_right_after_a_save(app_env):
    _seed(app_env, [])
    at = save(ok(_page(ENTRY).run()), level_1=107.0)
    widget(at.checkbox, "inc_", L2).check()              # the very next tap, no rerun in between
    ok(at.run())
    assert widget(at.checkbox, "inc_", L2).value is True
    assert widget(at.checkbox, "inc_", L1).value is False


def _two_tests():
    defs = _defs()
    urea = copy.deepcopy(defs["tests"]["glucose"])
    urea.update(test_id="urea", test_name="Urea")
    defs["tests"]["urea"] = urea
    return defs


def test_a_typed_value_and_run_number_stay_with_their_test(app_env):
    _seed(app_env, [_record(L1, 100, 100, 3, TODAY), _record(L2, 200, 200, 6, TODAY)], _two_tests())
    at = fill(ok(_page(ENTRY).run()), level_1=103.0)
    assert at.number_input[0].value == 2
    at.selectbox[0].select("urea")
    ok(at.run())
    assert at.number_input[0].value == 1
    assert widget(at.checkbox, "inc_", L1).value is False and widget(at.number_input, "val_", L1).value is None


def test_a_late_level_names_the_later_runs_it_changes(app_env):
    """Yesterday's Level 2 (+2.33 SD) entered today: today's +2.33 SD was only a warning without it."""
    y = days_ago(1)
    _seed(app_env, [_record(L1, 100, 100, 3, y), _record(L1, 100, 100, 3, TODAY),
                    _record(L2, 214, 200, 6, TODAY, status="warning", rules=["1_2s"])])
    at = ok(_page(ENTRY).run())
    at.date_input[0].set_value(date.today() - timedelta(days=1))
    ok(at.run())
    save(at, level_2=214.0)
    assert any("later runs" in w.value and TODAY in w.value for w in at.warning)


def test_a_correction_reads_the_history_of_every_level(app_env):
    """4-1s across levels. Correcting the last value further from the mean cannot clear it."""
    last = _record(L1, 104.5, 100, 3, TODAY, status="reject", rules=["4_1s"])
    _seed(app_env, copy.deepcopy(HIST["41s across levels"]) + [last])
    at = ok(_page(HISTORY).run())
    box = at.selectbox(key="fix_pick")
    box.select(next(o for o in box.options if o.startswith(f"{TODAY}") and "104.5" in o))
    ok(at.run())
    at.text_input(key=f"fix_reason_{last['id']}").set_value("typing error")
    at.number_input(key=f"fix_val_{last['id']}").set_value(104.8)
    ok(at.run())
    at.checkbox(key=f"fix_ok_{last['id']}").check()
    ok(at.run())
    at.button(key=f"fix_save_{last['id']}").click()
    ok(at.run())
    rec = next(r for r in stored(app_env) if r["id"] == last["id"])
    assert rec["result"] == 104.8 and rec["overall_status"] == "reject"


# ---------------------------------------------------------------- runs already saved in halves
NEED = {L1: "Level 1", L2: "Level 2"}


def test_halves_already_saved_are_found_and_judged_together():
    warn = dict(status="warning", rules=["1_2s"])
    r4s = [_record(L1, 107, 100, 3, TODAY, 1, **warn), _record(L2, 186, 200, 6, TODAY, 2, **warn)]
    got = split_pairs(r4s, NEED)
    assert [(p["runs"], p["was"], p["together"]) for p in got] == [((1, 2), "warning", "reject")]
    assert any(r.upper().startswith("R") for r in got[0]["rules"]), got
    whole = [_record(L1, 107, 100, 3, TODAY, 1), _record(L2, 200, 200, 6, TODAY, 1), _record(L1, 107, 100, 3, TODAY, 2)]
    assert split_pairs(whole, NEED) == []                               # a complete run, then a repeat
    assert split_pairs([r4s[0], {**r4s[1], "date": days_ago(-1)}], NEED) == []
    four = r4s + [_record(L1, 100, 100, 3, TODAY, 3), _record(L2, 200, 200, 6, TODAY, 4)]
    assert [p["runs"] for p in split_pairs(four, NEED)] == [(1, 2), (3, 4)]


def test_history_page_lists_them_and_changes_nothing(app_env):
    warn = dict(status="warning", rules=["1_2s"])
    _seed(app_env, [_record(L1, 107, 100, 3, TODAY, 1, **warn), _record(L2, 186, 200, 6, TODAY, 2, **warn)])
    before = stored(app_env)
    at = ok(_page(HISTORY).run())
    assert any("two halves" in w.value for w in at.warning)
    assert stored(app_env) == before


def test_expected_levels_follow_the_lot_dates():
    d = _defs()["tests"]["glucose"]
    assert set(expected_levels(d, TODAY)) == {L1, L2} and expected_levels(d, "2025-01-01") == {}
    assert missing_levels(NEED, [{"level_id": L1}]) == {L2: "Level 2"}
