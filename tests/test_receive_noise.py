"""Receive gain and noise figure: one reference plane, one count of everything.

The radar equation takes antenna gain and system noise figure separately, so
each loss and each combining gain has to land in exactly one of them. These
tests hold the helpers to that, against hand formulas, the full radar model and
a voltage simulation that shares no code with the package.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from phased_array_systems.architecture import Architecture, ArrayConfig, RFChainConfig
from phased_array_systems.evaluate import evaluate_case
from phased_array_systems.models.antenna.taper import (
    compute_taper_efficiency,
    generate_taper_weights,
)
from phased_array_systems.models.radar.detection import compute_snr_for_pd
from phased_array_systems.models.radar.equation import RadarModel, compute_detection_range
from phased_array_systems.models.rf import (
    array_equivalent_channel,
    friis_noise_figure,
    system_noise_temperature,
)
from phased_array_systems.scenarios import RadarDetectionScenario

DOCS = Path(__file__).resolve().parent.parent / "docs"


def db(x: float) -> float:
    return 10.0 * math.log10(x)


def lin(x_db: float) -> float:
    return 10.0 ** (x_db / 10.0)


class TestSystemNoiseTemperature:
    """Everything is referred to the antenna terminals."""

    def test_hand_value(self):
        # 50 K antenna, 3 dB line at 290 K, 3 dB receiver:
        # 50 + (1.9953 - 1)*290 + 1.9953*288.63 = 914.5 K
        result = system_noise_temperature(50.0, 3.0, 3.0)
        assert result["system_temp_k"] == pytest.approx(914.5, abs=0.1)

    @pytest.mark.parametrize("antenna_temp_k", [20.0, 290.0, 600.0])
    @pytest.mark.parametrize("line_loss_db", [0.0, 0.5, 3.0])
    def test_contributions_sum_to_the_total(self, antenna_temp_k, line_loss_db):
        r = system_noise_temperature(antenna_temp_k, 2.0, line_loss_db, line_temp_k=310.0)
        assert r["system_temp_k"] == pytest.approx(
            r["antenna_contribution_k"] + r["line_contribution_k"] + r["receiver_contribution_k"]
        )
        assert r["antenna_contribution_k"] == antenna_temp_k

    @pytest.mark.parametrize("antenna_temp_k", [20.0, 290.0, 600.0])
    def test_noise_figure_is_the_friis_cascade_of_line_and_receiver(self, antenna_temp_k):
        """A line at 290 K has a noise figure equal to its loss, so the
        cascade is loss + receiver NF, whatever the antenna sees."""
        r = system_noise_temperature(antenna_temp_k, 2.0, 1.5)
        friis = friis_noise_figure([(-1.5, 1.5), (0.0, 2.0)])["total_nf_db"]
        assert r["system_nf_db"] == pytest.approx(friis)
        assert r["system_nf_db"] == pytest.approx(3.5)

    def test_snr_matches_the_receiver_plane(self):
        """Signal over noise cannot depend on where it is evaluated."""
        t_ant, nf_db, loss_db = 60.0, 1.0, 2.0
        loss = lin(loss_db)
        t_rx_plane = t_ant / loss + (1 - 1 / loss) * 290.0 + 290.0 * (lin(nf_db) - 1)
        at_antenna = system_noise_temperature(t_ant, nf_db, loss_db)["system_temp_k"]
        assert 1.0 / at_antenna == pytest.approx((1.0 / loss) / t_rx_plane)


class TestDetectionRangeHelper:
    """The standalone helper uses the noise convention RadarModel uses."""

    @pytest.mark.parametrize(
        ("antenna_temp_k", "nf_db"), [(290.0, 4.0), (100.0, 3.0), (60.0, 1.0), (600.0, 5.0)]
    )
    def test_agrees_with_radar_model(self, antenna_temp_k, nf_db):
        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16),
            rf=RFChainConfig(
                tx_power_w_per_elem=10.0,
                noise_figure_db=nf_db,
                feed_loss_db=1.0,
                system_loss_db=2.0,
            ),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=20e3,
            target_rcs_dbsm=0.0,
            rx_noise_temp_k=antenna_temp_k,
        )
        m = RadarModel().evaluate(arch, scenario, {"g_peak_db": 29.0})
        helper = compute_detection_range(
            peak_power_w=2560.0,
            g_ant_db=29.0,
            freq_hz=10e9,
            rcs_dbsm=0.0,
            noise_temp_k=antenna_temp_k,
            bandwidth_hz=1e6,
            noise_figure_db=nf_db,
            system_loss_db=3.0,
            snr_required_db=m["snr_required_db"],
        )
        assert helper == pytest.approx(m["detection_range_m"], rel=1e-9)

    def test_documented_example(self):
        """docs/user-guide/radar-detection.md quotes 10.3 km."""
        range_m = compute_detection_range(
            peak_power_w=1000.0,
            g_ant_db=35.0,
            freq_hz=10e9,
            rcs_dbsm=0.0,
            noise_temp_k=290.0,
            bandwidth_hz=1e6,
            noise_figure_db=4.0,
            system_loss_db=3.0,
            snr_required_db=13.0,
        )
        assert range_m / 1e3 == pytest.approx(10.3, abs=0.05)


@pytest.mark.parametrize(("antenna_temp_k", "cost_db"), [(60.0, 4.12), (290.0, 2.0)])
def test_loss_ahead_of_the_lna_as_the_first_stage(antenna_temp_k, cost_db):
    """The loss attenuates and radiates: T_ant + (L-1) 290 + L T_rx. The docs
    quote both costs, and the 2 dB that system_loss_db charges at any
    temperature."""
    lna = {"name": "lna", "gain_db": 25.0, "nf_db": 1.0}
    pad = {"name": "circulator", "gain_db": -2.0, "nf_db": 2.0}
    scenario = RadarDetectionScenario(
        freq_hz=10e9,
        bandwidth_hz=1e6,
        range_m=50e3,
        target_rcs_dbsm=0.0,
        rx_noise_temp_k=antenna_temp_k,
    )

    def snr(stages, system_loss_db=0.0):
        rf = RFChainConfig(
            tx_power_w_per_elem=10.0,
            feed_loss_db=0.0,
            system_loss_db=system_loss_db,
            rx_stages=stages,
        )
        arch = Architecture(array=ArrayConfig(nx=16, ny=16), rf=rf)
        return evaluate_case(arch, scenario)["snr_single_pulse_db"]

    by_hand = db(
        system_noise_temperature(antenna_temp_k, 1.0, 2.0)["system_temp_k"]
        / system_noise_temperature(antenna_temp_k, 1.0)["system_temp_k"]
    )
    cost = snr([lna]) - snr([pad, lna])
    assert cost == pytest.approx(by_hand)
    assert cost == pytest.approx(cost_db, abs=0.01)
    assert snr([lna]) - snr([lna], system_loss_db=2.0) == pytest.approx(2.0)


class TestStageNoiseFigureGuard:
    """A stage cannot remove noise. A negative figure means the combining gain
    of the array was folded in, and the antenna gain already carries it."""

    @pytest.mark.parametrize("field", ["rx_stages", "tx_stages"])
    @pytest.mark.parametrize("nf_db", [-22.0, -0.01, float("nan"), "-3"])
    def test_rejects_negative(self, field, nf_db):
        stage = {"name": "array", "gain_db": 49.0, "nf_db": nf_db}
        with pytest.raises(ValidationError, match=f"{field}.*array.*nf_db"):
            RFChainConfig(tx_power_w_per_elem=1.0, **{field: [stage]})

    @pytest.mark.parametrize("field", ["rx_stages", "tx_stages"])
    @pytest.mark.parametrize("nf_db", [0, 0.0, 3.0, "3.0"])
    def test_accepts_physical(self, field, nf_db):
        stage = {"name": "lna", "gain_db": 25.0, "nf_db": nf_db}
        rf = RFChainConfig(tx_power_w_per_elem=1.0, **{field: [stage]})
        assert getattr(rf, field) == [stage]

    def test_names_the_offending_stage_when_unnamed(self):
        stages = [{"gain_db": 25.0, "nf_db": 3.0}, {"gain_db": -3.0, "nf_db": -3.0}]
        with pytest.raises(ValidationError, match="stage 1"):
            RFChainConfig(tx_power_w_per_elem=1.0, rx_stages=stages)


def snr_gain_direct(g, f) -> float:
    """Output SNR over one element's input SNR, from signal and noise power."""
    g, f = np.asarray(g, float), np.asarray(f, float)
    return float(np.sqrt(g).sum() ** 2 / (g * f).sum())


def snr_gain_from_average(ch: dict[str, float]) -> float:
    """The pairing the package uses: tapered gain with the averaged channel."""
    return ch["n_channels"] * ch["taper_efficiency"] / lin(ch["channel_nf_avg_db"])


def snr_gain_from_equivalent(ch: dict[str, float]) -> float:
    """The other pairing: uniform gain with the equivalent channel."""
    return ch["n_channels"] / lin(ch["channel_nf_eq_db"])


class TestArrayEquivalentChannel:
    def test_identical_channels_return_the_channel(self):
        ch = array_equivalent_channel([25.0] * 256, [3.0] * 256)
        assert ch["n_channels"] == 256
        assert ch["array_gain_db"] == pytest.approx(25.0 + db(256))
        assert ch["array_nf_db"] == pytest.approx(3.0 - db(256))
        for kind in ("eq", "avg"):
            assert ch[f"channel_gain_{kind}_db"] == pytest.approx(25.0)
            assert ch[f"channel_nf_{kind}_db"] == pytest.approx(3.0)
        assert ch["taper_efficiency"] == pytest.approx(1.0)
        assert ch["taper_loss_db"] == pytest.approx(0.0, abs=1e-12)

    def test_single_channel(self):
        ch = array_equivalent_channel([20.0], [2.0])
        assert ch["array_gain_db"] == pytest.approx(20.0)
        assert ch["array_nf_db"] == pytest.approx(2.0)

    # Four channels, weights (0.5, 1, 1, 0.5), noise factor 2, 30 dB LNA.
    # By hand: (sum w)^2 / (f sum w^2) = 9 / 5 = 1.8 with the pads after the
    # LNA, and (sum w)^2 / (f M) = 9 / 8 = 1.125 with them ahead of it.
    LOSS = 1.0 / np.array([0.5, 1.0, 1.0, 0.5]) ** 2
    G_LNA = 1000.0

    @pytest.mark.parametrize(
        ("noise_factor", "expected", "tol"),
        [(2.0 + (LOSS - 1.0) / G_LNA, 1.8, 1e-3), (2.0 * LOSS, 1.125, 1e-12)],
        ids=["pads-after-lna", "pads-before-lna"],
    )
    def test_attenuator_placement(self, noise_factor, expected, tol):
        g = self.G_LNA / self.LOSS
        ch = array_equivalent_channel(10 * np.log10(g), 10 * np.log10(noise_factor))
        assert ch["taper_efficiency"] == pytest.approx(0.9)
        assert snr_gain_from_average(ch) == pytest.approx(expected, rel=tol)
        assert snr_gain_from_equivalent(ch) == pytest.approx(expected, rel=tol)

    def test_half_the_paths_with_zero_weight(self):
        """50 live channels of noise factor 2 give 50/2, however many have no weight."""
        ch = array_equivalent_channel([20.0] * 50 + [-math.inf] * 50, [db(2.0)] * 100)
        assert ch["taper_efficiency"] == pytest.approx(0.5)
        assert snr_gain_from_average(ch) == pytest.approx(25.0)
        assert snr_gain_from_equivalent(ch) == pytest.approx(25.0)

    def test_a_channel_ending_in_a_load_adds_the_noise_of_the_load(self):
        """50 lossless paths and 50 loads at 290 K put 100 equal noise powers
        into the combiner: 50^2 / 100 = 25. With zero weight instead, 50."""
        pads = array_equivalent_channel([0.0] * 50 + [-80.0] * 50, [0.0] * 50 + [80.0] * 50)
        assert snr_gain_from_average(pads) == pytest.approx(25.0, rel=1e-3)
        none = array_equivalent_channel([0.0] * 50 + [-math.inf] * 50, [0.0] * 100)
        assert snr_gain_from_average(none) == pytest.approx(50.0)

    @pytest.mark.parametrize("antenna_temp_k", [20.0, 60.0, 290.0, 600.0])
    def test_pairings_at_other_antenna_temperatures(self, antenna_temp_k):
        """Channel m puts g_m (T_ant + 290 (f_m - 1)) into the combiner. The
        average channel gives that SNR at any antenna temperature, the
        equivalent channel only at 290 K."""
        w = np.outer(*[generate_taper_weights("taylor", 16, -30.0)] * 2).ravel()
        g, f = 100.0 * w**2, np.full(w.size, lin(3.0))
        noise = (g * (antenna_temp_k + 290.0 * (f - 1))).sum()
        direct = np.sqrt(g).sum() ** 2 / noise

        ch = array_equivalent_channel(10 * np.log10(g), 10 * np.log10(f))
        t_avg = antenna_temp_k + 290.0 * (lin(ch["channel_nf_avg_db"]) - 1)
        t_eq = antenna_temp_k + 290.0 * (lin(ch["channel_nf_eq_db"]) - 1)
        assert w.size * ch["taper_efficiency"] / t_avg == pytest.approx(direct)
        error_db = db(w.size / t_eq / direct)
        quoted = {60.0: -0.72, 290.0: 0.0}  # docs/theory/receive-gain-noise.md
        if antenna_temp_k in quoted:
            assert error_db == pytest.approx(quoted[antenna_temp_k], abs=0.005)
        else:
            assert abs(error_db) > 0.4

    def test_random_arrays_through_a_receiver_and_adc(self):
        """Both pairings give the SNR computed from signal and noise powers,
        with the receiver and ADC cascaded behind the channel."""
        rng = np.random.default_rng(3)
        for _ in range(200):
            m = int(rng.integers(2, 200))
            g_db, f_db = rng.uniform(0, 30, m), rng.uniform(0, 8, m)
            rx, adc = (rng.uniform(0, 30), rng.uniform(0, 13)), (0.0, rng.uniform(0, 30))
            g, f = 10 ** (g_db / 10), 10 ** (f_db / 10)
            noise = ((g * f).sum() / m + lin(rx[1]) - 1) * lin(rx[0]) + lin(adc[1]) - 1
            direct = np.sqrt(g).sum() ** 2 / m * lin(rx[0]) / noise

            ch = array_equivalent_channel(g_db, f_db)
            eta = ch["taper_efficiency"]
            assert eta == pytest.approx(compute_taper_efficiency(np.sqrt(g)))
            assert ch["taper_loss_db"] == pytest.approx(-db(eta))
            for kind, gain in (("avg", m * eta), ("eq", m)):
                first = (ch[f"channel_gain_{kind}_db"], ch[f"channel_nf_{kind}_db"])
                f_sys = lin(friis_noise_figure([first, rx, adc])["total_nf_db"])
                assert gain / f_sys == pytest.approx(direct)

    def test_two_stage_network_gain(self):
        """Holzman Eq. 9: LNA gain g, attenuators La, 2:1 combiners, line losses
        Lb and a final combiner with power split c, written pair by pair."""
        rng = np.random.default_rng(9)
        m, g = 16, 100.0
        loss_a, loss_b = 10 ** rng.uniform(0, 0.8, m), 10 ** rng.uniform(0, 0.2, m // 2)
        c = rng.uniform(0.2, 1.0, m // 2)
        c /= c.sum()
        pairs = 1 / np.sqrt(loss_a[::2]) + 1 / np.sqrt(loss_a[1::2])
        g_array = (np.sqrt(g * c / (2 * loss_b)) * pairs).sum() ** 2

        # The same paths as channel gains relative to a uniform m:1 combiner
        g_m = g * np.repeat(c / loss_b, 2) / 2 * m / loss_a
        ch = array_equivalent_channel(10 * np.log10(g_m), [3.0] * m)
        assert ch["array_gain_db"] == pytest.approx(db(g_array))
        assert ch["channel_gain_eq_db"] == pytest.approx(db(g_array / m))

    def test_matches_simulated_voltages(self):
        """Two-stage network: LNA, attenuator, 2:1 combiner, lossy line, unequal
        combiner, receiver, ADC. The prediction flattens it to channel gains and
        noise figures; the SNR is measured from voltages run through the network."""
        rng = np.random.default_rng(2026)
        m, n = 16, 200_000
        g, f, frx, grx, fadc = 100.0, 2.0, 6.0, 100.0, 400.0
        loss_a, loss_b = 10 ** rng.uniform(0, 0.8, m), 10 ** rng.uniform(0, 0.2, m // 2)
        c = np.cos(np.linspace(-1.2, 1.2, m // 2)) ** 2
        c /= c.sum()

        # Flattened: each path's gain relative to a uniform m:1 combiner, and its
        # noise factor with both losses at 290 K.
        lb = np.repeat(loss_b, 2)
        g_m = g * np.repeat(c, 2) / 2 * m / (loss_a * lb)
        f_m = f + (loss_a - 1) / g + (lb - 1) * loss_a / g
        ch = array_equivalent_channel(10 * np.log10(g_m), 10 * np.log10(f_m))
        chain = [
            (ch["channel_gain_avg_db"], ch["channel_nf_avg_db"]),
            (db(grx), db(frx)),
            (0.0, db(fadc)),
        ]
        f_sys = lin(friis_noise_figure(chain)["total_nf_db"])
        predicted = m * ch["taper_efficiency"] / f_sys

        def noise(*shape):
            return (rng.normal(size=shape) + 1j * rng.normal(size=shape)) / math.sqrt(2)

        def network(v, on):
            v = math.sqrt(g) * (v + on * math.sqrt(f - 1) * noise(*v.shape))
            v = v / np.sqrt(loss_a)[:, None] + on * np.sqrt(1 - 1 / loss_a)[:, None] * noise(
                *v.shape
            )
            u = (v[::2] + v[1::2]) / math.sqrt(2)
            u = u / np.sqrt(loss_b)[:, None] + on * np.sqrt(1 - 1 / loss_b)[:, None] * noise(
                *u.shape
            )
            y = (np.sqrt(c)[:, None] * u).sum(0)
            y = math.sqrt(grx) * (y + on * math.sqrt(frx - 1) * noise(*y.shape))
            return y + on * math.sqrt(fadc - 1) * noise(*y.shape)

        signal = float(np.abs(network(np.ones((m, 1)), 0)[0]) ** 2)
        measured = signal / float(np.mean(np.abs(network(noise(m, n), 1)) ** 2))
        assert ch["taper_efficiency"] < 0.9  # the case has a taper to get wrong
        assert predicted == pytest.approx(measured, rel=0.01)

    @pytest.mark.parametrize(
        ("gains", "nfs", "message"),
        [
            ([], [], "at least one"),
            ([20.0, 20.0], [3.0], "same length"),
            ([20.0], [-0.1], "noise_figures_db"),
            ([20.0], [math.inf], "noise_figures_db"),
            ([math.nan], [3.0], "gains_db"),
            ([math.inf], [3.0], "gains_db"),
            ([-math.inf, -math.inf], [3.0, 3.0], "zero gain"),
            ([[20.0, 20.0]], [[3.0, 3.0]], "one-dimensional"),
        ],
    )
    def test_rejects_bad_input(self, gains, nfs, message):
        with pytest.raises(ValueError, match=message):
            array_equivalent_channel(gains, nfs)


def test_required_snr_table_in_the_radar_equation_page():
    """docs/theory/radar-equation.md tabulates required SNR; hold it to the model."""
    text = (DOCS / "theory" / "radar-equation.md").read_text()
    rows = re.findall(r"^\| (0\.\d+) \| ([\d.]+) dB \| ([\d.]+) dB \|$", text, re.M)
    assert [float(r[0]) for r in rows] == [0.5, 0.9, 0.99]
    for pd, at_1e6, at_1e9 in rows:
        for pfa, quoted in ((1e-6, at_1e6), (1e-9, at_1e9)):
            exact = compute_snr_for_pd(
                pd=float(pd), pfa=pfa, swerling=0, n_pulses=1, integration="noncoherent"
            )
            assert float(quoted) == pytest.approx(exact, abs=0.06)
