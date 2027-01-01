"""
tests/test_models.py
--------------------
Control-lot version selection and record loading.

`active_version()` must stay strict (QC Entry refuses to score against a lot
that was not in effect yet). `reference_version()` is the display-only
fallback the Levey-Jennings page and the PDF use, added after those pages
crashed with AttributeError whenever no lot was active today.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import ControlLevel, LevelVersion, QCRecord


def level(*versions):
    return ControlLevel(level_id="level_1", control_name="Level 1", versions=list(versions))


def v(start, mean, sd=1.0, lot="L"):
    return LevelVersion(effective_from=start, lot_number=lot, expiry_date=None, mean=mean, sd=sd)


def test_active_version_is_strict_about_future_lots():
    lv = level(v("2027-01-01", 50.0))
    assert lv.active_version("2026-12-20") is None


def test_active_version_picks_the_newest_effective_lot():
    lv = level(v("2026-01-01", 100.0, lot="A"), v("2026-10-01", 110.0, lot="B"))
    assert lv.active_version("2026-12-20").lot_number == "B"
    assert lv.active_version("2026-05-01").lot_number == "A"


def test_reference_version_falls_back_to_the_lot_the_records_used():
    lv = level(v("2027-01-01", 50.0, lot="FUTURE"), v("2026-09-01", 90.0, lot="USED"))
    recs = [{"mean_used": 90.0, "sd_used": 1.0}]
    assert lv.reference_version("2026-12-20", fallback_records=recs).lot_number == "USED"


def test_reference_version_falls_back_to_newest_configured_lot():
    lv = level(v("2027-01-01", 50.0, lot="F1"), v("2027-02-01", 51.0, lot="F2"))
    assert lv.reference_version("2026-12-20", fallback_records=[]).lot_number == "F2"


def test_reference_version_is_none_without_any_lot():
    assert level().reference_version() is None


def test_reference_version_prefers_the_active_lot():
    lv = level(v("2026-01-01", 100.0, lot="A"), v("2026-10-01", 110.0, lot="B"))
    assert lv.reference_version("2026-12-20").lot_number == "B"


def test_qc_record_from_dict_ignores_keys_written_later():
    """A correction adds `correction_reason`; loading it used to raise TypeError."""
    d = {"id": "x", "test_id": "glu", "test_name": "Glucose", "level_id": "l1",
         "control_name": "L1", "branch": "La Cité", "date": "2026-12-01", "run_number": 1,
         "result": 100.0, "unit": "mg/dL", "mean_used": 100.0, "sd_used": 3.0,
         "lot_number": "A", "operator": "Tech", "overall_status": "in_control",
         "correction_reason": "typo", "some_future_field": 1}
    rec = QCRecord.from_dict(d)
    assert rec.id == "x" and rec.branch == "La Cité"


def test_cv_percent_guards_zero_mean():
    assert v("2026-01-01", 0.0, 2.0).cv_percent == 0.0
    assert v("2026-01-01", 100.0, 2.0).cv_percent == 2.0
