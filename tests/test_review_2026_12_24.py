"""Line-by-line review, 24 Dec 2026."""
import base64
import json

import pytest

from core import data_manager as dm
from core.models import QCPoint
from core.quality_summary import build_level_summaries
from core.run_assembly import later_runs_affected, verdicts_of_run
from core.sigma import suggest_clia_tea
from core.trend_monitor import summarize
from core.westgard_engine import evaluate_run


def pt(level, result, mean=100.0, sd=5.0, date="2026-12-01", run=1):
    return QCPoint(level, date, run, result, mean, sd)


def rec(i, level, result, date, run=1, status="in_control", lot="A", mean=100.0, sd=5.0):
    return {"id": i, "test_id": "g", "branch": "La Cité", "level_id": level, "control_name": level, "date": date,
            "run_number": run, "result": result, "mean_used": mean, "sd_used": sd, "lot_number": lot,
            "overall_status": status, "violated_rules": []}


@pytest.mark.parametrize("result,expected", [
    (110, "in_control"), (110.1, "warning"), (90, "in_control"), (115, "warning"), (115.1, "reject"), (84.9, "reject")])
def test_a_result_on_the_limit_is_inside_it(result, expected):
    assert evaluate_run([pt("l1", result)], []).overall_status == expected


def test_binary_rounding_does_not_push_a_result_over_the_limit():
    assert evaluate_run([pt("l1", 0.9, 0.6, 0.1)], []).overall_status == "warning"      # exactly 3SD
    assert evaluate_run([pt("l1", 1.2, 1.0, 0.1)], []).overall_status == "in_control"   # exactly 2SD


def test_four_results_on_one_sd_are_not_a_4_1s():
    hist = [pt("l1", 105, date=f"2026-11-0{d}") for d in (1, 2, 3)]
    assert evaluate_run([pt("l1", 105)], hist).overall_status == "in_control"
    hist = [pt("l1", 105.5, date=f"2026-11-0{d}") for d in (1, 2, 3)]
    assert evaluate_run([pt("l1", 105.5)], hist).overall_status == "reject"


def test_trend_direction_is_the_latest_not_the_first():
    s = summarize([2.5] * 5 + [-2.5] * 14)
    assert s.status == "alert" and "LOW" in s.message and "HIGH" not in s.message


def test_two_lots_with_the_same_limits_are_two_lots():
    lvl = {"level_id": "l1", "control_name": "L1", "versions": []}
    defs = {"g": {"test_id": "g", "test_name": "Glucose", "levels": {"l1": lvl}}}
    recs = [rec(str(i), "l1", 110, f"2026-11-{i:02d}", lot="A") for i in range(1, 9)]
    recs += [rec("n" + str(i), "l1", 100 + i, f"2026-12-0{i}", lot="B") for i in range(1, 4)]
    row = build_level_summaries(defs, recs, "La Cité")[0]
    assert row.lot_number == "B" and row.sigma.n == 3


@pytest.mark.parametrize("name", ["CA 125", "CA 19-9", "CA15-3", "Microalbumin", "CK-MB", "Glucose CSF"])
def test_no_clia_suggestion_for_a_different_test(name):
    assert suggest_clia_tea(name) is None


@pytest.mark.parametrize("name,key", [("Ca", "calcium"), ("Magnesium", "magnesium"), ("LDH", "ldh"), ("CPK", "ck"),
                                      ("Amylase", "amylase"), ("Creatinine", "creatinine"), ("Triglycerides", "triglycerides")])
def test_clia_suggestions(name, key):
    assert suggest_clia_tea(name)["key"] == key


def test_deleting_one_level_clears_the_r4s_of_the_other():
    a, b = rec("a", "l1", 112, "2026-12-01"), rec("b", "l2", 88, "2026-12-01")
    assert verdicts_of_run([a, b], [])["a"]["overall_status"] == "reject"
    assert verdicts_of_run([a], [])["a"]["overall_status"] == "warning"


def test_later_runs_judged_with_a_wrong_value_are_listed_not_changed():
    # 1 Dec was typed 112 and is now corrected to 101; 2 Dec was rejected by 2-2s because of it
    rows = [rec("a", "l1", 101, "2026-12-01"), rec("b", "l1", 111, "2026-12-02", status="reject"),
            rec("c", "l1", 100, "2026-12-03")]
    got = later_runs_affected(rows, "2026-12-01", 1)
    assert got == [{"date": "2026-12-02", "run_number": 1, "was": ["reject"], "now": ["warning"]}]
    assert rows[1]["overall_status"] == "reject"


class _Resp:
    def __init__(self, code, body=None, raw=b""):
        self.status_code, self._b, self.content = code, body, raw

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


@pytest.fixture
def github(monkeypatch):
    monkeypatch.setattr(dm, "_repo", lambda: "o/r")
    monkeypatch.setattr(dm, "_branch", lambda: "main")
    monkeypatch.setattr(dm, "_headers", lambda: {"Accept": "application/vnd.github+json"})
    monkeypatch.setattr(dm, "_github_configured", lambda: True)
    monkeypatch.setattr(dm.time, "sleep", lambda *_: None)
    dm.refresh_reads()


def test_a_month_file_above_1mb_still_opens(github, monkeypatch):
    def get(url, headers=None, params=None, timeout=None):
        if "raw" in headers["Accept"]:
            return _Resp(200, raw=json.dumps({"records": [{"id": "é"}]}).encode())
        return _Resp(200, {"content": "", "encoding": "none", "sha": "s"})
    monkeypatch.setattr(dm.requests, "get", get)
    assert dm.load_qc_records("2026-12") == [{"id": "é"}]


def _store(monkeypatch, files, before_put=None):
    def get(url, headers=None, params=None, timeout=None):
        name = url.rsplit("/", 1)[1]
        if name not in files:
            return _Resp(404)
        text = files[name]
        return _Resp(200, {"content": base64.b64encode(text.encode()).decode(), "sha": str(hash(text))})

    def put(url, headers=None, json=None, timeout=None):
        name = url.rsplit("/", 1)[1]
        if before_put:
            before_put.pop()(files, name) if before_put else None
        sha = str(hash(files[name])) if name in files else None
        if sha != json.get("sha"):
            return _Resp(409 if json.get("sha") else 422)
        files[name] = base64.b64decode(json["content"]).decode()
        return _Resp(200, {})
    monkeypatch.setattr(dm.requests, "get", get)
    monkeypatch.setattr(dm.requests, "put", put)


def test_two_phones_creating_the_month_file_together_keep_both(github, monkeypatch):
    files = {}
    other = rec("x", "l2", 100, "2026-12-01")
    _store(monkeypatch, files, [lambda f, n: f.update({n: json.dumps({"records": [other]})})])
    dm.append_qc_records("2026-12", [rec("a", "l1", 100, "2026-12-01")], "m")
    assert {r["id"] for r in dm.load_qc_records("2026-12")} == {"x", "a"}


def test_two_phones_saving_the_same_run_store_it_once(github, monkeypatch):
    files = {}
    same = rec("x", "l1", 100, "2026-12-01")
    _store(monkeypatch, files, [lambda f, n: f.update({n: json.dumps({"records": [same]})})])
    with pytest.raises(dm.DuplicateRunError):
        dm.append_qc_records("2026-12", [rec("a", "l1", 101, "2026-12-01")], "m")
    assert [r["id"] for r in dm.load_qc_records("2026-12")] == ["x"]


def test_reads_are_not_repeated_on_every_click_but_a_save_shows_at_once(github, monkeypatch):
    files = {"qc_records_2026-12.json": json.dumps({"records": []})}
    _store(monkeypatch, files)
    inner, n = dm.requests.get, []
    monkeypatch.setattr(dm.requests, "get", lambda *a, **k: (n.append(1), inner(*a, **k))[1])
    for _ in range(5):
        dm.load_qc_records("2026-12")
    assert len(n) == 1
    dm.append_qc_records("2026-12", [rec("a", "l1", 100, "2026-12-01")], "m")
    assert len(dm.load_qc_records("2026-12")) == 1


def test_no_connection_is_a_plain_message(github, monkeypatch):
    def down(*a, **k):
        raise dm.requests.ConnectionError("dns")
    monkeypatch.setattr(dm.requests, "get", down)
    with pytest.raises(dm.StorageError, match="مفيش اتصال"):
        dm._gh_get_file("x")
    shown = []

    class Stop(BaseException):
        pass

    def stop():
        raise Stop

    monkeypatch.setattr(dm.st, "error", shown.append)
    monkeypatch.setattr(dm.st, "stop", stop)
    with pytest.raises(Stop):
        dm.load_qc_records("2026-12")
    assert "مفيش اتصال" in shown[0]


def test_a_save_that_timed_out_is_not_called_unsaved(github, monkeypatch):
    monkeypatch.setattr(dm.requests, "get", lambda *a, **k: _Resp(404))

    def slow(*a, **k):
        raise dm.requests.Timeout("t")
    monkeypatch.setattr(dm.requests, "put", slow)
    with pytest.raises(dm.StorageError, match="مش مؤكد"):
        dm.append_qc_records("2026-12", [rec("a", "l1", 100, "2026-12-01")], "m")


def test_expired_token_is_named(github, monkeypatch):
    monkeypatch.setattr(dm.requests, "get", lambda *a, **k: _Resp(401))
    with pytest.raises(dm.StorageError, match="التوكن"):
        dm._gh_get_file("x")
