"""
tests/test_pages_smoke.py
-------------------------
Every Streamlit page is actually executed here (via streamlit.testing.AppTest)
against a throwaway local data directory.

Why: the previous review fixed real bugs but every page stayed
"compile-checked only", and two of them still crashed on data the app itself
allows — the Levey-Jennings chart and the PDF report both read `.mean` off a
lot version that is None when no lot is active on the chosen date. Running the
pages is the only way to catch that class of bug.

Also covered here:
  - re-using an existing test name no longer silently replaces the test
  - a future-dated QC entry is refused
  - submitting Level 2 of a run whose Level 1 was saved earlier re-evaluates
    the whole run and refreshes Level 1's stored verdict
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("streamlit")
pytest.importorskip("plotly")
pytest.importorskip("matplotlib")

from streamlit.testing.v1 import AppTest  # noqa: E402

from core import data_manager  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRANCH = "La Cité"


def _defs(future_lot=False):
    start = "2027-01-01" if future_lot else "2026-01-01"
    return {"tests": {
        "glucose": {
            "test_id": "glucose", "test_name": "Glucose", "unit": "mg/dL", "method": "Hexokinase",
            "analyzer": "BIOBASE BK-280", "active": True, "created_at": "", "updated_at": "",
            "tea_percent": 8.0, "tea_abs": 6.0, "tea_source": "CLIA 2024",
            "bias_percent": None, "bias_source": "",
            "levels": {
                "level_1": {"level_id": "level_1", "control_name": "Level 1 (Low)", "versions": [
                    {"effective_from": start, "lot_number": "LOT-A", "expiry_date": "2030-01-01",
                     "mean": 100.0, "sd": 3.0}]},
                "level_2": {"level_id": "level_2", "control_name": "Level 2 (Normal)", "versions": [
                    {"effective_from": start, "lot_number": "LOT-A", "expiry_date": "2030-01-01",
                     "mean": 200.0, "sd": 6.0}]},
            },
        },
    }}


def _record(level, result, mean, sd, date, run=1, status="in_control", rules=None):
    return {"id": f"{level}-{date}-{run}", "test_id": "glucose", "test_name": "Glucose",
            "level_id": level, "control_name": level, "branch": BRANCH, "date": date,
            "run_number": run, "result": result, "unit": "mg/dL", "mean_used": mean,
            "sd_used": sd, "lot_number": "LOT-A", "operator": "Tech A",
            "overall_status": status, "violated_rules": rules or [],
            "extended_rules_enabled": False, "engine_version": "1.2.0", "capa_note": "",
            "capa": None, "audit_events": [], "timestamp": date + "T08:00:00"}


def _seed(data_dir, records, defs=None):
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "test_definitions.json").write_text(json.dumps(defs or _defs()), encoding="utf-8")
    by_month = {}
    for r in records:
        by_month.setdefault(r["date"][:7], []).append(r)
    for month, recs in by_month.items():
        (data_dir / f"qc_records_{month}.json").write_text(json.dumps({"records": recs}), encoding="utf-8")


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(data_manager, "LOCAL_DATA_DIR", str(data_dir))
    monkeypatch.setattr(data_manager, "_github_configured", lambda: False)
    return data_dir


def _page(name):
    at = AppTest.from_file(os.path.join(REPO, name), default_timeout=120)
    at.session_state["qc_authed"] = True
    at.session_state["qc_operator"] = "Tech A"
    at.session_state["qc_branch"] = BRANCH
    at.session_state["qc_admin_authed"] = True
    return at


PAGES = ["app.py", "pages/1_Test_Setup.py", "pages/2_QC_Entry.py", "pages/3_Levey_Jennings.py",
         "pages/4_QC_History.py", "pages/5_Reports.py", "pages/6_Sigma_and_Trends.py"]


@pytest.mark.parametrize("page", PAGES)
def test_every_page_runs_with_real_data(app_env, page):
    from datetime import date, timedelta
    today = date.today()
    recs = []
    for i in range(10):
        d = (today - timedelta(days=10 - i)).isoformat()
        z = [0.2, -0.3, 0.4, 2.4, 0.1, -0.2, 0.3, 0.5, -0.1, 1.2][i]
        status = "reject" if abs(z) >= 2 else "in_control"
        recs.append(_record("level_1", 100 + 3 * z, 100.0, 3.0, d, status=status,
                            rules=["1_3s"] if status == "reject" else []))
        recs.append(_record("level_2", 200 + 6 * z * 0.5, 200.0, 6.0, d))
    _seed(app_env, recs)
    at = _page(page).run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]


def test_levey_jennings_raw_mode_survives_a_future_only_lot(app_env):
    """Regression: this raised AttributeError ('NoneType' has no 'mean')."""
    from datetime import date
    d = date.today().isoformat()
    _seed(app_env, [_record("level_1", 50.2, 50.0, 2.0, d)], defs=_defs(future_lot=True))
    at = _page("pages/3_Levey_Jennings.py").run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]
    at.radio[0].set_value("Raw result units").run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]


def test_single_test_pdf_page_survives_a_future_only_lot(app_env):
    from datetime import date
    d = date.today().isoformat()
    _seed(app_env, [_record("level_1", 50.2, 50.0, 2.0, d)], defs=_defs(future_lot=True))
    at = _page("pages/5_Reports.py").run()
    at.radio[0].set_value("Single test / level").run()
    at.button[0].click().run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]


def test_creating_an_existing_test_name_does_not_replace_it(app_env):
    _seed(app_env, [])
    at = _page("pages/1_Test_Setup.py").run()
    at.text_input[0].set_value("Glucose")
    at.text_input[1].set_value("mg/dL")
    at.number_input[0].set_value(100.0)   # mean, level 1
    at.number_input[1].set_value(3.0)     # sd, level 1
    at.number_input[2].set_value(200.0)   # mean, level 2
    at.number_input[3].set_value(6.0)     # sd, level 2
    at.button[0].click().run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]
    assert any("already exists" in e.value for e in at.error)
    stored = json.loads((app_env / "test_definitions.json").read_text())
    versions = stored["tests"]["glucose"]["levels"]["level_1"]["versions"]
    assert len(versions) == 1 and versions[0]["mean"] == 100.0


def test_future_dated_entry_is_refused(app_env):
    from datetime import date, timedelta
    _seed(app_env, [])
    at = _page("pages/2_QC_Entry.py").run()
    at.date_input[0].set_value(date.today() + timedelta(days=1)).run()
    at.checkbox(key="inc_glucose_level_1").check().run()
    at.number_input(key="val_glucose_level_1").set_value(100.0).run()
    at.button[0].click().run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]
    assert any("future" in e.value.lower() for e in at.error)
    assert not list(app_env.glob("qc_records_*.json")), "nothing should have been saved"


def test_second_level_submission_re_evaluates_the_whole_run(app_env):
    """Level 1 saved first (warning), Level 2 later -> the run must reject and
    Level 1's stored verdict must be refreshed, not left stale."""
    from datetime import date
    d = date.today().isoformat()
    _seed(app_env, [_record("level_1", 106.5, 100.0, 3.0, d, status="warning", rules=["1_2s"])])
    at = _page("pages/2_QC_Entry.py").run()
    # The form defaults to the NEXT run number (2, because run 1 exists), so the
    # technologist has to point it back at run 1 to add a level to that run.
    at.number_input(key=f"run_number_{BRANCH}_glucose_{d}").set_value(1).run()
    at.checkbox(key="inc_glucose_level_2").check().run()
    at.number_input(key="val_glucose_level_2").set_value(213.0).run()   # z = +2.17
    at.button[0].click().run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]

    stored = json.loads((app_env / f"qc_records_{d[:7]}.json").read_text())["records"]
    by_level = {r["level_id"]: r for r in stored}
    assert set(by_level) == {"level_1", "level_2"}
    assert by_level["level_2"]["overall_status"] == "reject"
    assert "2_2s_within_run" in by_level["level_2"]["violated_rules"]
    assert by_level["level_1"]["overall_status"] == "reject"
    assert "2_2s_within_run" in by_level["level_1"]["violated_rules"]
    assert any(e["field"] == "overall_status" for e in by_level["level_1"]["audit_events"])


def test_a_double_tap_on_save_keeps_the_verdict_and_saves_once(app_env):
    from datetime import date
    d = date.today().isoformat()
    _seed(app_env, [])
    at = _page("pages/2_QC_Entry.py").run()
    at.checkbox(key="inc_glucose_level_1").check().run()
    at.number_input(key="val_glucose_level_1").set_value(112.0).run()      # z = +4: reject
    at.button[0].click().run()
    assert any("REJECT" in e.value for e in at.error)
    at.button[0].click().run()
    assert not at.exception, [f"{e.type}: {e.message}" for e in at.exception]
    said = " ".join(e.value for e in at.error)
    assert "REJECT" in said and "Nothing was saved" not in said, said
    path = app_env / f"qc_records_{d[:7]}.json"
    assert len(json.loads(path.read_text())["records"]) == 1
    # the form still clears for the next run
    at.run()
    assert at.number_input(key="val_glucose_level_1").value is None


def test_the_same_run_with_another_value_is_still_refused(app_env):
    from datetime import date
    d = date.today().isoformat()
    _seed(app_env, [_record("level_1", 101.0, 100.0, 3.0, d)])
    at = _page("pages/2_QC_Entry.py").run()
    at.number_input(key=f"run_number_{BRANCH}_glucose_{d}").set_value(1).run()
    at.checkbox(key="inc_glucose_level_1").check().run()
    at.number_input(key="val_glucose_level_1").set_value(112.0).run()
    at.button[0].click().run()
    assert any("Nothing was saved" in e.value for e in at.error)
