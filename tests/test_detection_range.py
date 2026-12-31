"""detection_range_m is the range at which the SNR margin reaches zero.

Rain and gas losses depend on range, so scaling the margin by R^4 alone is wrong
whenever they are on. The defining check is to evaluate again at the reported
range and find no margin left.
"""

import pytest

from phased_array_systems.architecture import Architecture, ArrayConfig, RFChainConfig
from phased_array_systems.evaluate import evaluate_case
from phased_array_systems.scenarios import RadarDetectionScenario

ARCH = Architecture(
    array=ArrayConfig(nx=32, ny=32),
    rf=RFChainConfig(tx_power_w_per_elem=5.0, feed_loss_db=0.0),
)


def evaluate(range_m: float, **overrides) -> dict:
    fields = {
        "freq_hz": 10e9,
        "bandwidth_hz": 1e6,
        "target_rcs_dbsm": 0.0,
        "n_pulses": 10,
        "range_m": range_m,
        **overrides,
    }
    return evaluate_case(ARCH, RadarDetectionScenario(**fields))


WEATHER = [
    {"include_atmos_loss": True},
    {"rain_rate_mm_hr": 10.0},
    {"include_atmos_loss": True, "rain_rate_mm_hr": 25.0},
    # Grazing angle, and with it the path through the gas, follows the range
    {"include_atmos_loss": True, "antenna_height_m": 3000.0},
]


@pytest.mark.parametrize("weather", WEATHER)
@pytest.mark.parametrize("freq_hz", [3e9, 10e9, 35e9])
@pytest.mark.parametrize("range_m", [2e3, 20e3, 200e3])
def test_the_margin_is_zero_at_the_reported_range(range_m, freq_hz, weather):
    reported = evaluate(range_m, freq_hz=freq_hz, **weather)["detection_range_m"]
    assert reported > 0.0
    again = evaluate(reported, freq_hz=freq_hz, **weather)
    assert again["snr_margin_db"] == pytest.approx(0.0, abs=1e-6)
    assert again["detection_range_m"] == pytest.approx(reported, rel=1e-6)


@pytest.mark.parametrize("range_m", [1e3, 50e3, 5000e3])
def test_without_range_dependent_loss_it_is_the_fourth_root_law(range_m):
    """Including far past the old cutoff, where a margin below -40 dB read 0 km."""
    m = evaluate(range_m)
    assert m["propagation_loss_db"] == 0.0
    assert m["detection_range_m"] == pytest.approx(range_m * 10 ** (m["snr_margin_db"] / 40))
    assert m["detection_range_m"] == pytest.approx(evaluate(20e3)["detection_range_m"])


def test_a_short_ranged_radar_in_rain_does_not_read_zero():
    """35 GHz in 10 mm/h, evaluated at 50 km: more than 40 dB short there."""
    m = evaluate(50e3, freq_hz=35e9, rain_rate_mm_hr=10.0)
    assert m["snr_margin_db"] < -20.0
    clear = evaluate(50e3, freq_hz=35e9)["detection_range_m"]
    assert 1e3 < m["detection_range_m"] < clear


MTI = {
    "clutter_type": "ground",
    "mti_n_pulse": 3,
    "prf_hz": 2000.0,
    "antenna_height_m": 100.0,
}


def test_a_target_in_the_mti_null_has_no_detection_range():
    m = evaluate(20e3, target_radial_velocity_ms=0.0, **MTI)
    assert m["mti_target_nulled"] is True
    assert m["detection_range_m"] == 0.0


def test_clutter_keeps_the_fourth_root_scaling():
    """Clutter does not follow R^4, so with clutter the figure is an estimate."""
    m = evaluate(20e3, include_atmos_loss=True, **MTI)
    assert m["detection_range_m"] == pytest.approx(20e3 * 10 ** (m["snr_margin_db"] / 40))
