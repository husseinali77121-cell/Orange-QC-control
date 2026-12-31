"""
A mistyped lot mean/SD is shown before it is saved, and what was typed for one level is not
saved on another. Every later verdict rests on these two numbers.
"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.limits_check import (is_confirmed, out_of_order, saved_lot_reasons,  # noqa: E402
                               suspicious_limits)
from core.models import TestDefinition  # noqa: E402

pytest.importorskip("streamlit")
from tests.test_pages_smoke import _defs, _page, _record, _seed, app_env  # noqa: E402,F401

LAST = {"lot_number": "A", "mean": 100.0, "sd": 3.0}


@pytest.mark.parametrize("mean,sd,word", [
    (100, 30, "too wide"), (100, 0.3, "too narrow"), (1000, 3, "too narrow"), (10, 3, "too wide"),
    (1000, 30, "+900%"), (10, 0.3, "-90%"), (150, 4.5, "+50%"), (100, 9, "3 times wider"),
    (100, 1.2, "2.5 times narrower"), (3, 100, "too wide")])
def test_a_slipped_digit_is_named(mean, sd, word):
    assert word in " ".join(suspicious_limits(mean, sd, LAST)), suspicious_limits(mean, sd, LAST)


@pytest.mark.parametrize("mean,sd", [(100, 3), (104, 3.5), (90, 2), (120, 3.6), (100, 1.6)])
def test_an_ordinary_new_lot_is_not_questioned(mean, sd):
    assert suspicious_limits(mean, sd, LAST, {"Level 2": {"mean": 200.0, "sd": 6.0}}) == []


def test_ten_times_wrong_is_always_named_and_ordinary_lots_are_not():
    rng = random.Random(31)
    for _ in range(5000):
        mean, cv = 10 ** rng.uniform(-0.5, 3), rng.uniform(1.6, 9.5)
        sd = mean * cv / 100
        assert suspicious_limits(mean, sd) == []
        assert suspicious_limits(mean, sd * 10) and suspicious_limits(mean, sd / 10)      # no lot before it
        last = {"lot_number": "A", "mean": mean * rng.uniform(.85, 1.15), "sd": sd}
        assert suspicious_limits(mean * 10, sd * 10, last) and suspicious_limits(mean / 10, sd / 10, last)


def test_another_levels_values_are_named():
    others = {"Level 2 (Normal)": {"mean": 200.0, "sd": 6.0}}
    assert "same as Level 2" in " ".join(suspicious_limits(200, 6, LAST, others))
    assert "closer to Level 2" in " ".join(suspicious_limits(195, 6, LAST, others))
    assert out_of_order([{"name": "L1", "mean": 200}, {"name": "L2", "mean": 100}])
    assert not out_of_order([{"name": "L1", "mean": 100}, {"name": "L2", "mean": 200}])


def test_old_files_load_and_a_confirmation_is_for_those_values_only():
    raw = _defs()["tests"]["glucose"]
    raw["levels"]["level_1"]["versions"][0]["sd"] = 30.0
    td = TestDefinition.from_dict(raw)
    v = td.levels["level_1"].versions[0]
    assert saved_lot_reasons(td, "level_1", v)
    td.limits_confirmed = [{"level_id": "level_1", "effective_from": v.effective_from, "mean": 100.0, "sd": 30.0}]
    td = TestDefinition.from_dict(json.loads(json.dumps(td.to_dict())))
    assert saved_lot_reasons(td, "level_1", td.levels["level_1"].versions[0]) == []
    td.levels["level_1"].versions[0].sd = 31.0
    assert not is_confirmed(td, "level_1", td.levels["level_1"].versions[0])


# ---- the real page -------------------------------------------------------

def _stored(folder, test="glucose"):
    return json.loads((folder / "test_definitions.json").read_text(encoding="utf-8"))["tests"].get(test)


def _field(at, kind, label):
    return next(w for w in getattr(at, kind) if w.label == label)


def _press(at, label):
    next(b for b in at.button if b.label == label).click().run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]
    return at


def _type_lot(at, mean, sd, lot="LOT-B"):
    _field(at, "text_input", "New lot number").set_value(lot)
    _field(at, "number_input", "New mean").set_value(mean)
    _field(at, "number_input", "New SD").set_value(sd)
    return _press(at, "Add lot version")


CONFIRM = "The values match the insert: save them"


def test_a_wrong_sd_waits_for_a_confirmation(app_env):
    _seed(app_env, [])
    at = _type_lot(_page("pages/1_Test_Setup.py").run(), 101.0, 30.0)
    assert any("Not saved yet" in w.value and "too wide" in w.value for w in at.warning)
    assert len(_stored(app_env)["levels"]["level_1"]["versions"]) == 1
    # corrected in the form: saved with no more questions, and the boxes are empty again
    at = _type_lot(at, 101.0, 3.0)
    versions = _stored(app_env)["levels"]["level_1"]["versions"]
    assert [v["sd"] for v in versions] == [3.0, 3.0] and not any("Not saved yet" in w.value for w in at.warning)
    assert any("LOT-B" in s.value for s in at.success)
    assert _field(at, "number_input", "New mean").value == 0


def test_an_unusual_but_right_value_can_be_saved_with_a_name(app_env):
    _seed(app_env, [])
    at = _press(_type_lot(_page("pages/1_Test_Setup.py").run(), 101.0, 30.0), CONFIRM)
    saved = _stored(app_env)
    assert saved["levels"]["level_1"]["versions"][-1]["sd"] == 30.0
    assert saved["limits_confirmed"][0]["by"] == "Tech A" and saved["limits_confirmed"][0]["sd"] == 30.0
    assert not any("mistyped" in w.value for w in at.warning)
    entry = _page("pages/2_QC_Entry.py").run()
    assert not any("mistyped" in w.value for w in entry.warning)


def test_values_typed_for_one_level_do_not_stay_for_the_next(app_env):
    _seed(app_env, [])
    at = _page("pages/1_Test_Setup.py").run()
    _field(at, "number_input", "New mean").set_value(101.0)
    _field(at, "number_input", "New SD").set_value(3.0)
    _field(at, "selectbox", "Control level").set_value("level_2").run()
    assert _field(at, "number_input", "New mean").value == 0 and _field(at, "number_input", "New SD").value == 0


def test_a_question_about_one_level_is_dropped_when_another_is_picked(app_env):
    _seed(app_env, [])
    at = _type_lot(_page("pages/1_Test_Setup.py").run(), 101.0, 30.0)
    _field(at, "selectbox", "Control level").set_value("level_2").run()
    assert not any(b.label == CONFIRM for b in at.button)
    _field(at, "selectbox", "Control level").set_value("level_1").run()
    assert not any(b.label == CONFIRM for b in at.button)


def _new_test(at, values):
    _field(at, "text_input", "Test name (e.g. Glucose)").set_value("Urea")
    for (mean, sd), m, s in zip(values, [w for w in at.number_input if w.label == "Mean"],
                                [w for w in at.number_input if w.label == "SD"]):
        m.set_value(mean)
        s.set_value(sd)
    return _press(at, "Save test")


@pytest.mark.parametrize("values,word", [
    ([(40.0, 1.5), (120.0, 45.0)], "too wide"), ([(40.0, 1.5), (40.0, 1.5)], "same as Level 1"),
    ([(120.0, 4.5), (40.0, 1.5)], "below Level 1")])
def test_a_new_test_is_checked_too(app_env, values, word):
    _seed(app_env, [])
    at = _new_test(_page("pages/1_Test_Setup.py").run(), values)
    assert any("Not saved yet" in w.value and word in w.value for w in at.warning) and _stored(app_env, "urea") is None
    at = _press(at, CONFIRM)
    assert _stored(app_env, "urea")["levels"]["level_2"]["versions"][0]["mean"] == values[1][0]


def test_a_right_new_test_saves_and_the_form_is_empty_for_the_next(app_env):
    _seed(app_env, [])
    at = _new_test(_page("pages/1_Test_Setup.py").run(), [(40.0, 1.5), (120.0, 4.5)])
    assert _stored(app_env, "urea") and any("Urea" in s.value for s in at.success)
    assert _field(at, "text_input", "Test name (e.g. Glucose)").value == ""
    assert all(w.value == 0 for w in at.number_input if w.label in ("Mean", "SD"))


def test_a_wrong_lot_that_is_already_saved_shows_in_entry_and_setup(app_env):
    defs = _defs()
    defs["tests"]["glucose"]["levels"]["level_1"]["versions"][0]["sd"] = 30.0
    _seed(app_env, [], defs=defs)
    entry = _page("pages/2_QC_Entry.py").run()
    assert sum("mistyped" in w.value for w in entry.warning) == 1
    at = _press(_page("pages/1_Test_Setup.py").run(), "The values match the insert")
    assert not any("mistyped" in w.value for w in at.warning)
    assert _stored(app_env)["levels"]["level_1"]["versions"][0]["sd"] == 30.0
    assert not any("mistyped" in w.value for w in _page("pages/2_QC_Entry.py").run().warning)


def test_goals_typed_for_one_test_do_not_stay_for_another(app_env):
    defs = _defs()
    other = json.loads(json.dumps(defs["tests"]["glucose"]))
    other.update(test_id="zz", test_name="ZZ marker", tea_percent=None, tea_abs=None, tea_source="")
    defs["tests"]["zz"] = other
    third = dict(other, test_id="yy", test_name="YY marker")
    defs["tests"]["yy"] = third
    _seed(app_env, [], defs=defs)
    at = _page("pages/1_Test_Setup.py").run()
    at.selectbox(key="goals_test").set_value("zz").run()
    _field(at, "number_input", "TEa (%)").set_value(12.0)
    at.selectbox(key="goals_test").set_value("yy").run()
    assert _field(at, "number_input", "TEa (%)").value == 0
