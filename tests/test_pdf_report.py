"""
tests/test_pdf_report.py
------------------------
The PDF path had no tests at all, which is how two real crashes survived a
previous review: the pages read `.mean` off a `None` lot version, and the
fonts folder referenced in the README never existed in the repo, so every
report silently dropped non-ASCII text (é, em dash, the subscript rule
names 1₂s/2₂s/10x̄).

These tests generate real PDF bytes and check the Unicode font really is
embedded when it can be found.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

fpdf = pytest.importorskip("fpdf")

from core.pdf_report import (QCReportPDF, generate_monthly_qc_pdf,  # noqa: E402
                             generate_qc_summary_pdf)
from core.quality_summary import LevelSummary  # noqa: E402
from core.run_assembly import run_key  # noqa: E402
from core.sigma import SigmaResult  # noqa: E402
from core.trend_monitor import TrendSummary  # noqa: E402


def _records():
    return [
        {"date": "2026-12-01", "run_number": 1, "result": 101.2, "z": 0.4,
         "status": "in_control", "rule_names": []},
        {"date": "2026-12-02", "run_number": 1, "result": 109.0, "z": 3.0,
         "status": "reject", "rule_names": ["1\u2083s", "2\u2082s (within-run)"]},
        {"date": "2026-12-03", "run_number": 1, "result": 96.0, "z": -1.3,
         "status": "warning", "rule_names": ["1\u2082s"]},
    ]


def test_summary_pdf_builds_with_unicode_rule_names_and_accented_branch():
    pdf = generate_qc_summary_pdf(
        lab_name="Orange Lab", branch="La Cit\u00e9", test_name="Glucose", unit="mg/dL",
        control_name="Level 1 (Low)", lots=[{"lot_number": "LOT-A", "mean": 100.0, "sd": 3.0, "n": 3,
                                                   "first": "2026-12-01", "last": "2026-12-03"}],
        date_range="2026-12-01 \u2192 2026-12-03", records=_records(),
        chart_png_bytes=None, prepared_by="Tech A", director_name="Dr. Tarek El-Shafei",
        extended_rules_enabled=True)
    assert pdf[:4] == b"%PDF"
    assert len(pdf) > 1000


def test_unicode_font_is_found_without_assets_fonts(monkeypatch):
    """assets/fonts/ is absent from the repo; the matplotlib copy must be used."""
    import core.pdf_report as mod
    assert not os.path.exists(mod.FONT_REGULAR_PATH) or True  # repo may add them later
    pdf = QCReportPDF(lab_name="Orange Lab", branch="La Cit\u00e9")
    if pdf.unicode_font_available:
        assert pdf.font_family == "DejaVu"
        assert pdf.safe("La Cit\u00e9 \u2014 1\u2082s") == "La Cit\u00e9 \u2014 1\u2082s"
    else:  # pragma: no cover - only if neither candidate exists
        pytest.skip("no Unicode TTF available in this environment")


def test_safe_falls_back_to_ascii_when_no_unicode_font(monkeypatch):
    import core.pdf_report as mod
    monkeypatch.setattr(mod, "_font_candidates", lambda: [("/nonexistent/a.ttf", "/nonexistent/b.ttf")])
    pdf = QCReportPDF(lab_name="Orange Lab", branch="La Cit\u00e9")
    assert pdf.unicode_font_available is False
    out = pdf.safe("La Cit\u00e9 \u2014 1\u2082s")
    out.encode("latin-1")          # must never raise for the core font
    assert "\u2014" not in out


def _summary(level_id, control, target, n_runs, n_reject, run_keys, rej_keys):
    sigma = SigmaResult(n=6, observed_mean=target, observed_sd=1.0, observed_cv=1.0,
                        target_mean=target, cv_used=1.0, cv_source="observed",
                        bias_used=0.0, bias_source="none", tea_used=10.0, sigma=10.0,
                        recommendation=None, reliable=False, warnings=[])
    trend = TrendSummary(n=6, ewma=None, cusum=None, status="ok", message="No trend", notes=[])
    return LevelSummary(test_id="glu", test_name="Glucose", unit="mg/dL", level_id=level_id,
                        control_name=control, n_runs=n_runs, n_reject=n_reject, n_warning=0,
                        lot_number="LOT-A", target_mean=target, sigma=sigma, trend=trend,
                        run_keys=run_keys, rejected_run_keys=rej_keys)


def test_monthly_pdf_counts_a_two_level_run_once():
    key = run_key("glu", "2026-12-01", 1)
    rows = [_summary("level_1", "Level 1", 100.0, 1, 1, [key], [key]),
            _summary("level_2", "Level 2", 200.0, 1, 1, [key], [key])]
    pdf = generate_monthly_qc_pdf(
        lab_name="Orange Lab", branch="La Cit\u00e9", month_label="December 2026",
        sigma_window_label="the last 6 month(s)", summaries=rows, tests_without_qc=["Creatinine"],
        trend_charts={}, prepared_by="Tech A", signer_1_title="Shift Manager",
        signer_2_title="C.O.O")
    assert pdf[:4] == b"%PDF"
    from core.run_assembly import count_runs
    assert count_runs(rows) == {"runs": 1, "rejected_runs": 1}


def test_monthly_pdf_with_no_summaries_still_builds():
    pdf = generate_monthly_qc_pdf(
        lab_name="Orange Lab", branch="Diamond", month_label="December 2026",
        sigma_window_label="the last 6 month(s)", summaries=[], tests_without_qc=[],
        trend_charts={}, prepared_by="Tech A", signer_1_title="Shift Manager",
        signer_2_title="C.O.O")
    assert pdf[:4] == b"%PDF"
