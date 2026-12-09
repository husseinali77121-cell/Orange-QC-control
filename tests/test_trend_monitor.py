import pytest

from core.trend_monitor import cusum, ewma, summarize


def test_ewma_in_control_no_signal():
    z = [0.3, -0.4, 0.1, -0.2, 0.5, -0.1, 0.0, 0.2, -0.3, 0.1]
    r = ewma(z)
    assert r.signal_index is None
    assert not r.last_signal


def test_ewma_first_value_and_limit():
    r = ewma([1.0])
    assert r.values[0] == pytest.approx(0.2)
    # first limit = 3*sqrt(0.2/1.8*(1-0.8^2)) = 3*0.2 = 0.6
    assert r.ucl[0] == pytest.approx(0.6)


def test_ewma_detects_small_persistent_shift():
    # A steady +1.2 SD shift: no single point breaks 1-3s, but EWMA should signal.
    z = [0.0] * 5 + [1.2] * 10
    r = ewma(z)
    assert r.signal_index is not None
    assert r.signal_direction == "high"
    assert r.last_signal


def test_cusum_detects_low_shift():
    z = [0.0] * 3 + [-1.0] * 10
    r = cusum(z)
    assert r.signal_direction == "low"
    assert r.last_signal
    # C- grows by 0.5 per point at z=-1, k=0.5 -> crosses 4 after 9 shifted points
    assert r.signal_index == 3 + 8


def test_cusum_no_signal_random():
    z = [0.5, -0.5, 0.4, -0.6, 0.3, -0.2, 0.1, -0.1]
    r = cusum(z)
    assert r.signal_index is None


def test_summarize_insufficient():
    assert summarize([0.1, 0.2]).status == "insufficient"


def test_summarize_ok():
    assert summarize([0.2, -0.3, 0.1, -0.1, 0.0, 0.2, -0.2]).status == "ok"


def test_summarize_alert():
    s = summarize([0.0] * 4 + [1.5] * 8)
    assert s.status == "alert"
    assert "HIGH" in s.message


def test_ewma_bad_lambda():
    with pytest.raises(ValueError):
        ewma([0.0], lam=0)
