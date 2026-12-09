from core.quality_summary import build_level_summaries


def _defs(tea=10.0, bias=None):
    return {
        "glucose": {
            "test_id": "glucose", "test_name": "Glucose", "unit": "mg/dL",
            "levels": {"level_2": {"level_id": "level_2", "control_name": "Patho", "versions": []}},
            "tea_percent": tea, "tea_abs": None, "bias_percent": bias,
        }
    }


def _rec(date, result, mean=100.0, sd=2.0, branch="La Cite", status="in_control", run=1, lot="A"):
    return {
        "test_id": "glucose", "level_id": "level_2", "branch": branch, "date": date,
        "run_number": run, "result": result, "mean_used": mean, "sd_used": sd,
        "lot_number": lot, "overall_status": status,
    }


def test_filters_branch_and_counts_saved_status():
    recs = [
        _rec("2026-11-01", 100), _rec("2026-11-02", 107, status="reject"),
        _rec("2026-11-03", 104.5, status="warning"),
        _rec("2026-11-03", 150, branch="Diamond", status="reject"),
    ]
    rows = build_level_summaries(_defs(), recs, branch="La Cite")
    assert len(rows) == 1
    r = rows[0]
    assert r.n_runs == 3 and r.n_reject == 1 and r.n_warning == 1


def test_sigma_uses_current_lot_only():
    recs = [_rec(f"2026-10-{d:02d}", 120, mean=120, sd=3, lot="OLD") for d in range(1, 6)]
    recs += [_rec(f"2026-11-{d:02d}", 100 + (d % 2), lot="NEW") for d in range(1, 6)]
    r = build_level_summaries(_defs(), recs, branch="La Cite")[0]
    assert r.lot_number == "NEW"
    assert r.sigma.n == 5
    assert r.target_mean == 100.0


def test_trend_uses_longer_history():
    period = [_rec("2026-11-15", 102.6)]
    history = [_rec(f"2026-{m:02d}-15", 102.6) for m in range(1, 11)] + period
    r = build_level_summaries(_defs(), period, branch="La Cite", trend_records=history)[0]
    assert r.n_runs == 1
    assert len(r.z_scores) == 11
    assert r.trend.status == "alert"   # steady +1.3 SD shift


def test_no_tea_gives_no_sigma_but_still_row():
    r = build_level_summaries(_defs(tea=None), [_rec("2026-11-01", 100)], branch="La Cite")[0]
    assert r.sigma.sigma is None


def test_sigma_window_separate_from_counts():
    month = [_rec("2026-11-10", 101)]
    six = [_rec(f"2026-{m:02d}-10", 100 + (m % 3) - 1) for m in range(6, 11)] + month
    r = build_level_summaries(_defs(), month, branch="La Cite", sigma_records=six)[0]
    assert r.n_runs == 1
    assert r.sigma.n == 6


def test_level_with_history_but_no_qc_this_month_still_listed():
    hist = [_rec("2026-10-10", 100)]
    rows = build_level_summaries(_defs(), [], branch="La Cite", sigma_records=hist, trend_records=hist)
    assert len(rows) == 1 and rows[0].n_runs == 0
