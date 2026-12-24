"""
tests/test_local_mode_paths.py
------------------------------
Dec 2026 regression: local mode (the documented way to try the app offline
before wiring a data repo) wrote every file to ./data/data/ instead of
./data/, because the logical paths already began with "data/" and
LOCAL_DATA_DIR already ended in "data". Symptom: the app looked empty even
after saving (it was reading a different folder than the README and
.gitignore describe), and locally saved QC records landed outside
.gitignore's `data/*.json` rule.

These tests pin both layouts: local -> <repo>/data/<file>,
GitHub -> <data repo>/data/<file> (unchanged, so existing data repos keep
working).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import data_manager


def test_local_mode_writes_into_data_dir_not_data_data(tmp_path, monkeypatch):
    monkeypatch.setattr(data_manager, "LOCAL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_manager, "_github_configured", lambda: False)

    data_manager.save_test_definition(
        {"test_id": "glucose", "test_name": "Glucose", "unit": "mg/dL", "levels": {}}, "add")
    data_manager.append_qc_records("2026-12", [{"id": "a", "test_id": "glucose"}], "add")

    assert os.path.exists(os.path.join(tmp_path, "test_definitions.json"))
    assert os.path.exists(os.path.join(tmp_path, "qc_records_2026-12.json"))
    assert not os.path.exists(os.path.join(tmp_path, "data")), \
        "local mode must not create a nested data/data folder"

    assert json.load(open(os.path.join(tmp_path, "test_definitions.json")))["tests"]["glucose"]


def test_local_mode_round_trip_is_visible_to_the_app(tmp_path, monkeypatch):
    monkeypatch.setattr(data_manager, "LOCAL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_manager, "_github_configured", lambda: False)

    data_manager.append_qc_records("2026-12", [{"id": "a", "test_id": "glucose",
                                                "level_id": "l1", "branch": "La Cité",
                                                "date": "2026-12-01", "run_number": 1}], "add")
    got = data_manager.load_qc_records("2026-12")
    assert [r["id"] for r in got] == ["a"]


def test_github_mode_keeps_the_data_prefix(monkeypatch):
    """Existing data repos store files under data/ — that path must not move."""
    seen = {}

    def fake_get(path):
        seen.setdefault("gets", []).append(path)
        return None

    def fake_put(path, data, message, sha):
        seen.setdefault("puts", []).append(path)

    monkeypatch.setattr(data_manager, "_github_configured", lambda: True)
    monkeypatch.setattr(data_manager, "_gh_get_file", fake_get)
    monkeypatch.setattr(data_manager, "_repo", lambda: "o/r")
    monkeypatch.setattr(data_manager, "_branch", lambda: "main")
    data_manager.refresh_reads()
    monkeypatch.setattr(data_manager, "_gh_put_file", fake_put)

    data_manager.save_test_definition({"test_id": "glucose", "test_name": "Glucose",
                                       "unit": "mg/dL", "levels": {}}, "add")
    data_manager.load_qc_records("2026-12")

    assert seen["puts"] == ["data/test_definitions.json"]
    assert "data/qc_records_2026-12.json" in seen["gets"]
