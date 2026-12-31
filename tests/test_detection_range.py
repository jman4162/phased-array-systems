"""detection_range_m is the range at which the SNR margin reaches zero.

Rain and gas losses depend on range, so scaling the margin by R^4 alone is wrong
whenever they are on. The defining check is to evaluate again at the reported
range and find no margin left.
"""

import numpy as np
import pytest

from phased_array_systems.architecture import Architecture, ArrayConfig, RFChainConfig
from phased_array_systems.evaluate import evaluate_case
from phased_array_systems.models.radar.equation import _MAX_LOSS_GROWTH, _propagation_losses
from phased_array_systems.scenarios import RadarDetectionScenario

ARCH = Architecture(
    array=ArrayConfig(nx=32, ny=32),
    rf=RFChainConfig(tx_power_w_per_elem=5.0, feed_loss_db=0.0),
)


def evaluate(range_m: float, arch: Architecture = ARCH, **overrides) -> dict:
    fields = {
        "freq_hz": 10e9,
        "bandwidth_hz": 1e6,
        "target_rcs_dbsm": 0.0,
        "n_pulses": 10,
        "range_m": range_m,
        **overrides,
    }
    return evaluate_case(arch, RadarDetectionScenario(**fields))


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


@pytest.mark.parametrize(
    ("freq_hz", "tx_power_w", "peak_loss_range_m"),
    [
        (24e9, 100.0, 201.5e3),
        (24e9, 614.0, 201.5e3),  # The margin dips only 0.3 dB below zero
        (35e9, 20.0, 321.7e3),
        (35e9, 23.5, 321.7e3),  # 0.2 dB
    ],
)
def test_it_is_the_nearest_range_where_the_margin_runs_out(freq_hz, tx_power_w, peak_loss_range_m):
    """The computed grazing angle rises past 150 km, so gas loss peaks and then
    falls, and these radars run out of margin near the peak and again past 1000
    km. The answer is the first, from whatever range the case is evaluated at."""
    case = {
        "arch": Architecture(
            array=ArrayConfig(nx=256, ny=256),
            rf=RFChainConfig(tx_power_w_per_elem=tx_power_w, feed_loss_db=0.0),
        ),
        "freq_hz": freq_hz,
        "bandwidth_hz": 1e5,
        "target_rcs_dbsm": 10.0,
        "n_pulses": 64,
        "include_atmos_loss": True,
    }
    reported = [
        evaluate(r, **case)["detection_range_m"] for r in (20e3, 100e3, 150e3, 400e3, 1500e3)
    ]
    assert reported == pytest.approx([reported[0]] * 5, rel=1e-6)
    nearest = reported[0]
    assert nearest < peak_loss_range_m
    for fraction in (0.05, 0.3, 0.6, 0.9, 0.99, 0.9995):
        assert evaluate(fraction * nearest, **case)["snr_margin_db"] > 0.0
    assert evaluate(nearest, **case)["snr_margin_db"] == pytest.approx(0.0, abs=1e-6)
    assert evaluate(1.0005 * nearest, **case)["snr_margin_db"] < 0.0


@pytest.mark.parametrize("rain_rate_mm_hr", [0.0, 1.0, 4.5, 25.0, 150.0])
@pytest.mark.parametrize("freq_hz", [1.5e9, 3.5e9, 10e9, 35e9, 94e9])
def test_loss_grows_no_faster_than_the_range_search_assumes(freq_hz, rain_rate_mm_hr):
    """The search starts from a bound on the loss and steps by a bound on its growth."""
    scenario = RadarDetectionScenario(
        freq_hz=freq_hz,
        bandwidth_hz=1e6,
        range_m=1e4,
        target_rcs_dbsm=0.0,
        include_atmos_loss=True,
        rain_rate_mm_hr=rain_rate_mm_hr,
    )
    ranges_m = np.geomspace(1.0, 5e6, 1500)
    loss_db = np.array([sum(_propagation_losses(scenario, float(r))[1:]) for r in ranges_m])
    assert (loss_db <= loss_db[0] * ranges_m * (1 + 1e-9)).all()
    growth = np.diff(loss_db) / np.diff(ranges_m) / loss_db[0]
    assert growth.max() < 0.8 * _MAX_LOSS_GROWTH


@pytest.mark.parametrize(("freq_hz", "range_m"), [(325e9, 200e3), (557e9, 1e3)])
def test_a_loss_of_thousands_of_decibels_does_not_stop_the_case(freq_hz, range_m):
    """At a water vapor line the margin is below -10,000 dB."""
    m = evaluate(range_m, freq_hz=freq_hz, include_atmos_loss=True)
    assert m["snr_margin_db"] < -10_000.0
    again = evaluate(m["detection_range_m"], freq_hz=freq_hz, include_atmos_loss=True)
    assert again["snr_margin_db"] == pytest.approx(0.0, abs=1e-6)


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
