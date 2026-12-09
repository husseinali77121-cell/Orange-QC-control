import pytest

from core.sigma import (
    compute_sigma_for_level, effective_tea_percent, recommend_rules,
    sigma_metric, suggest_clia_tea,
)


def test_sigma_formula():
    # (10 - 2) / 2 = 4
    assert sigma_metric(10, 2, 2) == pytest.approx(4.0)
    # negative bias uses absolute value
    assert sigma_metric(10, -2, 2) == pytest.approx(4.0)


def test_sigma_none_when_cv_zero():
    assert sigma_metric(10, 0, 0) is None


def test_effective_tea_takes_greater_of_pct_and_abs():
    # Glucose 8% or 6 mg/dL: at 50 mg/dL, 6/50 = 12% > 8%
    assert effective_tea_percent(8, 6, 50) == pytest.approx(12.0)
    # at 200 mg/dL, 6/200 = 3% < 8%
    assert effective_tea_percent(8, 6, 200) == pytest.approx(8.0)


def test_effective_tea_abs_only():
    # Calcium ±1.0 mg/dL at 10 mg/dL = 10%
    assert effective_tea_percent(None, 1.0, 10) == pytest.approx(10.0)
    assert effective_tea_percent(None, None, 10) is None


@pytest.mark.parametrize("sigma,cat", [
    (7, "world_class"), (6, "world_class"), (5.5, "excellent"),
    (4.2, "good"), (3.1, "marginal"), (2.5, "poor"), (1.0, "unacceptable"),
])
def test_recommendation_bands(sigma, cat):
    assert recommend_rules(sigma).category == cat


def test_recommendation_none():
    assert recommend_rules(None) is None


@pytest.mark.parametrize("name,key", [
    ("ALT", "alt"), ("SGOT", "ast"), ("Glucose", "glucose"), ("Creat (Jaffe)", "creatinine"),
    ("HDL cholesterol", "hdl"), ("HDL-C", "hdl"), ("Cholesterol", "cholesterol"),
    ("T.protein", "total_protein"), ("Ca", "calcium"), ("PO4", "phosphorus"),
    ("Uric acid", "uric_acid"), ("Ferritin", "ferritin"), ("Trigs", "triglycerides"), ("Triglycerides", "triglycerides"),
    ("Bilirubin T", "bilirubin"), ("Urea", "urea"), ("Albumin", "albumin"), ("Iron", "iron"),
])
def test_clia_suggestion_matching(name, key):
    s = suggest_clia_tea(name)
    assert s is not None and s["key"] == key


@pytest.mark.parametrize("name", ["Bilirubin D", "Direct bilirubin", "Zinc", "Vit D3", "ASO", ""])
def test_clia_suggestion_no_match(name):
    assert suggest_clia_tea(name) is None


def test_short_alias_not_inside_other_words():
    # "ca" must not match inside "Vitamin calc..." style words, "fe" inside "ferritin"
    assert suggest_clia_tea("Ferritin")["key"] == "ferritin"
    assert suggest_clia_tea("Procalcitonin") is None


def test_compute_sigma_observed():
    # mean 100, values with small spread; target 100, TEa 10%
    vals = [98, 100, 102, 100, 99, 101, 100, 100, 98, 102,
            100, 99, 101, 100, 100, 98, 102, 100, 99, 101]
    r = compute_sigma_for_level(vals, target_mean=100, configured_sd=3, tea_percent=10)
    assert r.n == 20
    assert r.cv_source == "observed"
    assert r.bias_source == "observed_vs_target"
    assert r.bias_used == pytest.approx(0.0)
    assert r.reliable
    assert r.sigma == pytest.approx(10 / r.observed_cv)


def test_compute_sigma_sparse_uses_configured_cv():
    r = compute_sigma_for_level([105], target_mean=100, configured_sd=2, tea_percent=10)
    assert r.cv_source == "configured"
    assert r.cv_used == pytest.approx(2.0)
    assert r.bias_used == pytest.approx(5.0)
    assert r.sigma == pytest.approx((10 - 5) / 2)
    assert not r.reliable


def test_manual_bias_overrides_observed():
    r = compute_sigma_for_level([105, 104, 106], target_mean=100, configured_sd=2,
                                tea_percent=10, manual_bias_percent=1.0)
    assert r.bias_source == "manual"
    assert r.bias_used == 1.0


def test_no_tea_no_sigma():
    r = compute_sigma_for_level([100, 101, 99], target_mean=100, configured_sd=1, tea_percent=None)
    assert r.sigma is None
    assert r.recommendation is None
    assert any("TEa" in w for w in r.warnings)
