"""Where the feed network sits decides what its loss costs.

Behind the amplifiers of a T/R module, the beamformer's loss reaches the noise
figure divided by the low-noise amplifier's gain, and it is spent before the
power amplifier on transmit. Ahead of them it costs its full value.
"""

import math

import pytest

from phased_array_systems.architecture import (
    Architecture,
    ArrayConfig,
    RFChainConfig,
    TRComponent,
    TRModuleConfig,
)
from phased_array_systems.evaluate import evaluate_case
from phased_array_systems.scenarios import CommsLinkScenario, RadarDetectionScenario

ARRAY = ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5)
LNA = {"name": "lna", "gain_db": 25.0, "nf_db": 3.0}
RADAR = RadarDetectionScenario(freq_hz=10e9, bandwidth_hz=1e6, range_m=30e3, target_rcs_dbsm=0.0)
COMMS = CommsLinkScenario(freq_hz=10e9, bandwidth_hz=10e6, range_m=100e3, required_snr_db=10.0)


def module(lna_gain_db: float = 25.0) -> TRModuleConfig:
    return TRModuleConfig(
        rx_chain=[TRComponent(name="lna", gain_db=lna_gain_db, noise_figure_db=3.0)]
    )


def arch(trm: TRModuleConfig | None = None, **rf) -> Architecture:
    return Architecture(array=ARRAY, rf=RFChainConfig(tx_power_w_per_elem=5.0, **rf), trm=trm)


def friis_nf_db(loss_db: float, lna_gain_db: float = 25.0, lna_nf_db: float = 3.0) -> float:
    """Noise figure of an LNA followed by a passive loss at 290 K."""
    loss = 10 ** (loss_db / 10)
    return 10 * math.log10(10 ** (lna_nf_db / 10) + (loss - 1) / 10 ** (lna_gain_db / 10))


@pytest.mark.parametrize("lna_gain_db", [25.0, 10.0, 0.0])
@pytest.mark.parametrize("loss_db", [1.0, 3.0, 6.0])
def test_radar_loss_behind_a_module_follows_friis(loss_db, lna_gain_db):
    lossless = evaluate_case(arch(module(lna_gain_db), feed_loss_db=0.0), RADAR)
    lossy = evaluate_case(arch(module(lna_gain_db), feed_loss_db=loss_db), RADAR)
    expected_nf = friis_nf_db(loss_db, lna_gain_db)

    assert lossy["noise_figure_used_db"] == pytest.approx(expected_nf)
    assert lossy["cascade_gain_db"] == pytest.approx(lna_gain_db - loss_db)
    # 290 K antenna, so the SNR moves by exactly the change in noise figure
    assert lossless["snr_single_pulse_db"] - lossy["snr_single_pulse_db"] == pytest.approx(
        expected_nf - 3.0
    )
    assert lossy["system_loss_db"] == 0.0


def test_other_system_losses_are_still_charged_in_full():
    base = evaluate_case(arch(module()), RADAR)
    lossy = evaluate_case(arch(module(), system_loss_db=2.0), RADAR)
    assert base["snr_single_pulse_db"] - lossy["snr_single_pulse_db"] == pytest.approx(2.0)
    assert lossy["system_loss_db"] == 2.0


@pytest.mark.parametrize("rf", [{}, {"rx_stages": [LNA]}])
def test_without_a_module_the_loss_is_charged_in_full(rf):
    """rx_stages alone does not say which side of the feed the amplifier is on."""
    lossless = evaluate_case(arch(feed_loss_db=0.0, **rf), RADAR)
    lossy = evaluate_case(arch(feed_loss_db=3.0, **rf), RADAR)
    assert lossless["snr_single_pulse_db"] - lossy["snr_single_pulse_db"] == pytest.approx(3.0)
    assert lossy["noise_figure_used_db"] == pytest.approx(3.0)


def test_the_automatic_choice_can_be_overridden_both_ways():
    forced_on = evaluate_case(
        arch(feed_loss_db=3.0, rx_stages=[LNA], feed_behind_amplifiers=True), RADAR
    )
    automatic = evaluate_case(arch(module(), feed_loss_db=3.0), RADAR)
    assert forced_on["snr_single_pulse_db"] == pytest.approx(automatic["snr_single_pulse_db"])

    forced_off = evaluate_case(
        arch(module(), feed_loss_db=3.0, feed_behind_amplifiers=False), RADAR
    )
    passive = evaluate_case(arch(feed_loss_db=3.0), RADAR)
    assert forced_off["snr_single_pulse_db"] == pytest.approx(passive["snr_single_pulse_db"])


def test_a_receiver_chain_that_replaces_the_modules_is_not_assumed_ahead_of_the_feed():
    """Explicit rx_stages may run past the feed to the mixer and IF amplifier.

    Placing the feed after all of them would divide its loss by gain it never
    sees, so 10 dB of loss would all but disappear.
    """
    receiver = [
        LNA,
        {"name": "mixer", "gain_db": -7.0, "nf_db": 7.0},
        {"name": "if_amp", "gain_db": 40.0, "nf_db": 4.0},
    ]
    lossless = evaluate_case(arch(module(), feed_loss_db=0.0, rx_stages=receiver), RADAR)
    lossy = evaluate_case(arch(module(), feed_loss_db=10.0, rx_stages=receiver), RADAR)
    assert lossless["snr_single_pulse_db"] - lossy["snr_single_pulse_db"] == pytest.approx(10.0)


def test_feed_behind_amplifiers_needs_a_receive_chain():
    """Without a gain ahead of the feed its loss would silently vanish."""
    with pytest.raises(ValueError, match="rx_stages"):
        arch(feed_behind_amplifiers=True)


def test_comms_eirp_is_not_reduced_by_a_feed_ahead_of_the_power_amplifier():
    lossless = evaluate_case(arch(module(), feed_loss_db=0.0), COMMS)
    lossy = evaluate_case(arch(module(), feed_loss_db=3.0), COMMS)
    assert lossy["eirp_dbw"] == pytest.approx(lossless["eirp_dbw"])
    assert lossless["snr_rx_db"] - lossy["snr_rx_db"] == pytest.approx(friis_nf_db(3.0) - 3.0)

    passive = evaluate_case(arch(feed_loss_db=3.0), COMMS)
    assert lossless["eirp_dbw"] - passive["eirp_dbw"] == pytest.approx(3.0)


def test_flat_round_trip_does_not_count_the_feed_twice():
    original = arch(module(), feed_loss_db=3.0)
    rebuilt = Architecture.from_flat(original.model_dump_flat())
    first, second = evaluate_case(original, RADAR), evaluate_case(rebuilt, RADAR)
    assert second["snr_single_pulse_db"] == pytest.approx(first["snr_single_pulse_db"])
    assert second["cascade_gain_db"] == pytest.approx(22.0)
