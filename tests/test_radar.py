"""Tests for radar detection models."""

import json
import math

import pytest
from pydantic import ValidationError

from phased_array_systems.architecture import Architecture, ArrayConfig, RFChainConfig
from phased_array_systems.constants import C as C_LIGHT
from phased_array_systems.evaluate import evaluate_case
from phased_array_systems.models.radar import (
    RadarModel,
    albersheim_snr,
    atmospheric_attenuation_db_per_km,
    atmospheric_loss_db,
    ca_cfar_threshold_factor,
    cfar_loss_db,
    coherent_integration_gain,
    compute_detection_threshold,
    compute_pd_from_snr,
    compute_resolution_cell_area,
    compute_scnr,
    compute_scr,
    compute_snr_for_pd,
    go_cfar_threshold_factor,
    ground_clutter_rcs,
    ground_clutter_sigma0,
    noncoherent_integration_gain,
    os_cfar_threshold_factor,
    radar_horizon_km,
    rain_attenuation_db,
    rain_attenuation_rate,
    rain_clutter_rcs,
    sea_clutter_rcs,
    sea_clutter_sigma0,
)
from phased_array_systems.models.radar.integration import binary_integration_gain, integration_loss
from phased_array_systems.models.radar.mti import (
    MAX_VALIDATED_N_PULSE,
    MTI_IMPROVEMENT_FLOOR_DB,
    mti_improvement_factor,
)
from phased_array_systems.scenarios import RadarDetectionScenario


def _reject_json_constant(name):
    """json.loads calls this for Infinity/-Infinity/NaN, which strict JSON has no
    literal for. Raising here is what makes the round-trip test meaningful."""
    raise AssertionError(f"metrics contain the non-JSON constant {name}")


class TestDetectionThreshold:
    """Tests for detection threshold calculation."""

    def test_threshold_increases_with_lower_pfa(self):
        """Higher threshold needed for lower Pfa."""
        thresh_high_pfa = compute_detection_threshold(1e-3)
        thresh_low_pfa = compute_detection_threshold(1e-9)
        assert thresh_low_pfa > thresh_high_pfa

    def test_threshold_invalid_pfa(self):
        """Test invalid Pfa raises error."""
        with pytest.raises(ValueError):
            compute_detection_threshold(0)
        with pytest.raises(ValueError):
            compute_detection_threshold(1)
        with pytest.raises(ValueError):
            compute_detection_threshold(-0.1)

    def test_threshold_positive(self):
        """Threshold should always be positive."""
        for pfa in [1e-3, 1e-6, 1e-9]:
            threshold = compute_detection_threshold(pfa)
            assert threshold > 0


class TestAlbersheimSNR:
    """Tests for Albersheim's equation."""

    def test_typical_values(self):
        """Test Albersheim for typical Pd/Pfa."""
        snr = albersheim_snr(pd=0.9, pfa=1e-6, n_pulses=1)
        # Should be around 13-14 dB for single pulse
        assert 12 < snr < 16

    def test_snr_increases_with_pd(self):
        """Higher Pd requires higher SNR."""
        snr_90 = albersheim_snr(pd=0.9, pfa=1e-6)
        snr_99 = albersheim_snr(pd=0.99, pfa=1e-6)
        assert snr_99 > snr_90

    def test_snr_increases_with_lower_pfa(self):
        """Lower Pfa requires higher SNR."""
        snr_high_pfa = albersheim_snr(pd=0.9, pfa=1e-3)
        snr_low_pfa = albersheim_snr(pd=0.9, pfa=1e-9)
        assert snr_low_pfa > snr_high_pfa

    def test_snr_decreases_with_pulses(self):
        """More pulses reduce required SNR."""
        snr_1 = albersheim_snr(pd=0.9, pfa=1e-6, n_pulses=1)
        snr_10 = albersheim_snr(pd=0.9, pfa=1e-6, n_pulses=10)
        assert snr_10 < snr_1

    def test_invalid_pd_raises(self):
        """Test invalid Pd raises error."""
        with pytest.raises(ValueError):
            albersheim_snr(pd=0.05, pfa=1e-6)  # Too low
        with pytest.raises(ValueError):
            albersheim_snr(pd=1.0, pfa=1e-6)  # Too high


class TestPdFromSNR:
    """Tests for Pd calculation from SNR."""

    def test_pd_increases_with_snr(self):
        """Pd increases with higher SNR."""
        pd_low = compute_pd_from_snr(5.0, pfa=1e-6)
        pd_high = compute_pd_from_snr(20.0, pfa=1e-6)
        assert pd_high > pd_low

    def test_pd_in_valid_range(self):
        """Pd should be between 0 and 1."""
        for snr in [-10, 0, 10, 20, 30]:
            pd = compute_pd_from_snr(snr, pfa=1e-6)
            assert 0 <= pd <= 1

    def test_high_snr_gives_high_pd(self):
        """Very high SNR should give Pd close to 1."""
        pd = compute_pd_from_snr(30.0, pfa=1e-6)
        assert pd > 0.99

    def test_very_low_snr_gives_low_pd(self):
        """Very low SNR should give low Pd."""
        pd = compute_pd_from_snr(-10.0, pfa=1e-6)
        assert pd < 0.5


class TestDetectionStatisticsExact:
    """Reference-value tests for the exact detection statistics."""

    def test_sw0_single_pulse_reference(self):
        """Pd=0.9 at Pfa=1e-6 requires ~13.14 dB single pulse (Marcum Q)."""
        snr = compute_snr_for_pd(pd=0.9, pfa=1e-6, swerling=0, n_pulses=1)
        assert snr == pytest.approx(13.18, abs=0.15)

    def test_sw0_matches_ncx2(self):
        """Swerling 0 must equal the noncentral chi-square survival function."""
        from scipy import special, stats

        snr_db, pfa, n = 10.0, 1e-6, 4
        snr = 10 ** (snr_db / 10)
        threshold = special.gammaincinv(n, 1 - pfa)
        expected = stats.ncx2.sf(2 * threshold, 2 * n, 2 * n * snr)
        got = compute_pd_from_snr(snr_db, pfa, swerling=0, n_pulses=n)
        assert got == pytest.approx(expected, rel=1e-9)

    def test_swerling1_single_pulse_closed_form(self):
        """Swerling 1, n=1: Pd = Pfa^(1/(1+SNR))."""
        pfa = 1e-6
        for snr_db in [10.0, 15.0, 20.0]:
            snr = 10 ** (snr_db / 10)
            expected = pfa ** (1 / (1 + snr))
            got = compute_pd_from_snr(snr_db, pfa, swerling=1, n_pulses=1)
            assert got == pytest.approx(expected, abs=1e-6)

    def test_swerling2_gamma_closed_form(self):
        """Swerling 2 integral must match the gamma closed form for n>1."""
        from scipy import special

        snr_db, pfa, n = 5.0, 1e-6, 10
        snr = 10 ** (snr_db / 10)
        threshold = special.gammaincinv(n, 1 - pfa)
        expected = special.gammaincc(n, threshold / (1 + snr))
        got = compute_pd_from_snr(snr_db, pfa, swerling=2, n_pulses=n)
        assert got == pytest.approx(expected, rel=1e-6)

    def test_fluctuating_targets_worse_at_high_pd(self):
        """At high Pd, Swerling 1 targets detect worse than steady targets."""
        pd_sw0 = compute_pd_from_snr(13.2, 1e-6, swerling=0)
        pd_sw1 = compute_pd_from_snr(13.2, 1e-6, swerling=1)
        assert pd_sw0 > 0.89
        assert pd_sw1 < pd_sw0

    def test_noncoherent_pd_improves_with_pulses(self):
        """Fixed per-pulse SNR: more noncoherent pulses raise Pd."""
        pds = [
            compute_pd_from_snr(8.0, 1e-6, swerling=0, n_pulses=n, integration="noncoherent")
            for n in [1, 4, 16]
        ]
        assert pds[0] < pds[1] < pds[2]


class TestSNRForPd:
    """Tests for required SNR calculation."""

    def test_round_trip_consistency(self):
        """compute_snr_for_pd should invert compute_pd_from_snr."""
        target_pd = 0.9
        snr = compute_snr_for_pd(pd=target_pd, pfa=1e-6)
        pd_check = compute_pd_from_snr(snr, pfa=1e-6)
        assert pd_check == pytest.approx(target_pd, rel=0.1)

    def test_snr_increases_with_pd(self):
        """Higher Pd requires higher SNR."""
        snr_50 = compute_snr_for_pd(pd=0.5, pfa=1e-6)
        snr_90 = compute_snr_for_pd(pd=0.9, pfa=1e-6)
        assert snr_90 > snr_50


class TestIntegrationGain:
    """Tests for integration gain calculations."""

    def test_coherent_single_pulse(self):
        """Single pulse has 0 dB gain."""
        gain = coherent_integration_gain(1)
        assert gain == 0.0

    def test_coherent_gain_formula(self):
        """Coherent gain is 10*log10(n)."""
        gain_10 = coherent_integration_gain(10)
        assert gain_10 == pytest.approx(10.0)

        gain_100 = coherent_integration_gain(100)
        assert gain_100 == pytest.approx(20.0)

    def test_noncoherent_less_than_coherent(self):
        """Non-coherent gain is less than coherent."""
        n = 16
        coh = coherent_integration_gain(n)
        noncoh = noncoherent_integration_gain(n)
        assert noncoh < coh

    def test_noncoherent_positive(self):
        """Non-coherent gain is still positive."""
        gain = noncoherent_integration_gain(10)
        assert gain > 0

    def test_integration_loss_coherent_zero(self):
        """Coherent integration has no loss."""
        loss = integration_loss(10, "coherent")
        assert loss == 0.0

    def test_integration_loss_noncoherent_positive(self):
        """Non-coherent integration has positive loss."""
        loss = integration_loss(10, "noncoherent")
        assert loss > 0

    def test_invalid_n_pulses(self):
        """Invalid n_pulses raises error."""
        with pytest.raises(ValueError):
            coherent_integration_gain(0)
        with pytest.raises(ValueError):
            noncoherent_integration_gain(0)

    def test_binary_integration(self):
        """Test M-of-N binary integration."""
        gain = binary_integration_gain(10, 5)
        assert gain > 0
        assert gain < coherent_integration_gain(10)


class TestRadarModel:
    """Tests for the RadarModel class."""

    @pytest.fixture
    def sample_architecture(self):
        """Create sample architecture for tests."""
        return Architecture(
            array=ArrayConfig(nx=16, ny=16),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3),
        )

    @pytest.fixture
    def sample_scenario(self):
        """Create sample radar scenario."""
        return RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,  # 1 m^2
            pfa=1e-6,
            pd_required=0.9,
            n_pulses=10,
            integration_type="noncoherent",
        )

    def test_model_creation(self):
        """Test model can be created."""
        model = RadarModel()
        assert model.name == "radar"

    def test_basic_evaluation(self, sample_architecture, sample_scenario):
        """Test basic radar evaluation returns expected metrics."""
        model = RadarModel()
        metrics = model.evaluate(sample_architecture, sample_scenario, {})

        # Check all expected metrics are present
        assert "snr_single_pulse_db" in metrics
        assert "snr_integrated_db" in metrics
        assert "snr_required_db" in metrics
        assert "snr_margin_db" in metrics
        assert "pd_achieved" in metrics
        assert "detection_range_m" in metrics
        assert "peak_power_w" in metrics
        assert "g_ant_db" in metrics

    def test_integration_gain_applied(self, sample_architecture, sample_scenario):
        """Test that integration gain is applied to SNR."""
        model = RadarModel()
        metrics = model.evaluate(sample_architecture, sample_scenario, {})

        # Integrated SNR should be higher than single pulse
        assert metrics["snr_integrated_db"] > metrics["snr_single_pulse_db"]

        # Integration gain should be positive
        assert metrics["integration_gain_db"] > 0

    def test_peak_power_calculation(self, sample_architecture, sample_scenario):
        """Test peak power calculation."""
        model = RadarModel()
        metrics = model.evaluate(sample_architecture, sample_scenario, {})

        # 256 elements * 10W = 2560W
        assert metrics["peak_power_w"] == pytest.approx(2560.0)

    def test_snr_margin_consistency(self, sample_architecture, sample_scenario):
        """Test SNR margin is difference of integrated and required."""
        model = RadarModel()
        metrics = model.evaluate(sample_architecture, sample_scenario, {})

        expected_margin = metrics["snr_integrated_db"] - metrics["snr_required_db"]
        assert metrics["snr_margin_db"] == pytest.approx(expected_margin)

    def test_integration_not_double_counted(self, sample_architecture, sample_scenario):
        """Margin must equal single-pulse SNR minus the exact n-pulse requirement.

        Applying a separate empirical integration gain on top of a law that
        already embeds n-pulse statistics counts integration twice; this
        pins the consistent form.
        """
        model = RadarModel()
        metrics = model.evaluate(sample_architecture, sample_scenario, {})

        required_single = compute_snr_for_pd(
            pd=sample_scenario.pd_required,
            pfa=sample_scenario.pfa,
            swerling=sample_scenario.swerling,
            n_pulses=sample_scenario.n_pulses,
            integration="noncoherent",
        )
        expected_margin = metrics["snr_single_pulse_db"] - required_single
        assert metrics["snr_margin_db"] == pytest.approx(expected_margin, abs=1e-9)

    def test_swerling_1_reduces_margin(self, sample_architecture, sample_scenario):
        """A fluctuating target needs more SNR at Pd=0.9, so margin drops."""
        model = RadarModel()
        m0 = model.evaluate(sample_architecture, sample_scenario, {})
        sw1 = sample_scenario.model_copy(update={"swerling": 1})
        m1 = model.evaluate(sample_architecture, sw1, {})

        # Required SNR rises for Swerling 1 at Pd=0.9, so margin drops.
        # (pd_achieved itself can cross over at very low SNR, where
        # fluctuation helps -- the classic Swerling-curve crossover.)
        assert m1["snr_margin_db"] < m0["snr_margin_db"]
        assert m1["swerling"] == 1

    def test_detection_range_positive(self, sample_architecture, sample_scenario):
        """Test detection range is positive."""
        model = RadarModel()
        metrics = model.evaluate(sample_architecture, sample_scenario, {})

        assert metrics["detection_range_m"] > 0

    def test_coherent_integration(self, sample_architecture):
        """Test coherent integration gives higher gain."""
        scenario_coh = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
            integration_type="coherent",
        )
        scenario_noncoh = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
            integration_type="noncoherent",
        )

        model = RadarModel()
        metrics_coh = model.evaluate(sample_architecture, scenario_coh, {})
        metrics_noncoh = model.evaluate(sample_architecture, scenario_noncoh, {})

        assert metrics_coh["integration_gain_db"] > metrics_noncoh["integration_gain_db"]

    def test_with_antenna_context(self, sample_architecture, sample_scenario):
        """Test that antenna gain from context is used."""
        model = RadarModel()

        # Without context - uses approximate gain
        metrics_no_ctx = model.evaluate(sample_architecture, sample_scenario, {})

        # With context - uses provided gain
        context = {"g_peak_db": 30.0}
        metrics_with_ctx = model.evaluate(sample_architecture, sample_scenario, context)

        # SNR should differ due to different gain
        assert metrics_with_ctx["g_ant_db"] == 30.0
        assert metrics_with_ctx["snr_single_pulse_db"] != metrics_no_ctx["snr_single_pulse_db"]


class TestRadarScenario:
    """Tests for RadarDetectionScenario."""

    def test_wavelength_property(self):
        """Test wavelength calculation."""
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=100e3,
            target_rcs_dbsm=0.0,
        )
        # c / 10e9 ≈ 0.03m
        assert scenario.wavelength_m == pytest.approx(0.03, rel=1e-3)

    def test_rcs_m2_property(self):
        """Test RCS conversion to m^2."""
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=100e3,
            target_rcs_dbsm=10.0,  # 10 dBsm = 10 m^2
        )
        assert scenario.target_rcs_m2 == pytest.approx(10.0)

    def test_default_values(self):
        """Test default scenario values."""
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=100e3,
            target_rcs_dbsm=0.0,
        )
        assert scenario.pfa == 1e-6
        assert scenario.pd_required == 0.9
        assert scenario.n_pulses == 1
        assert scenario.integration_type == "noncoherent"
        assert scenario.rx_noise_temp_k == 290.0


class TestFullEvaluation:
    """Test full evaluation pipeline with radar scenario."""

    def test_evaluate_case_radar(self):
        """Test evaluate_case with radar scenario."""
        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
        )

        metrics = evaluate_case(arch, scenario)

        # Should have radar metrics
        assert "snr_margin_db" in metrics
        assert "detection_range_m" in metrics

        # Should have antenna metrics
        assert "g_peak_db" in metrics

        # Should have SWaP-C metrics
        assert "cost_usd" in metrics
        assert "prime_power_w" in metrics

        # No meta.warning (radar is implemented)
        assert "meta.warning" not in metrics


class TestSeaClutter:
    """Tests for sea clutter models."""

    def test_sea_clutter_sigma0_increases_with_sea_state(self):
        """Higher sea state gives higher clutter."""
        sigma0_ss2 = sea_clutter_sigma0(2, 5.0, 10e9)
        sigma0_ss5 = sea_clutter_sigma0(5, 5.0, 10e9)
        assert sigma0_ss5 > sigma0_ss2

    def test_sea_clutter_sigma0_grazing_angle_dependence(self):
        """Sigma-0 increases with grazing angle."""
        sigma0_low = sea_clutter_sigma0(3, 1.0, 10e9)
        sigma0_high = sea_clutter_sigma0(3, 30.0, 10e9)
        assert sigma0_high > sigma0_low

    def test_sea_clutter_sigma0_polarization(self):
        """VV typically higher than HH at low grazing angles."""
        sigma0_hh = sea_clutter_sigma0(3, 2.0, 10e9, "HH")
        sigma0_vv = sea_clutter_sigma0(3, 2.0, 10e9, "VV")
        # VV should be higher at low grazing angles
        assert sigma0_vv > sigma0_hh

    def test_sea_clutter_rcs_includes_cell_area(self):
        """Clutter RCS scales with resolution cell area."""
        sea_clutter_sigma0(3, 5.0, 10e9)
        rcs_small = sea_clutter_rcs(3, 5.0, 10e9, 100.0)
        rcs_large = sea_clutter_rcs(3, 5.0, 10e9, 1000.0)
        # 10x larger cell should give ~10 dB more clutter
        assert rcs_large == pytest.approx(rcs_small + 10.0, abs=0.1)

    def test_sea_clutter_invalid_sea_state(self):
        """Invalid sea state raises error."""
        with pytest.raises(ValueError):
            sea_clutter_sigma0(-1, 5.0, 10e9)
        with pytest.raises(ValueError):
            sea_clutter_sigma0(7, 5.0, 10e9)

    def test_sea_clutter_invalid_grazing_angle(self):
        """Invalid grazing angle raises error."""
        with pytest.raises(ValueError):
            sea_clutter_sigma0(3, 0.0, 10e9)
        with pytest.raises(ValueError):
            sea_clutter_sigma0(3, 91.0, 10e9)


class TestGroundClutter:
    """Tests for ground clutter models."""

    def test_ground_clutter_terrain_differences(self):
        """Different terrains have different sigma-0."""
        sigma0_rural = ground_clutter_sigma0("rural", 10.0, 10e9)
        sigma0_urban = ground_clutter_sigma0("urban", 10.0, 10e9)
        sigma0_desert = ground_clutter_sigma0("desert", 10.0, 10e9)

        # Urban should be highest, desert lowest
        assert sigma0_urban > sigma0_rural
        assert sigma0_rural > sigma0_desert

    def test_ground_clutter_grazing_angle(self):
        """Sigma-0 increases with grazing angle."""
        sigma0_low = ground_clutter_sigma0("rural", 1.0, 10e9)
        sigma0_high = ground_clutter_sigma0("rural", 45.0, 10e9)
        assert sigma0_high > sigma0_low

    def test_ground_clutter_rcs_cell_scaling(self):
        """Ground clutter RCS scales with cell area."""
        rcs_100 = ground_clutter_rcs("rural", 10.0, 10e9, 100.0)
        rcs_1000 = ground_clutter_rcs("rural", 10.0, 10e9, 1000.0)
        assert rcs_1000 == pytest.approx(rcs_100 + 10.0, abs=0.1)


class TestRainClutter:
    """Tests for rain clutter models."""

    def test_rain_clutter_increases_with_rate(self):
        """Higher rain rate gives higher clutter."""
        rcs_light = rain_clutter_rcs(1.0, 10e9, 1e6)
        rcs_heavy = rain_clutter_rcs(25.0, 10e9, 1e6)
        assert rcs_heavy > rcs_light

    def test_rain_clutter_zero_rate(self):
        """Zero rain rate gives negligible clutter."""
        rcs = rain_clutter_rcs(0.0, 10e9, 1e6)
        assert rcs < -30  # Very low (returns -40 for zero rain)

    def test_rain_clutter_frequency_dependence(self):
        """Rain clutter increases with frequency."""
        rcs_10ghz = rain_clutter_rcs(10.0, 10e9, 1e6)
        rcs_35ghz = rain_clutter_rcs(10.0, 35e9, 1e6)
        assert rcs_35ghz > rcs_10ghz


class TestSCR:
    """Tests for signal-to-clutter ratio calculations."""

    def test_scr_basic(self):
        """SCR is target RCS minus clutter RCS."""
        scr = compute_scr(10.0, 5.0)
        assert scr == 5.0

    def test_scr_negative_when_clutter_dominates(self):
        """SCR is negative when clutter exceeds target."""
        scr = compute_scr(0.0, 10.0)
        assert scr == -10.0

    def test_scnr_lower_than_snr_and_scr(self):
        """SCNR should be lower than both SNR and SCR."""
        snr = 20.0
        scr = 15.0
        scnr = compute_scnr(snr, scr)
        assert scnr < snr
        assert scnr < scr

    def test_scnr_approaches_lower_value(self):
        """SCNR approaches whichever is lower."""
        # When SCR >> SNR, SCNR ≈ SNR
        scnr = compute_scnr(10.0, 100.0)
        assert scnr == pytest.approx(10.0, abs=0.5)

        # When SNR >> SCR, SCNR ≈ SCR
        scnr = compute_scnr(100.0, 10.0)
        assert scnr == pytest.approx(10.0, abs=0.5)


class TestResolutionCell:
    """Tests for resolution cell calculations."""

    def test_cell_area_calculation(self):
        """Test resolution cell area calculation."""
        area = compute_resolution_cell_area(
            range_m=100e3,  # 100 km
            range_resolution_m=150.0,  # 150 m
            azimuth_beamwidth_deg=2.0,  # 2 degrees
        )
        # Cross-range at 100 km with 2 deg beamwidth ≈ 3490 m
        # Area ≈ 150 * 3490 ≈ 523500 m^2
        assert 400000 < area < 600000


class TestAtmosphericPropagation:
    """Tests for atmospheric propagation models."""

    def test_atmos_atten_increases_with_frequency(self):
        """Atmospheric attenuation increases with frequency."""
        atten_3ghz = atmospheric_attenuation_db_per_km(3e9)
        atten_60ghz = atmospheric_attenuation_db_per_km(60e9)
        assert atten_60ghz > atten_3ghz

    def test_atmos_atten_low_at_low_freq(self):
        """Attenuation is very low below 1 GHz."""
        atten = atmospheric_attenuation_db_per_km(0.5e9)
        assert atten == 0.0

    def test_atmos_loss_two_way(self):
        """Atmospheric loss is two-way for radar."""
        rate = atmospheric_attenuation_db_per_km(10e9)
        loss = atmospheric_loss_db(10e9, 100e3)  # 100 km
        # Two-way loss should be approximately 2 * rate * range_km
        expected = 2 * rate * 100
        assert loss == pytest.approx(expected, rel=0.3)


class TestRainAttenuation:
    """Tests for rain attenuation models."""

    def test_rain_atten_increases_with_rate(self):
        """Rain attenuation increases with rain rate."""
        atten_light = rain_attenuation_rate(10e9, 1.0)
        atten_heavy = rain_attenuation_rate(10e9, 50.0)
        assert atten_heavy > atten_light

    def test_rain_atten_increases_with_frequency(self):
        """Rain attenuation increases with frequency."""
        atten_10ghz = rain_attenuation_rate(10e9, 10.0)
        atten_35ghz = rain_attenuation_rate(35e9, 10.0)
        assert atten_35ghz > atten_10ghz

    def test_rain_atten_zero_for_no_rain(self):
        """No rain means no attenuation."""
        atten = rain_attenuation_rate(10e9, 0.0)
        assert atten == 0.0

    def test_rain_loss_two_way(self):
        """Rain loss is computed two-way."""
        loss = rain_attenuation_db(10e9, 50e3, 10.0)
        assert loss > 0


class TestRadarHorizon:
    """Tests for radar horizon calculations."""

    def test_horizon_increases_with_height(self):
        """Higher antenna means longer horizon."""
        horizon_10m = radar_horizon_km(10.0)
        horizon_100m = radar_horizon_km(100.0)
        assert horizon_100m > horizon_10m

    def test_horizon_with_target_height(self):
        """Target height extends horizon."""
        horizon_surface = radar_horizon_km(30.0, 0.0)
        horizon_aircraft = radar_horizon_km(30.0, 10000.0)
        assert horizon_aircraft > horizon_surface

    def test_horizon_typical_values(self):
        """Test typical radar horizon values."""
        # 30m antenna should see ~20 km to surface target
        horizon = radar_horizon_km(30.0, 0.0)
        assert 15 < horizon < 30


class TestCFAR:
    """Tests for CFAR detection algorithms."""

    def test_ca_cfar_threshold_increases_with_lower_pfa(self):
        """Lower Pfa requires higher threshold factor."""
        alpha_high_pfa = ca_cfar_threshold_factor(16, 1e-3)
        alpha_low_pfa = ca_cfar_threshold_factor(16, 1e-9)
        assert alpha_low_pfa > alpha_high_pfa

    def test_ca_cfar_threshold_decreases_with_more_cells(self):
        """More reference cells means lower threshold factor needed."""
        alpha_8 = ca_cfar_threshold_factor(8, 1e-6)
        alpha_32 = ca_cfar_threshold_factor(32, 1e-6)
        assert alpha_32 < alpha_8

    def test_ca_cfar_invalid_params(self):
        """Invalid parameters raise errors."""
        with pytest.raises(ValueError):
            ca_cfar_threshold_factor(1, 1e-6)  # Need at least 2 cells
        with pytest.raises(ValueError):
            ca_cfar_threshold_factor(16, 0)  # Invalid Pfa
        with pytest.raises(ValueError):
            ca_cfar_threshold_factor(16, 1)  # Invalid Pfa

    def test_os_cfar_threshold(self):
        """OS-CFAR threshold calculation."""
        alpha = os_cfar_threshold_factor(16, 12, 1e-6)
        assert alpha > 0

    def test_go_cfar_threshold(self):
        """GO-CFAR threshold calculation."""
        alpha = go_cfar_threshold_factor(8, 1e-6)
        assert alpha > 0

    def test_cfar_loss_decreases_with_cells(self):
        """CFAR loss decreases with more reference cells."""
        loss_8 = cfar_loss_db("CA", 8)
        loss_32 = cfar_loss_db("CA", 32)
        assert loss_32 < loss_8

    def test_cfar_loss_positive(self):
        """CFAR always has some loss."""
        for cfar_type in ["CA", "OS", "GO", "SO"]:
            loss = cfar_loss_db(cfar_type, 16)
            assert loss > 0


class TestRadarModelWithClutter:
    """Tests for RadarModel with clutter and propagation."""

    @pytest.fixture
    def sample_architecture(self):
        """Create sample architecture for tests."""
        return Architecture(
            array=ArrayConfig(nx=16, ny=16),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3),
        )

    def test_sea_clutter_scenario(self, sample_architecture):
        """Test radar model with sea clutter."""
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=50e3,
            target_rcs_dbsm=10.0,
            clutter_type="sea",
            sea_state=4,
            grazing_angle_deg=5.0,
            n_pulses=16,
        )

        model = RadarModel()
        metrics = model.evaluate(sample_architecture, scenario, {"beamwidth_az_deg": 3.0})

        # Should have clutter metrics
        assert metrics["clutter_type"] == "sea"
        assert metrics["clutter_rcs_dbsm"] > -100  # Not default
        assert metrics["scr_db"] < 100  # Not default infinite
        assert "scnr_db" in metrics

    def test_ground_clutter_scenario(self, sample_architecture):
        """Test radar model with ground clutter."""
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=30e3,
            target_rcs_dbsm=5.0,
            clutter_type="ground",
            terrain_type="urban",
            grazing_angle_deg=10.0,
        )

        model = RadarModel()
        metrics = model.evaluate(sample_architecture, scenario, {})

        assert metrics["clutter_type"] == "ground"
        assert metrics["clutter_rcs_dbsm"] > -100

    def test_rain_clutter_scenario(self, sample_architecture):
        """Test radar model with rain clutter and attenuation."""
        scenario = RadarDetectionScenario(
            freq_hz=35e9,  # Ka-band
            bandwidth_hz=10e6,
            range_m=20e3,
            target_rcs_dbsm=10.0,
            clutter_type="rain",
            rain_rate_mm_hr=25.0,  # Heavy rain
        )

        model = RadarModel()
        metrics = model.evaluate(sample_architecture, scenario, {})

        assert metrics["clutter_type"] == "rain"
        assert metrics["rain_loss_db"] > 0

    def test_atmospheric_loss(self, sample_architecture):
        """Test atmospheric loss is included when enabled."""
        scenario_no_atmos = RadarDetectionScenario(
            freq_hz=60e9,  # V-band (high atmos absorption)
            bandwidth_hz=1e6,
            range_m=10e3,
            target_rcs_dbsm=0.0,
            include_atmos_loss=False,
        )
        scenario_with_atmos = RadarDetectionScenario(
            freq_hz=60e9,
            bandwidth_hz=1e6,
            range_m=10e3,
            target_rcs_dbsm=0.0,
            include_atmos_loss=True,
        )

        model = RadarModel()
        metrics_no_atmos = model.evaluate(sample_architecture, scenario_no_atmos, {})
        metrics_with_atmos = model.evaluate(sample_architecture, scenario_with_atmos, {})

        assert metrics_no_atmos["atmos_loss_db"] == 0.0
        assert metrics_with_atmos["atmos_loss_db"] > 0.0
        assert metrics_with_atmos["snr_single_pulse_db"] < metrics_no_atmos["snr_single_pulse_db"]

    def test_cfar_loss_included(self, sample_architecture):
        """Test CFAR loss is included when enabled."""
        scenario_no_cfar = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            cfar_type="none",
        )
        scenario_with_cfar = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            cfar_type="CA",
            cfar_ref_cells=16,
        )

        model = RadarModel()
        metrics_no_cfar = model.evaluate(sample_architecture, scenario_no_cfar, {})
        metrics_with_cfar = model.evaluate(sample_architecture, scenario_with_cfar, {})

        assert metrics_no_cfar["cfar_loss_db"] == 0.0
        assert metrics_with_cfar["cfar_loss_db"] > 0.0
        assert metrics_with_cfar["snr_integrated_db"] < metrics_no_cfar["snr_integrated_db"]

    def test_clutter_reduces_detection_range(self, sample_architecture):
        """Clutter should reduce detection range."""
        scenario_no_clutter = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=50e3,
            target_rcs_dbsm=10.0,
            clutter_type="none",
            n_pulses=16,
        )
        scenario_with_clutter = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=50e3,
            target_rcs_dbsm=10.0,
            clutter_type="sea",
            sea_state=5,
            grazing_angle_deg=3.0,
            n_pulses=16,
        )

        model = RadarModel()
        metrics_no_clutter = model.evaluate(
            sample_architecture, scenario_no_clutter, {"beamwidth_az_deg": 3.0}
        )
        metrics_with_clutter = model.evaluate(
            sample_architecture, scenario_with_clutter, {"beamwidth_az_deg": 3.0}
        )

        # With clutter, SNR margin and detection range should be lower
        assert metrics_with_clutter["snr_margin_db"] < metrics_no_clutter["snr_margin_db"]

    def test_new_scenario_fields_defaults(self):
        """Test new scenario fields have correct defaults."""
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
        )

        # Check defaults
        assert scenario.clutter_type == "none"
        assert scenario.sea_state == 3
        assert scenario.terrain_type == "rural"
        assert scenario.rain_rate_mm_hr == 0.0
        assert scenario.polarization == "HH"
        assert scenario.cfar_type == "none"
        assert scenario.include_atmos_loss is False

    def test_range_resolution_property(self):
        """Test range resolution computed property."""
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,  # 10 MHz
            range_m=50e3,
            target_rcs_dbsm=0.0,
        )
        # c / (2 * 10e6) = 15 m
        assert scenario.range_resolution_m == pytest.approx(15.0, rel=0.01)


class TestScenarioConfigurationIsValidatedAtLoad:
    """Configuration errors belong at construction, not three hundred lines
    into an evaluation.

    Each of these used to be discovered by RadarModel.evaluate as a per-case
    ValueError the batch runner recorded as bad physics, or worse, not
    discovered at all: an MTI canceller requested without clutter simply
    vanished, which is the silent-drop failure that put extra="forbid" on
    ScenarioBase in the first place.
    """

    @staticmethod
    def _kwargs(**overrides):
        base = {
            "freq_hz": 1.3e9,
            "bandwidth_hz": 500e3,
            "range_m": 55e3,
            "target_rcs_dbsm": 3.0,
            "n_pulses": 10,
            "prf_hz": 400.0,
            "clutter_type": "ground",
        }
        base.update(overrides)
        return base

    def test_valid_mti_setup_constructs(self):
        assert RadarDetectionScenario(**self._kwargs(mti_n_pulse=3)).mti_n_pulse == 3

    def test_mti_without_prf_is_rejected(self):
        with pytest.raises(ValidationError, match="prf_hz"):
            RadarDetectionScenario(**self._kwargs(mti_n_pulse=3, prf_hz=None))

    def test_mti_without_clutter_is_rejected(self):
        """Previously a silent no-op: no mti_* keys, no warning, and a
        canceller the user asked for that never ran."""
        with pytest.raises(ValidationError, match="clutter_type"):
            RadarDetectionScenario(**self._kwargs(mti_n_pulse=3, clutter_type="none"))

    def test_canceller_longer_than_the_dwell_is_rejected(self):
        """An N-pulse canceller returns n_pulses - N + 1 outputs, so a
        single-pulse dwell cannot support a three-pulse canceller. It used to
        be accepted and awarded 57 dB of improvement, turning an undetectable
        target into pd_achieved = 1.0."""
        with pytest.raises(ValidationError, match="exceeds n_pulses"):
            RadarDetectionScenario(**self._kwargs(n_pulses=1, mti_n_pulse=3))

    def test_endfire_scan_is_rejected(self):
        """le=90 admitted a scan angle at which the projected aperture
        vanishes; compute_scan_loss already returned inf there, so the field
        bound was the outlier."""
        with pytest.raises(ValidationError):
            RadarDetectionScenario(**self._kwargs(scan_angle_deg=90.0))
        assert RadarDetectionScenario(**self._kwargs(scan_angle_deg=89.0)).scan_angle_deg == 89.0

    def test_zero_maneuver_is_rejected(self):
        """With no maneuver there is no tracking index: Gamma_D = 0 makes
        process_noise_from_maneuver raise, and the alpha = beta = 0 filter it
        implies leaves the VRR and lag terms undefined. Rejecting it at load
        beats a ValueError from deep inside the track block."""
        with pytest.raises(ValidationError):
            RadarDetectionScenario(**self._kwargs(target_accel_max_ms2=0.0))


class TestMtiPulseBudgetAndCeiling:
    @staticmethod
    def _arch():
        return Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3, noise_figure_db=3.0),
        )

    @staticmethod
    def _scenario(**overrides):
        base = {
            "freq_hz": 1.3e9,
            "bandwidth_hz": 500e3,
            "range_m": 55.56e3,
            "target_rcs_dbsm": 3.0,
            "n_pulses": 10,
            "prf_hz": 400.0,
            "clutter_type": "ground",
            "terrain_type": "rural",
            "clutter_velocity_std_ms": 0.322,
        }
        base.update(overrides)
        return RadarDetectionScenario(**base)

    def test_canceller_consumes_pulses_from_the_integration_budget(self):
        """A three-pulse canceller over a ten-pulse dwell leaves eight
        outputs, so the integration gain cannot still credit ten."""
        no_mti = evaluate_case(self._arch(), self._scenario())
        with_mti = evaluate_case(self._arch(), self._scenario(mti_n_pulse=3))
        assert no_mti["n_pulses_effective"] == 10
        assert with_mti["n_pulses_effective"] == 8
        assert with_mti["integration_gain_db"] < no_mti["integration_gain_db"]

    def test_improvement_is_capped_at_the_stability_limit(self):
        """A near-stationary clutter spectrum drives the canceller model past
        150 dB, which no transmitter supports. The cap is what keeps that (and
        the infinity at zero spread) out of the metrics dict and the exported
        JSON."""
        capped = evaluate_case(
            self._arch(),
            self._scenario(mti_n_pulse=3, clutter_velocity_std_ms=0.001),
        )
        assert capped["mti_improvement_db"] == pytest.approx(60.0)
        assert capped["mti_improvement_limited"] is True

    def test_stationary_clutter_does_not_leak_infinity(self):
        metrics = evaluate_case(
            self._arch(),
            self._scenario(mti_n_pulse=3, clutter_velocity_std_ms=0.0),
        )
        assert metrics["mti_improvement_db"] == pytest.approx(60.0)
        assert math.isfinite(metrics["scr_db"])
        assert math.isfinite(metrics["scnr_db"])

    def test_uncapped_when_the_limit_is_disabled(self):
        metrics = evaluate_case(
            self._arch(),
            self._scenario(
                mti_n_pulse=3,
                clutter_velocity_std_ms=0.001,
                mti_improvement_limit_db=None,
            ),
        )
        assert metrics["mti_improvement_db"] > 150.0
        assert metrics["mti_improvement_limited"] is False

    def test_ordinary_case_is_below_the_ceiling(self):
        """ARSR-3's three-pulse canceller delivers 57.3 dB, under the 60 dB
        default, so the cap changes no shipped number."""
        metrics = evaluate_case(self._arch(), self._scenario(mti_n_pulse=3))
        assert metrics["mti_improvement_db"] == pytest.approx(57.3, abs=0.1)
        assert metrics["mti_improvement_limited"] is False


class TestBlindSpeedsReachTheMetrics:
    @staticmethod
    def _case(**overrides):
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3, noise_figure_db=3.0),
        )
        base = {
            "freq_hz": 1.3e9,
            "bandwidth_hz": 500e3,
            "range_m": 30e3,
            "target_rcs_dbsm": 3.0,
            "n_pulses": 10,
            "prf_hz": 2000.0,
            "clutter_type": "ground",
            "mti_n_pulse": 2,
        }
        base.update(overrides)
        return evaluate_case(arch, RadarDetectionScenario(**base))

    def test_blind_speed_is_reported(self):
        """PRF 2 kHz at L-band puts the first blind speed at 230 m/s. It was
        computed by the module and exported by __init__, but never reached the
        metrics dict, so no requirement could test it."""
        metrics = self._case()
        assert metrics["mti_blind_speed_ms"] == pytest.approx(230.6, abs=0.5)
        assert metrics["mti_unambiguous_range_m"] == pytest.approx(74.9e3, rel=0.01)

    def test_target_at_a_blind_speed_is_flagged_and_uncredited(self):
        """The canceller nulls a 230 m/s target along with the clutter. The
        Doppler-averaged model credited it the full improvement factor and
        reported a detection anyway."""
        clear = self._case(target_radial_velocity_ms=115.0)
        blind = self._case(target_radial_velocity_ms=230.6)
        assert blind["mti_target_near_blind"] is True
        assert clear["mti_target_near_blind"] is False
        assert blind["mti_improvement_db"] < clear["mti_improvement_db"] - 30.0
        assert blind["pd_achieved"] < clear["pd_achieved"]

    def test_unknown_velocity_keeps_the_averaged_gain(self):
        """Without a stated target velocity the Doppler-averaged figure is the
        right one, and the behaviour is unchanged. Nearness to a blind speed is
        unknown, so it is not reported at all: a False here would pass a "not
        near blind" requirement on no evidence."""
        metrics = self._case()
        assert "mti_target_near_blind" not in metrics
        assert "target_doppler_hz" not in metrics


class TestNulledTargetsStayFinite:
    """A target the canceller nulls completely must leave a number behind.

    ``mti_target_gain`` is *exactly* zero at zero Doppler and at every blind
    speed, so the improvement factor is exactly zero and its log is -inf. That
    is the correct limit and an unusable metric: it serializes as ``-Infinity``,
    which is not valid strict JSON, and it reaches ``range_sigma_m`` as a zero
    linear SNR once track accuracy is switched on.
    """

    @staticmethod
    def _case(**overrides):
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3, noise_figure_db=3.0),
        )
        base = {
            "freq_hz": 1.3e9,
            "bandwidth_hz": 500e3,
            "range_m": 30e3,
            "target_rcs_dbsm": 3.0,
            "n_pulses": 10,
            "prf_hz": 2000.0,
            "clutter_type": "ground",
            "mti_n_pulse": 2,
        }
        base.update(overrides)
        return evaluate_case(arch, RadarDetectionScenario(**base))

    def test_zero_doppler_target_is_floored_not_infinite(self):
        """A crossing target has zero radial velocity (an ordinary input, not
        just the blind-speed corner), and the canceller removes it entirely."""
        metrics = self._case(target_radial_velocity_ms=0.0)
        assert metrics["mti_target_nulled"] is True
        assert math.isfinite(metrics["mti_improvement_db"])
        assert metrics["mti_improvement_db"] == pytest.approx(MTI_IMPROVEMENT_FLOOR_DB)
        for key in ("scr_db", "scnr_db", "snr_measurement_db"):
            assert math.isfinite(metrics[key]), f"{key} is not finite"

    def test_a_nulled_target_survives_json_round_trip(self):
        """-Infinity is what json.dump writes for -inf, and no strict reader
        will take it back."""
        metrics = self._case(target_radial_velocity_ms=0.0)
        numeric = {k: v for k, v in metrics.items() if isinstance(v, float)}
        json.loads(json.dumps(numeric), parse_constant=_reject_json_constant)

    def test_track_accuracy_does_not_abort_on_a_nulled_target(self):
        """With target_accel_max_ms2 set, an -inf SNR reached range_sigma_m and
        raised 'snr_db must give positive linear SNR' from inside the track
        block, naming nothing that had gone wrong."""
        metrics = self._case(
            target_radial_velocity_ms=0.0,
            target_accel_max_ms2=40.0,
            track_revisit_s=1.0,
        )
        assert metrics["mti_target_nulled"] is True
        assert "meta.error" not in metrics

    def test_a_detectable_target_is_not_flagged(self):
        metrics = self._case(target_radial_velocity_ms=115.0)
        assert metrics["mti_target_nulled"] is False
        assert metrics["mti_improvement_db"] > MTI_IMPROVEMENT_FLOOR_DB


class TestCancellerLengthIsBoundedToItsValidatedDomain:
    """``SERIES_MAX_U`` is not N-aware, so above the switchover the expm1 form
    still cancels once C(2N-2, N-1) outgrows the residue: at N = 24,
    sigma_omega = 0.1 the residue comes back negative and the caller is told
    their input is out of range. Real cancellers are 2 to 4 pulses.
    """

    def test_a_canceller_beyond_the_validated_domain_is_rejected(self):
        with pytest.raises(ValidationError, match="validated"):
            RadarDetectionScenario(
                freq_hz=1.3e9,
                bandwidth_hz=500e3,
                range_m=30e3,
                target_rcs_dbsm=3.0,
                n_pulses=32,
                prf_hz=2000.0,
                clutter_type="ground",
                mti_n_pulse=MAX_VALIDATED_N_PULSE + 1,
            )

    def test_the_bound_itself_is_accepted(self):
        scenario = RadarDetectionScenario(
            freq_hz=1.3e9,
            bandwidth_hz=500e3,
            range_m=30e3,
            target_rcs_dbsm=3.0,
            n_pulses=32,
            prf_hz=2000.0,
            clutter_type="ground",
            mti_n_pulse=MAX_VALIDATED_N_PULSE,
        )
        assert scenario.mti_n_pulse == MAX_VALIDATED_N_PULSE

    def test_the_guard_the_bound_protects_is_genuinely_reachable(self):
        """Canary: if a future rewrite makes the residue stable at large N, this
        fails and the bound can be raised or dropped."""
        with pytest.raises(ValueError, match="out of valid range"):
            mti_improvement_factor(24, 0.1)


class TestCancellerResponseReachesTheThermalPath:
    """A known target Doppler must reach the noise-limited SNR, not only the SCR.

    The canceller passes noise with power gain G = sum w_k^2 and the target
    with |H(omega_d)|^2, so a target on a blind speed is removed from the
    thermal path as completely as from the clutter path. Crediting the
    response to the SCR alone left such a target detected whenever the
    clutter was weak.
    """

    F_HZ = 1.3e9
    PRF_HZ = 2000.0

    def _blind_speed(self):
        from phased_array_systems.models.radar.mti import blind_speed_ms

        return blind_speed_ms(self.PRF_HZ, C_LIGHT / self.F_HZ)

    def _run(self, velocity_ms, **overrides):
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        kwargs = {
            "freq_hz": self.F_HZ,
            "bandwidth_hz": 1e6,
            "range_m": 30e3,
            "target_rcs_dbsm": 20.0,
            "n_pulses": 10,
            "prf_hz": self.PRF_HZ,
            "mti_n_pulse": 2,
            "clutter_type": "sea",
            "sea_state": 0,
            "target_radial_velocity_ms": velocity_ms,
        }
        kwargs.update(overrides)
        return evaluate_case(arch, RadarDetectionScenario(**kwargs))

    def test_near_blind_speed_target_in_weak_clutter_is_not_detected(self):
        """0.1% off the first blind speed the canceller still removes ~47 dB
        of the target. With the response applied to the SCR alone, sea state 0
        left a 45 dB thermal SNR untouched and reported pd_achieved = 1.0."""
        from phased_array_systems.models.radar.mti import mti_signal_gain, mti_target_gain

        metrics = self._run(0.999 * self._blind_speed())
        omega = 2.0 * math.pi * 0.999
        expected_loss = -10 * math.log10(mti_target_gain(2, omega) / mti_signal_gain(2))
        assert metrics["mti_target_snr_loss_db"] == pytest.approx(expected_loss, rel=1e-6)
        assert metrics["pd_achieved"] < 1e-2
        assert metrics["snr_margin_db"] < 0.0

    def test_exact_blind_speed_is_flagged_nulled(self):
        metrics = self._run(self._blind_speed())
        assert metrics["mti_target_nulled"] is True
        assert metrics["pd_achieved"] < 1e-3
        assert metrics["snr_margin_db"] < 0.0

    def test_stationary_clutter_does_not_rescue_a_blind_speed_target(self):
        """sin(2 pi) is 2.4e-16, not zero, so the target gain at a blind speed
        is ~1e-31 rather than exactly 0; a bare `gain > 0` test treated that as
        a passband target and awarded it the full ceiling."""
        metrics = self._run(self._blind_speed(), clutter_velocity_std_ms=0.0)
        assert metrics["mti_target_nulled"] is True
        assert metrics["pd_achieved"] < 1e-3

    def test_thermal_penalty_is_the_response_relative_to_the_noise_gain(self):
        """Two-pulse canceller: |H|^2 = 4 sin^2(omega/2), G = 2. At omega = pi/3
        the target sees half the noise gain, a 3.01 dB loss."""
        metrics = self._run(self._blind_speed() / 6.0)
        assert metrics["mti_target_snr_loss_db"] == pytest.approx(10 * math.log10(2.0), abs=1e-9)

    def test_favourable_doppler_earns_no_thermal_credit(self):
        """Penalty only: at omega = pi, |H|^2 / G = 2, but the integration
        budget already treats the canceller outputs as independent samples,
        so crediting +3 dB here would count that coherent gain twice."""
        metrics = self._run(self._blind_speed() / 2.0)
        assert metrics["mti_target_snr_loss_db"] == 0.0
        assert metrics["mti_target_nulled"] is False

    def test_unknown_velocity_takes_no_thermal_penalty(self):
        """The Doppler average of |H|^2 is G, so the averaged model is unchanged."""
        metrics = self._run(None)
        assert "mti_target_snr_loss_db" not in metrics
        assert metrics["mti_target_nulled"] is False


class TestPerfectCancellationIsDecidedWithATolerance:
    def test_blind_speed_with_stationary_clutter_is_nulled(self):
        from phased_array_systems.models.radar.mti import mti_improvement_factor_at_doppler

        assert mti_improvement_factor_at_doppler(2, 0.0, 2.0 * math.pi) == 0.0
        assert mti_improvement_factor_at_doppler(3, 0.0, 4.0 * math.pi) == 0.0

    def test_passband_target_with_stationary_clutter_is_unbounded(self):
        from phased_array_systems.models.radar.mti import mti_improvement_factor_at_doppler

        assert mti_improvement_factor_at_doppler(2, 0.0, math.pi) == math.inf


class TestUnderflowedResidueIsPerfectCancellation:
    """A positive spread so small that the residue series underflows to 0.0
    is the sigma -> 0 limit, not an out-of-range input."""

    @pytest.mark.parametrize("n_pulse,sigma", [(8, 1e-25), (4, 1e-60), (2, 1e-170)])
    def test_returns_the_stationary_limit(self, n_pulse, sigma):
        from phased_array_systems.models.radar.mti import mti_improvement_factor

        assert mti_improvement_factor(n_pulse, sigma) == math.inf


class TestUnboundedImprovementNeverReachesTheMetrics:
    @staticmethod
    def _kwargs(**overrides):
        kwargs = {
            "freq_hz": 10e9,
            "bandwidth_hz": 1e6,
            "range_m": 30e3,
            "target_rcs_dbsm": 0.0,
            "n_pulses": 10,
            "prf_hz": 400.0,
            "mti_n_pulse": 2,
            "clutter_type": "ground",
            "clutter_velocity_std_ms": 0.0,
            "mti_improvement_limit_db": None,
        }
        kwargs.update(overrides)
        return kwargs

    def test_stationary_clutter_without_a_ceiling_is_rejected_at_load(self):
        """The improvement is infinite and nothing would cap it, so the metrics
        would carry inf and json.dump would write `Infinity`."""
        with pytest.raises(ValidationError, match="mti_improvement_limit_db"):
            RadarDetectionScenario(**self._kwargs())

    def test_underflowed_spread_without_a_ceiling_raises_by_name(self):
        """The validator rejects this at load; model_copy skips it, so
        RadarModel checks again rather than writing inf to the metrics."""
        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        valid = RadarDetectionScenario(
            **self._kwargs(
                mti_n_pulse=8, clutter_velocity_std_ms=1e-27, mti_improvement_limit_db=60.0
            )
        )
        unvalidated = valid.model_copy(update={"mti_improvement_limit_db": None})
        with pytest.raises(ValueError, match="mti_improvement_limit_db"):
            RadarModel().evaluate(arch, unvalidated, {})


class TestTargetVelocityRequiresACanceller:
    def test_velocity_without_mti_is_rejected(self):
        """It is only consumed by the canceller's Doppler response; without
        mti_n_pulse it vanished silently, the failure extra="forbid" exists
        to prevent."""
        with pytest.raises(ValidationError, match="target_radial_velocity_ms"):
            RadarDetectionScenario(
                freq_hz=10e9,
                bandwidth_hz=1e6,
                range_m=30e3,
                target_rcs_dbsm=0.0,
                target_radial_velocity_ms=230.6,
            )


class TestRadarModelDoesNotTrustAnUnvalidatedDwell:
    def test_dwell_shorter_than_the_canceller_raises(self):
        """model_copy and setattr skip the scenario validator, which is how a
        sweep produced a one-pulse dwell credited with a three-pulse canceller;
        RadarModel used to clamp n_pulses - N + 1 to 1 and carry on."""
        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        valid = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=30e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
            prf_hz=400.0,
            mti_n_pulse=3,
            clutter_type="ground",
        )
        with pytest.raises(ValueError, match="n_pulses"):
            RadarModel().evaluate(arch, valid.model_copy(update={"n_pulses": 1}), {})


class TestNearNullTargetsAreAttenuatedNotRemoved:
    """Only a target in the null to floating-point precision is treated as gone.

    A 60 dB attenuation is still an attenuation. Treating |H|^2 / G <= 1e-6 as
    removal capped the SCNR at -60 dB and dropped a strong close-range target
    from Pd 0.99 to 0 for a 0.003% change in velocity.
    """

    @staticmethod
    def _case(velocity_fraction):
        from phased_array_systems.models.radar.mti import blind_speed_ms

        f_hz, prf = 1.3e9, 1000.0
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        v_blind = blind_speed_ms(prf, C_LIGHT / f_hz)
        scenario = RadarDetectionScenario(
            freq_hz=f_hz,
            bandwidth_hz=1e6,
            range_m=2e3,
            target_rcs_dbsm=20.0,
            n_pulses=10,
            prf_hz=prf,
            mti_n_pulse=2,
            clutter_type="sea",
            sea_state=0,
            target_radial_velocity_ms=v_blind * velocity_fraction,
        )
        return evaluate_case(arch, scenario)

    def test_pd_is_continuous_across_the_old_floor(self):
        above = self._case(1 + 2.3e-4)
        below = self._case(1 + 2.0e-4)
        assert below["mti_target_nulled"] is False
        # The detection budget uses the full 61 dB response; the reported key
        # is held at the 60 dB floor so it stays monotone up to the null.
        assert below["mti_target_snr_loss_db"] == pytest.approx(60.0)
        assert below["pd_achieved"] > 0.5
        assert abs(below["pd_achieved"] - above["pd_achieved"]) < 0.5


class TestKnownDopplerNeverBeatsTheAverageOnClutter:
    """Penalty only, on both paths.

    The thermal path already credits min(|H|^2, G) / G, because the canceller's
    coherent gain at a favourable Doppler would be counted again by an
    integration budget that treats its outputs as independent. The same |H|^2
    sits in the known-Doppler improvement factor, so the SCR path takes the
    same rule: a known velocity can lower the improvement but never raise it
    above the Doppler-averaged figure.
    """

    @staticmethod
    def _case(velocity_ms):
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        kwargs = {
            "freq_hz": 1.3e9,
            "bandwidth_hz": 1e6,
            "range_m": 30e3,
            "target_rcs_dbsm": 0.0,
            "n_pulses": 10,
            "prf_hz": 2000.0,
            "mti_n_pulse": 3,
            "clutter_type": "ground",
            "mti_improvement_limit_db": None,
        }
        if velocity_ms is not None:
            kwargs["target_radial_velocity_ms"] = velocity_ms
        return evaluate_case(arch, RadarDetectionScenario(**kwargs))

    def test_favourable_doppler_matches_the_average(self):
        from phased_array_systems.models.radar.mti import blind_speed_ms

        v_half = blind_speed_ms(2000.0, C_LIGHT / 1.3e9) / 2.0  # omega_d = pi
        known = self._case(v_half)
        unknown = self._case(None)
        assert known["mti_improvement_db"] == pytest.approx(unknown["mti_improvement_db"], abs=1e-9)


class TestNearBlindIsDefinedByTheLoss:
    def test_a_target_losing_several_db_is_near_blind(self):
        """N = 2 at 0.15 of the blind-speed interval loses 3.85 dB to the
        canceller. The old 0.1-interval threshold called it clear; its comment
        promised "more than ~1 dB"."""
        from phased_array_systems.models.radar.mti import blind_speed_ms

        f_hz, prf = 1.3e9, 2000.0
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=f_hz,
            bandwidth_hz=1e6,
            range_m=30e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
            prf_hz=prf,
            mti_n_pulse=2,
            clutter_type="ground",
            target_radial_velocity_ms=0.15 * blind_speed_ms(prf, C_LIGHT / f_hz),
        )
        metrics = evaluate_case(arch, scenario)
        assert metrics["mti_target_snr_loss_db"] == pytest.approx(3.85, abs=0.01)
        assert metrics["mti_target_near_blind"] is True


class TestMtiSettingsWithoutACancellerAreRejected:
    @staticmethod
    def _kwargs(**overrides):
        kwargs = {
            "freq_hz": 10e9,
            "bandwidth_hz": 1e6,
            "range_m": 30e3,
            "target_rcs_dbsm": 0.0,
            "n_pulses": 10,
        }
        kwargs.update(overrides)
        return kwargs

    def test_an_explicit_ceiling_without_a_canceller_is_rejected(self):
        with pytest.raises(ValidationError, match="mti_improvement_limit_db"):
            RadarDetectionScenario(**self._kwargs(mti_improvement_limit_db=40.0))

    def test_an_underflowing_spread_without_a_ceiling_is_rejected_at_load(self):
        """It used to load and then fail every DOE case mid-run."""
        with pytest.raises(ValidationError, match="mti_improvement_limit_db"):
            RadarDetectionScenario(
                **self._kwargs(
                    prf_hz=400.0,
                    mti_n_pulse=8,
                    clutter_type="ground",
                    clutter_velocity_std_ms=1e-30,
                    mti_improvement_limit_db=None,
                )
            )


class TestNullIsDecidedByDopplerDistance:
    """A fixed |H|^2 / G tolerance is not N-aware: |H|^2 grows like
    omega^(2(N-1)), so 1e-12 covered 4% of the blind-speed interval for an
    eight-pulse canceller and flagged ordinary slow targets as nulled."""

    @staticmethod
    def _case(n_pulse, velocity_ms):
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=1.3e9,
            bandwidth_hz=1e6,
            range_m=30e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
            prf_hz=400.0,
            mti_n_pulse=n_pulse,
            clutter_type="ground",
            target_radial_velocity_ms=velocity_ms,
        )
        return evaluate_case(arch, scenario)

    def test_slow_target_under_a_long_canceller_is_not_in_the_null(self):
        """1.5 m/s is 3% of the blind-speed interval: a 130 dB attenuation for
        N = 8, which takes a 0 dBsm target at 30 km below the floor, but the
        target is not in the null and the canceller's response is computed,
        not assumed."""
        from phased_array_systems.models.radar.mti import doppler_in_null, doppler_shift_hz

        omega = 2 * math.pi * doppler_shift_hz(1.5, C_LIGHT / 1.3e9) / 400.0
        assert not doppler_in_null(omega)
        metrics = self._case(8, 1.5)
        assert metrics["mti_target_snr_loss_db"] == pytest.approx(60.0)

    @pytest.mark.parametrize("n_pulse", [2, 4, 8])
    def test_exact_blind_speed_is_nulled_for_any_length(self, n_pulse):
        from phased_array_systems.models.radar.mti import blind_speed_ms

        v_blind = blind_speed_ms(400.0, C_LIGHT / 1.3e9)
        assert self._case(n_pulse, 2.0 * v_blind)["mti_target_nulled"] is True

    def test_target_gain_keeps_its_accuracy_near_the_null(self):
        """The direct weighted sum has an absolute error near 1e-28 for N = 8;
        the binomial closed form (2 sin(omega/2))^(2(N-1)) does not."""
        from phased_array_systems.models.radar.mti import mti_target_gain

        assert mti_target_gain(8, 1e-3) == pytest.approx(
            (2 * math.sin(5e-4)) ** 14, rel=1e-12, abs=0
        )


class TestNulledTargetReportsNoClutterMargin:
    def test_scr_is_floored_with_the_scnr(self):
        """SCNR and Pd were capped, but scr_db stayed scr_in - 60, which passed
        an SCR requirement for a target the model calls cancelled."""
        from phased_array_systems.models.radar.mti import blind_speed_ms

        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=1.3e9,
            bandwidth_hz=1e6,
            range_m=2e3,
            target_rcs_dbsm=30.0,
            n_pulses=10,
            prf_hz=1000.0,
            mti_n_pulse=2,
            clutter_type="sea",
            sea_state=0,
            target_radial_velocity_ms=blind_speed_ms(1000.0, C_LIGHT / 1.3e9),
        )
        metrics = evaluate_case(arch, scenario)
        assert metrics["mti_target_nulled"] is True
        assert metrics["scr_db"] <= MTI_IMPROVEMENT_FLOOR_DB


class TestTheNullIsTheLimitOfItsNeighbours:
    """Near a blind speed the canceller's attenuation runs to hundreds of dB.
    Reporting that as computed while the exact null sat at the -60 dB floor
    made the worst case look best, and fed a -500 dB measurement SNR to the
    track chain, which then aborted. The canceller can now take a target's
    SCNR no lower than min(its pre-canceller SCNR, -60 dB), for every target,
    so the metrics fall continuously to the floor and the null is their limit.
    """

    @staticmethod
    def _case(n_pulse, velocity_ms, **extra):
        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=3e9,
            bandwidth_hz=1e6,
            range_m=30e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
            prf_hz=1000.0,
            mti_n_pulse=n_pulse,
            clutter_type="ground",
            target_radial_velocity_ms=velocity_ms,
            **extra,
        )
        return evaluate_case(arch, scenario)

    @pytest.mark.parametrize(("n_pulse", "velocity_ms"), [(8, 1e-3), (6, 1e-5), (5, 1e-7)])
    def test_near_null_target_with_track_metrics_completes(self, n_pulse, velocity_ms):
        metrics = self._case(n_pulse, velocity_ms, target_accel_max_ms2=40.0, track_revisit_s=1.0)
        assert metrics["snr_measurement_db"] > -100.0
        assert math.isfinite(metrics["sigma_range_m"])

    def test_exact_null_is_not_better_than_a_near_miss(self):
        from phased_array_systems.models.radar.mti import blind_speed_ms

        v_blind = blind_speed_ms(1000.0, C_LIGHT / 3e9)
        exact = self._case(3, v_blind)
        near = self._case(3, float(f"{v_blind:.6g}"))
        for key in ("scnr_db", "snr_margin_db", "mti_improvement_db", "scr_db"):
            assert exact[key] <= near[key] + 1e-9, key
        assert exact["mti_target_snr_loss_db"] >= near["mti_target_snr_loss_db"] - 1e-9

    def test_metrics_fall_monotonically_into_the_null(self):
        from phased_array_systems.models.radar.mti import blind_speed_ms

        v_blind = blind_speed_ms(1000.0, C_LIGHT / 3e9)
        offsets = [1e-1, 3e-2, 1e-2, 3e-3, 1e-3, 1e-4, 1e-6, 0.0]
        runs = [self._case(3, v_blind * (1 + d)) for d in offsets]
        for key in ("scnr_db", "snr_margin_db", "mti_improvement_db", "scr_db"):
            values = [m[key] for m in runs]
            assert all(b <= a + 1e-9 for a, b in zip(values, values[1:], strict=False)), key


class TestTargetVelocityMustBeFinite:
    @pytest.mark.parametrize("velocity", [float("inf"), float("-inf"), float("nan")])
    def test_non_finite_velocity_is_rejected_at_load(self, velocity):
        """YAML .inf parses to inf; it used to load and then raise
        OverflowError from round() inside the null test."""
        with pytest.raises(ValidationError, match="target_radial_velocity_ms"):
            RadarDetectionScenario(
                freq_hz=1.3e9,
                bandwidth_hz=1e6,
                range_m=30e3,
                target_rcs_dbsm=0.0,
                n_pulses=10,
                prf_hz=400.0,
                mti_n_pulse=3,
                clutter_type="ground",
                target_radial_velocity_ms=velocity,
            )


class TestWeakTargetKeepsTheCancellerLoss:
    """For a target already under -60 dB SCNR, a floor of min(pre, -60 dB)
    equalled the pre-canceller SCNR, so any canceller loss was erased and the
    target flagged nulled: a 1.76 dB loss read the same as a 37 dB one."""

    @staticmethod
    def _case(fraction):
        from phased_array_systems.models.radar.mti import blind_speed_ms

        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=3e9,
            bandwidth_hz=1e6,
            range_m=300e3,
            target_rcs_dbsm=-30.0,
            n_pulses=10,
            prf_hz=1000.0,
            mti_n_pulse=3,
            clutter_type="ground",
            target_radial_velocity_ms=fraction * blind_speed_ms(1000.0, C_LIGHT / 3e9),
        )
        return evaluate_case(arch, scenario)

    def test_small_loss_is_shown_and_not_called_a_null(self):
        quarter, tenth = self._case(0.25), self._case(0.1)
        assert quarter["mti_target_nulled"] is False
        assert tenth["mti_target_nulled"] is False
        assert quarter["scnr_db"] - tenth["scnr_db"] == pytest.approx(
            tenth["mti_target_snr_loss_db"] - quarter["mti_target_snr_loss_db"], abs=0.01
        )


class TestImprovementCeilingMustBeFinite:
    def test_infinite_ceiling_is_rejected_at_load(self):
        """YAML .inf reads as 'no cap', which the validator only checked for
        None; with stationary clutter inf reached the metrics."""
        with pytest.raises(ValidationError, match="mti_improvement_limit_db"):
            RadarDetectionScenario(
                freq_hz=3e9,
                bandwidth_hz=1e6,
                range_m=30e3,
                target_rcs_dbsm=0.0,
                n_pulses=10,
                prf_hz=1000.0,
                mti_n_pulse=3,
                clutter_type="ground",
                clutter_velocity_std_ms=0.0,
                mti_improvement_limit_db=float("inf"),
            )


def test_at_doppler_validates_n_pulse_inside_the_null_too():
    from phased_array_systems.models.radar.mti import mti_improvement_factor_at_doppler

    with pytest.raises(ValueError, match="n_pulse"):
        mti_improvement_factor_at_doppler(1, 0.1, 0.0)
