"""
A lot change and a corrective action: what the signed report prints, what the counting rules
may count, and how a lot that was saved wrong is corrected.
"""
import io
import json
import os
import random
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import QCPoint  # noqa: E402
from core.run_assembly import chart_points, lots_used, runs_changed_by_new_limits  # noqa: E402
from core.westgard_engine import evaluate_run  # noqa: E402

pytest.importorskip("streamlit")
from core import charts  # noqa: E402
from tests.test_pages_smoke import BRANCH, _defs, _page, _record, _seed, app_env  # noqa: E402,F401
from tests.test_limits_check import CONFIRM, _field, _press, _stored  # noqa: E402

TODAY = date.today()


def day(n):
    return (TODAY - timedelta(days=n)).isoformat()


def rules(new, history, **kw):
    return {v.rule_id for v in evaluate_run(new, history, **kw).violations}


def pts(zs, level="level_1", lot="A", mean=100.0, sd=3.0, start=1, restart_at=()):
    return [QCPoint(level, f"2026-11-{start + i:02d}", 1, mean + z * sd, mean, sd, lot=lot, restart=i in restart_at)
            for i, z in enumerate(zs)]


# ---- the counting rules ---------------------------------------------------

def test_the_first_result_of_a_new_lot_is_not_rejected_for_the_old_lots_results():
    old = pts([0.6] * 9)
    first = pts([0.1], lot="B", mean=130.0, sd=4.0, start=10)
    assert rules(first, old) == set()
    # and the new lot is counted from there: its own tenth on one side is a 10x
    assert rules(pts([0.3], lot="B", mean=130.0, sd=4.0, start=19),
                 old[:4] + pts([0.3] * 9, lot="B", mean=130.0, sd=4.0, start=10)) == {"10x"}


def test_the_same_lot_number_with_corrected_limits_is_a_new_series():
    assert rules(pts([0.1], mean=101.0, start=10), pts([0.6] * 9)) == set()


@pytest.mark.parametrize("zs,new,rule", [([0.5] * 9, 0.1, "10x"), ([1.3] * 3, 1.2, "4_1s"), ([2.4], 2.3, "2_2s_across_run")])
def test_a_corrective_action_starts_the_count_again(zs, new, rule):
    n = len(zs) + 1
    assert rule in rules(pts([new], start=n), pts(zs))
    after = pts([new], start=n, restart_at=(0,))
    assert rule not in rules(after, pts(zs))
    # the run after it counts from the corrected run on, not from before it
    assert rule not in rules(pts([new], start=n + 1), pts(zs) + after) or len(zs) == 1


def test_a_big_error_is_rejected_even_on_a_new_lot_or_after_calibration():
    assert rules(pts([3.4], lot="B", mean=130.0, sd=4.0, start=10), pts([0.1] * 9)) == {"1_3s"}
    assert rules(pts([-3.4], start=10, restart_at=(0,)), pts([0.1] * 9)) == {"1_3s"}
    again = pts([2.3], start=10, restart_at=(0,))
    assert rules(again, pts([0.1] * 9)) == {"1_2s"}
    assert rules(pts([2.4], start=11), pts([0.1] * 9) + again) == {"2_2s_across_run"}


def test_one_levels_new_lot_leaves_the_other_levels_count_alone():
    l2 = pts([0.5] * 9, "level_2", mean=200.0, sd=6.0)
    run = pts([0.1], lot="B", mean=130.0, sd=4.0, start=10) + pts([0.4], "level_2", mean=200.0, sd=6.0, start=10)
    assert rules(run, pts([0.6] * 9) + l2) == {"10x"}       # level 2 is still on its lot
    run[1] = pts([-0.4], "level_2", mean=200.0, sd=6.0, start=10)[0]
    assert rules(run, pts([0.6] * 9) + l2) == set()


def test_without_a_change_the_verdicts_are_those_of_before():
    """Same lot, nothing written down: the rules see every result, in any order."""
    rng = random.Random(5)
    for _ in range(300):
        zs = [rng.gauss(0.4, 1.1) for _ in range(12)]
        hist, new = pts(zs[:11]), pts(zs[11:], start=12)
        plain = [QCPoint(p.level_id, p.date, p.run_number, p.result, p.mean, p.sd) for p in hist + new]
        shuffled = plain[:11]
        rng.shuffle(shuffled)
        assert rules(new, hist, extended_rules=True) == rules(plain[11:], shuffled, extended_rules=True)
        last10 = zs[2:]
        assert ("10x" in rules(new, hist)) == (all(z > 0 for z in last10) or all(z < 0 for z in last10))


# ---- the pages ------------------------------------------------------------

def _two_lots(last_new=0):
    """Nine results on 100 ± 3, then the lot is changed to 130 ± 4."""
    defs = _defs()
    versions = defs["tests"]["glucose"]["levels"]["level_1"]["versions"]
    del defs["tests"]["glucose"]["levels"]["level_2"]
    versions[0]["effective_from"] = day(60)
    versions.append({"effective_from": day(last_new), "lot_number": "LOT-B", "expiry_date": None, "mean": 130.0, "sd": 4.0})
    recs = [_record("level_1", 101.5 + i * 0.1, 100.0, 3.0, day(12 - i)) for i in range(9)]
    return defs, recs


def _saved(folder):
    return [r for f in sorted(folder.glob("qc_records_*.json")) for r in json.loads(f.read_text())["records"]]


def _enter(at, value):
    at.checkbox(key="inc_glucose_level_1").check().run()
    at.number_input(key="val_glucose_level_1").set_value(value).run()
    return _press(at, "🔎 Evaluate & Save")


def test_entry_accepts_a_good_first_result_on_a_new_lot(app_env):
    defs, recs = _two_lots()
    _seed(app_env, recs, defs)
    at = _enter(_page("pages/2_QC_Entry.py").run(), 130.4)
    new = _saved(app_env)[-1]
    assert (new["overall_status"], new["violated_rules"], new["lot_number"]) == ("in_control", [], "LOT-B")
    assert any("First result of a new series" in c.value for c in at.caption)


def test_entry_after_a_calibration(app_env):
    defs, recs = _two_lots(last_new=-30)                     # the lot does not change here
    recs.append(_record("level_1", 101.5, 100.0, 3.0, day(1), status="reject", rules=["10x"]))
    _seed(app_env, recs, defs)
    at = _page("pages/2_QC_Entry.py").run()
    assert any("was a **REJECT**" in i.value for i in at.info)
    box = next(c for c in at.checkbox if "corrective action" in c.label)
    box.check().run()
    _enter(at, 100.3)
    assert len(_saved(app_env)) == 10 and any("Write what was done" in e.value for e in at.error)
    next(s for s in at.selectbox if s.label == "What was done").set_value("Calibration").run()
    _press(at, "🔎 Evaluate & Save")
    new = _saved(app_env)[-1]
    assert new["overall_status"] == "in_control" and new["series_restart"]["what"] == "Calibration"
    assert new["series_restart"]["by"] == "Tech A" and _saved(app_env)[-2]["overall_status"] == "reject"
    # the box is empty again for the next run, and the count goes on from the calibrated one
    at.run()
    assert not next(c for c in at.checkbox if "corrective action" in c.label).value


def test_entry_without_the_box_still_rejects(app_env):
    defs, recs = _two_lots(last_new=-30)
    _seed(app_env, recs, defs)
    _enter(_page("pages/2_QC_Entry.py").run(), 100.3)
    assert _saved(app_env)[-1]["violated_rules"] == ["10x"]


def test_a_calibration_covers_the_level_that_is_entered_later(app_env):
    recs = [_record(lv, m + s * 0.5, m, s, day(d)) for d in range(1, 11)
            for lv, m, s in (("level_1", 100.0, 3.0), ("level_2", 200.0, 6.0))]
    _seed(app_env, recs)
    at = _page("pages/2_QC_Entry.py").run()
    next(c for c in at.checkbox if "corrective action" in c.label).check().run()
    next(s for s in at.selectbox if s.label == "What was done").set_value("Calibration").run()
    _enter(at, 100.3)
    at = _page("pages/2_QC_Entry.py").run()
    at.checkbox(key="inc_glucose_level_2").check().run()
    at.number_input(key="val_glucose_level_2").set_value(200.6).run()
    _press(at, "🔎 Evaluate & Save")
    run = [r for r in _saved(app_env) if r["date"] == TODAY.isoformat()]
    assert [r["overall_status"] for r in run] == ["in_control"] * 2 and all(r["series_restart"] for r in run)


# ---- the signed report ----------------------------------------------------

def _pdf_text(data):
    pypdf = pytest.importorskip("pypdf")
    return "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(data)).pages)


def _single_report(monkeypatch, date_from):
    import streamlit as st
    got = {}
    monkeypatch.setattr(st, "download_button", lambda label, data=None, **kw: got.update(data=data))
    at = _page("pages/5_Reports.py").run()
    at.radio[0].set_value("Single test / level").run()
    at.date_input[0].set_value(date_from).run()
    _press(at, "📄 Generate PDF")
    return _pdf_text(got["data"]), at


def test_the_report_prints_the_lot_that_was_judged_not_todays(app_env, monkeypatch):
    defs, recs = _two_lots()
    _seed(app_env, recs, defs)
    text, _ = _single_report(monkeypatch, TODAY - timedelta(days=20))
    head = text[:text.index("Results log")]
    assert "LOT-A" in head and "LOT-B" not in text and "130" not in head and "3%" in head


def test_the_report_of_two_lots_names_both_with_their_limits(app_env, monkeypatch):
    defs, recs = _two_lots(last_new=2)
    recs += [dict(_record("level_1", 131.0, 130.0, 4.0, day(d)), lot_number="LOT-B") for d in (2, 1)]
    recs[-1]["series_restart"] = {"what": "Calibration", "note": "", "by": "Tech A", "at": day(1)}
    _seed(app_env, recs, defs)
    text, at = _single_report(monkeypatch, TODAY - timedelta(days=20))
    log = text[text.index("Results log"):]
    assert "Control lots in this period" in text
    assert log.index("Lot LOT-A: mean 100, SD 3") < log.index("Lot LOT-B: mean 130, SD 4") < log.index("Before this run: Calibration")


def test_the_lots_of_a_period_come_from_the_records():
    a = _record("level_1", 101, 100.0, 3.0, "2026-12-01")
    b = dict(_record("level_1", 131, 130.0, 4.0, "2026-12-05"), lot_number="LOT-B")
    c = dict(a, date="2026-12-03", mean_used=101.0)
    assert [(l["lot_number"], l["mean"], l["n"]) for l in lots_used([b, c, a])] == [
        ("LOT-A", 100.0, 1), ("LOT-A", 101.0, 1), ("LOT-B", 130.0, 1)]


# ---- charts ---------------------------------------------------------------

def _points(zs):
    return chart_points([_record("level_1", 100 + 3 * z, 100.0, 3.0, f"2026-12-{i + 1:02d}",
                                 status="reject" if abs(z) > 3 else "in_control", rules=["1_3s"] if abs(z) > 3 else [])
                         for i, z in enumerate(zs)])


@pytest.mark.parametrize("zs", [[0.1, 4.6], [0.1, -5.2], [0.1, 40.0, -9.0], [3.9]])
def test_a_result_beyond_4sd_is_on_the_chart_with_its_value(zs):
    fig = charts.build_lj_plotly_zscore(_points(zs), "t")
    low, high = fig.layout.yaxis.range
    assert all(low < y < high for y in fig.data[0].y)
    texts = " ".join(a.text for a in fig.layout.annotations)
    for z, y in zip(zs, fig.data[0].y):
        assert y == pytest.approx(z) or f"{z:+.1f}SD" in texts
    assert charts.build_lj_matplotlib_zscore(_points(zs), "t")[:4] == b"\x89PNG"


def test_an_ordinary_chart_keeps_its_scale():
    assert tuple(charts.build_lj_plotly_zscore(_points([0.1, -2.5, 3.2]), "t").layout.yaxis.range) == (-4, 4)


def test_raw_chart_draws_each_lot_on_its_own_mean():
    p = _points([0.1, 0.2]) + chart_points([dict(_record("level_1", 131, 130.0, 4.0, "2026-12-09"), lot_number="LOT-B")])
    fig = charts.build_lj_plotly(p, 130.0, 4.0, "t")
    means = [(s.x0, s.y0) for s in fig.layout.shapes if s.line.color == "black"]
    assert means == [(-0.5, 100.0), (1.5, 130.0)]
    assert any("LOT-B" in (a.text or "") for a in fig.layout.annotations)
    assert charts.build_lj_matplotlib(p, 130.0, 4.0, "t")[:4] == b"\x89PNG"


@pytest.mark.parametrize("mode", ["Standardized Z-score (recommended)", "Raw result units"])
def test_levey_jennings_page_over_two_lots(app_env, mode):
    defs, recs = _two_lots(last_new=1)
    recs.append(dict(_record("level_1", 160.0, 130.0, 4.0, day(1), status="reject", rules=["1_3s"]), lot_number="LOT-B"))
    _seed(app_env, recs, defs)
    at = _page("pages/3_Levey_Jennings.py").run()
    at.radio[0].set_value(mode).run()
    assert not at.exception and any("LOT-A" in i.value and "LOT-B" in i.value for i in at.info)


# ---- correcting a saved lot -----------------------------------------------

def _correct(at, reason="typed 30 for 3", **values):
    kinds = {"mean": ("number_input", "Correct mean"), "sd": ("number_input", "Correct SD"),
             "lot": ("text_input", "Correct lot number"), "eff": ("date_input", "Correct effective date")}
    for k, v in values.items():
        _field(at, *kinds[k]).set_value(v)
    _field(at, "text_input", "Reason (required)").set_value(reason)
    return _press(at, "Save the correction")


def test_correcting_a_lot_keeps_the_saved_results_and_logs_the_change(app_env):
    defs = _defs()
    defs["tests"]["glucose"]["levels"]["level_1"]["versions"][0]["sd"] = 30.0
    recs = [_record("level_1", 100.6, 100.0, 30.0, day(2)), _record("level_1", 112.0, 100.0, 30.0, day(1))]
    _seed(app_env, recs, defs)
    before = _saved(app_env)
    at = _correct(_page("pages/1_Test_Setup.py").run(), sd=3.0)
    level = _stored(app_env)["levels"]["level_1"]
    assert [v["sd"] for v in level["versions"]] == [3.0]
    change = _stored(app_env)["lot_changes"][0]
    assert (change["by"], change["reason"], change["old"]["sd"], change["new"]["sd"]) == ("Tech A", "typed 30 for 3", 30.0, 3.0)
    assert _saved(app_env) == before                                   # nothing judged again in silence
    said = " ".join(w.value for w in at.warning)
    assert "2 saved result(s)" in said and f"{day(1)} run 1 (in_control → reject)" in said and day(2) not in said
    assert any("corrected lot `LOT-A` 100 ± 30" in c.value for c in at.caption)


def test_a_correction_needs_a_reason_a_change_and_values_that_make_sense(app_env):
    _seed(app_env, [])
    at = _page("pages/1_Test_Setup.py").run()
    assert any("Nothing was changed" in e.value for e in _correct(at).error)
    assert any("Write the reason" in e.value for e in _correct(at, reason=" ", mean=101.0).error)
    at = _correct(at, mean=101.0, sd=30.0)
    assert any("Not saved yet" in w.value for w in at.warning) and _stored(app_env).get("lot_changes") is None
    at = _press(at, CONFIRM)
    saved = _stored(app_env)
    assert saved["levels"]["level_1"]["versions"][0]["sd"] == 30.0 and saved["limits_confirmed"][0]["by"] == "Tech A"
    assert len(saved["lot_changes"]) == 1


def test_a_second_lot_on_the_same_date_points_to_the_correction(app_env):
    defs = _defs()
    defs["tests"]["glucose"]["levels"]["level_1"]["versions"].append(
        {"effective_from": day(5), "lot_number": "LOT-B", "expiry_date": None, "mean": 104.0, "sd": 3.0})
    _seed(app_env, [], defs)
    at = _page("pages/1_Test_Setup.py").run()
    assert any("already starts on" in e.value for e in _correct(at, eff=date(2026, 1, 1)).error)
    _field(at, "number_input", "New mean").set_value(105.0)
    _field(at, "number_input", "New SD").set_value(3.0)
    _field(at, "date_input", "Effective from")
    [d for d in at.date_input if d.label == "Effective from"][-1].set_value(TODAY - timedelta(days=5))
    _press(at, "Add lot version")
    assert any("Correct a saved lot" in e.value for e in at.error)


def test_the_check_after_a_correction_stops_at_the_next_lot():
    old = {"lot_number": "LOT-A", "mean": 100.0, "sd": 3.0, "effective_from": "2026-12-01"}
    recs = [_record("level_1", 104.0, 100.0, 3.0, d) for d in ("2026-11-30", "2026-12-02", "2026-12-20")]
    found = runs_changed_by_new_limits(recs, "level_1", old, dict(old, sd=1.0), until="2026-12-10")
    assert found == {"judged": 1, "runs": [{"date": "2026-12-02", "run_number": 1, "was": ["in_control"], "now": ["reject"]}]}


def test_a_report_says_when_its_limits_were_corrected_later(app_env, monkeypatch):
    _seed(app_env, [_record("level_1", 101.0, 100.0, 3.0, day(1))])
    _correct(_page("pages/1_Test_Setup.py").run(), mean=101.0, reason="wrong line of the insert")
    text, _ = _single_report(monkeypatch, TODAY - timedelta(days=5))
    assert "Corrected on" in text and "wrong line of the insert" in text.replace("\n", " ")
