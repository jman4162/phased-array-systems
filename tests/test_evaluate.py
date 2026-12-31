"""Tests for the single-case evaluator."""

import math

import pytest

from phased_array_systems.architecture import (
    Architecture,
    ArrayConfig,
    CostConfig,
    DigitalConfig,
    ReliabilityConfig,
    RFChainConfig,
)
from phased_array_systems.evaluate import (
    evaluate_case,
    evaluate_case_with_report,
)
from phased_array_systems.requirements import Requirement, RequirementSet
from phased_array_systems.scenarios import CommsLinkScenario, RadarDetectionScenario


class TestEvaluateCase:
    """Tests for the evaluate_case function."""

    @pytest.fixture
    def sample_architecture(self):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(
                tx_power_w_per_elem=1.0,
                pa_efficiency=0.3,
                noise_figure_db=3.0,
                feed_loss_db=1.0,
            ),
            cost=CostConfig(
                cost_per_elem_usd=100.0,
                nre_usd=10000.0,
            ),
        )

    @pytest.fixture
    def sample_scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
            scan_angle_deg=0.0,
        )

    @pytest.fixture
    def sample_requirements(self):
        return RequirementSet(
            requirements=[
                Requirement(
                    id="REQ-001",
                    name="Min EIRP",
                    metric_key="eirp_dbw",
                    op=">=",
                    value=30.0,
                    severity="must",
                ),
                Requirement(
                    id="REQ-002",
                    name="Max Cost",
                    metric_key="cost_usd",
                    op="<=",
                    value=50000.0,
                    severity="must",
                ),
            ]
        )

    def test_basic_evaluation(self, sample_architecture, sample_scenario):
        """Test basic case evaluation without requirements."""
        metrics = evaluate_case(sample_architecture, sample_scenario)

        # Check antenna metrics present
        assert "g_peak_db" in metrics
        assert "beamwidth_az_deg" in metrics
        assert "sll_db" in metrics
        assert "n_elements" in metrics

        # Check comms metrics present
        assert "eirp_dbw" in metrics
        assert "path_loss_db" in metrics
        assert "snr_rx_db" in metrics
        assert "link_margin_db" in metrics

        # Check SWaP-C metrics present
        assert "rf_power_w" in metrics
        assert "prime_power_w" in metrics
        assert "cost_usd" in metrics

        # Check metadata present
        assert "meta.runtime_s" in metrics
        assert metrics["meta.runtime_s"] > 0

    def test_with_case_id(self, sample_architecture, sample_scenario):
        """Test that case_id is included in metrics."""
        metrics = evaluate_case(
            sample_architecture,
            sample_scenario,
            case_id="TEST-001",
        )

        assert metrics["meta.case_id"] == "TEST-001"

    def test_with_requirements_passing(
        self, sample_architecture, sample_scenario, sample_requirements
    ):
        """Test evaluation with passing requirements."""
        metrics = evaluate_case(
            sample_architecture,
            sample_scenario,
            requirements=sample_requirements,
        )

        assert "verification.passes" in metrics
        assert metrics["verification.passes"] == 1.0
        assert metrics["verification.must_pass_count"] == 2.0
        assert metrics["verification.must_total_count"] == 2.0
        assert metrics["verification.failed_ids"] == ""

    def test_with_requirements_failing(self, sample_architecture, sample_scenario):
        """Test evaluation with failing requirements."""
        strict_requirements = RequirementSet(
            requirements=[
                Requirement(
                    id="REQ-001",
                    name="Impossible EIRP",
                    metric_key="eirp_dbw",
                    op=">=",
                    value=100.0,  # Unrealistically high
                    severity="must",
                ),
            ]
        )

        metrics = evaluate_case(
            sample_architecture,
            sample_scenario,
            requirements=strict_requirements,
        )

        assert metrics["verification.passes"] == 0.0
        assert "REQ-001" in metrics["verification.failed_ids"]

    def test_metrics_consistency(self, sample_architecture, sample_scenario):
        """Test that metrics are internally consistent."""
        metrics = evaluate_case(sample_architecture, sample_scenario)

        # n_elements should match array config
        assert metrics["n_elements"] == 64

        # RF power should be n_elements * power_per_elem
        assert metrics["rf_power_w"] == pytest.approx(64.0)

        # Cost should include element cost
        assert metrics["cost_usd"] >= 64 * 100  # At least element cost


class TestEvaluateCaseWithReport:
    """Tests for evaluate_case_with_report function."""

    @pytest.fixture
    def sample_architecture(self):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
        )

    @pytest.fixture
    def sample_scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
        )

    @pytest.fixture
    def sample_requirements(self):
        return RequirementSet(
            requirements=[
                Requirement(
                    id="REQ-001",
                    name="Min EIRP",
                    metric_key="eirp_dbw",
                    op=">=",
                    value=30.0,
                ),
            ]
        )

    def test_returns_tuple(self, sample_architecture, sample_scenario, sample_requirements):
        """Test that function returns both metrics and report."""
        metrics, report = evaluate_case_with_report(
            sample_architecture,
            sample_scenario,
            sample_requirements,
        )

        assert isinstance(metrics, dict)
        assert hasattr(report, "passes")
        assert hasattr(report, "results")

    def test_report_has_results(self, sample_architecture, sample_scenario, sample_requirements):
        """Test that report contains individual results."""
        metrics, report = evaluate_case_with_report(
            sample_architecture,
            sample_scenario,
            sample_requirements,
        )

        assert len(report.results) == 1
        assert report.results[0].requirement.id == "REQ-001"
        assert report.results[0].actual_value is not None


class TestRFCascadeIntegration:
    """Tests for RF cascade integration in evaluate_case."""

    @pytest.fixture
    def cascade_architecture(self):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(
                tx_power_w_per_elem=1.0,
                noise_figure_db=3.0,
                feed_loss_db=1.0,
                rx_stages=[
                    {"name": "LNA", "gain_db": 20.0, "nf_db": 2.0, "iip3_dbm": -10.0},
                    {"name": "Filter", "gain_db": -3.0, "nf_db": 3.0, "iip3_dbm": 50.0},
                    {"name": "IF_Amp", "gain_db": 15.0, "nf_db": 8.0, "iip3_dbm": 5.0},
                ],
            ),
            cost=CostConfig(cost_per_elem_usd=100.0),
        )

    @pytest.fixture
    def sample_scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
        )

    def test_cascade_metrics_present(self, cascade_architecture, sample_scenario):
        """Test that cascade metrics appear in output."""
        metrics = evaluate_case(cascade_architecture, sample_scenario)
        assert "cascade_nf_db" in metrics
        assert "cascade_gain_db" in metrics
        assert "cascade_iip3_dbm" in metrics
        assert "cascade_oip3_dbm" in metrics
        assert "cascade_mds_dbm" in metrics
        assert "cascade_sfdr_db" in metrics

    def test_cascade_p1db_exported(self, sample_scenario):
        """Cascaded input/output P1dB follow cascade_p1db over the RX stages."""
        from phased_array_systems.models.rf.cascade import cascade_p1db

        stages = [
            {"name": "fem_lna", "gain_db": 23.0, "nf_db": 2.2, "p1db_dbm": -11.2},
            {"name": "beamformer", "gain_db": 10.0, "nf_db": 8.0, "p1db_dbm": -16.0},
        ]
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0, rx_stages=stages),
        )
        metrics = evaluate_case(arch, sample_scenario)
        expected = cascade_p1db([(s["gain_db"], s["p1db_dbm"]) for s in stages])
        assert metrics["cascade_ip1db_dbm"] == pytest.approx(expected["ip1db_dbm"])
        assert metrics["cascade_op1db_dbm"] == pytest.approx(expected["op1db_dbm"])
        # The beamformer, behind 23 dB of gain, sets the chain: -16 - 23 = -39 dBm
        assert metrics["cascade_ip1db_dbm"] == pytest.approx(-39.0, abs=0.05)

    def test_cascade_p1db_not_exported_without_data(self, sample_scenario):
        """Stages without p1db_dbm count as ideal (100 dBm) inside the cascade.
        Exported, that placeholder sum (79 dBm for the golden chain) would pass
        any P1dB requirement on a chain whose compression point was never
        specified, so the keys appear only when some stage states one."""
        stages = [
            {"name": "lna", "gain_db": 23.0, "nf_db": 2.2},
            {"name": "beamformer", "gain_db": 10.0, "nf_db": 8.0},
        ]
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0, rx_stages=stages),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "cascade_iip3_dbm" in metrics
        assert "cascade_ip1db_dbm" not in metrics
        assert "cascade_op1db_dbm" not in metrics

    def test_cascade_p1db_not_exported_from_an_unstated_trm_chain(self, sample_scenario):
        """chain_to_stages writes every component's p1db_dbm, using the
        documented ideal value (100 dBm) when none was given, so the key is
        always present and its presence says nothing."""
        from phased_array_systems.architecture import TRComponent, TRModuleConfig

        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            trm=TRModuleConfig(
                rx_chain=[
                    TRComponent(name="lna", gain_db=20.0, noise_figure_db=1.5),
                    TRComponent(name="phase_shifter", gain_db=-5.0, noise_figure_db=5.0),
                ]
            ),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "cascade_nf_db" in metrics
        assert "cascade_ip1db_dbm" not in metrics

    def test_cascade_p1db_exported_from_a_stated_trm_chain(self, sample_scenario):
        from phased_array_systems.architecture import TRComponent, TRModuleConfig

        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            trm=TRModuleConfig(
                rx_chain=[
                    TRComponent(name="lna", gain_db=20.0, noise_figure_db=1.5, p1db_dbm=-10.0),
                    TRComponent(name="phase_shifter", gain_db=-5.0, noise_figure_db=5.0),
                ]
            ),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert metrics["cascade_ip1db_dbm"] == pytest.approx(-10.0, abs=0.01)

    def test_cascade_nf_reasonable(self, cascade_architecture, sample_scenario):
        """Cascaded NF should be dominated by first stage but higher."""
        metrics = evaluate_case(cascade_architecture, sample_scenario)
        # First stage NF is 2.0 dB; cascaded should be slightly higher
        assert metrics["cascade_nf_db"] > 2.0
        # But not dramatically higher due to LNA gain
        assert metrics["cascade_nf_db"] < 5.0

    def test_cascade_gain_is_sum(self, cascade_architecture, sample_scenario):
        """Cascade gain should equal sum of stage gains."""
        metrics = evaluate_case(cascade_architecture, sample_scenario)
        expected_gain = 20.0 + (-3.0) + 15.0  # 32 dB
        assert metrics["cascade_gain_db"] == pytest.approx(expected_gain)

    def test_no_rx_stages_no_cascade_metrics(self, sample_scenario):
        """Without rx_stages, no cascade metrics should appear."""
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "cascade_nf_db" not in metrics

    def test_cascade_nf_affects_link_budget(self, sample_scenario):
        """Cascaded NF override should change link margin vs scalar NF."""
        # Architecture with scalar NF=3 dB
        arch_scalar = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0, noise_figure_db=3.0),
        )
        # Architecture with high cascaded NF via rx_stages
        arch_cascade = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(
                tx_power_w_per_elem=1.0,
                noise_figure_db=3.0,
                rx_stages=[
                    {"name": "LNA", "gain_db": 10.0, "nf_db": 5.0},
                    {"name": "Mixer", "gain_db": 5.0, "nf_db": 12.0},
                ],
            ),
        )
        m_scalar = evaluate_case(arch_scalar, sample_scenario)
        m_cascade = evaluate_case(arch_cascade, sample_scenario)

        # Higher NF from cascade -> worse SNR -> lower margin
        assert m_cascade["cascade_nf_db"] > 3.0
        assert m_cascade["link_margin_db"] < m_scalar["link_margin_db"]


class TestReliabilityIntegration:
    """Tests for reliability integration in evaluate_case."""

    @pytest.fixture
    def reliability_architecture(self):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            reliability=ReliabilityConfig(
                operating_temp_c=85.0,
                mttr_hours=8.0,
                mission_hours=8760.0,
            ),
        )

    @pytest.fixture
    def sample_scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
        )

    def test_reliability_metrics_present(self, reliability_architecture, sample_scenario):
        """Test that all reliability metrics appear."""
        metrics = evaluate_case(reliability_architecture, sample_scenario)
        assert "trm_mtbf_hours" in metrics
        assert "array_mtbf_hours" in metrics
        assert "expected_failed_elements" in metrics
        assert "array_availability" in metrics
        assert "max_failures_for_spec" in metrics
        assert "prob_meeting_spec" in metrics

    def test_no_reliability_config_no_metrics(self, sample_scenario):
        """Without reliability config, no reliability metrics."""
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "trm_mtbf_hours" not in metrics

    def test_availability_is_that_of_the_array(self, reliability_architecture, sample_scenario):
        """MTBF / (MTBF + MTTR) with the array's MTBF, not one module's."""
        m = evaluate_case(reliability_architecture, sample_scenario)
        mttr = reliability_architecture.reliability.mttr_hours
        expected = m["array_mtbf_hours"] / (m["array_mtbf_hours"] + mttr)
        assert m["array_availability"] == pytest.approx(expected, rel=1e-12)
        assert m["array_mtbf_hours"] < m["trm_mtbf_hours"]

    def test_availability_between_0_and_1(self, reliability_architecture, sample_scenario):
        """Availability should be a valid fraction."""
        metrics = evaluate_case(reliability_architecture, sample_scenario)
        assert 0.0 < metrics["array_availability"] <= 1.0

    def test_prob_meeting_spec_between_0_and_1(self, reliability_architecture, sample_scenario):
        """Prob meeting spec should be a valid fraction."""
        metrics = evaluate_case(reliability_architecture, sample_scenario)
        assert 0.0 <= metrics["prob_meeting_spec"] <= 1.0

    def test_higher_temp_lower_mtbf(self, sample_scenario):
        """Higher operating temp should reduce TRM MTBF."""
        arch_cool = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            reliability=ReliabilityConfig(operating_temp_c=55.0),
        )
        arch_hot = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            reliability=ReliabilityConfig(operating_temp_c=125.0),
        )
        m_cool = evaluate_case(arch_cool, sample_scenario)
        m_hot = evaluate_case(arch_hot, sample_scenario)
        assert m_hot["trm_mtbf_hours"] < m_cool["trm_mtbf_hours"]


class TestDigitalIntegration:
    """Tests for digital beamformer integration in evaluate_case."""

    @pytest.fixture
    def sample_scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
        )

    def test_digital_metrics_present(self, sample_scenario):
        """Test that digital metrics appear when DigitalConfig is set."""
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            digital=DigitalConfig(adc_enob=12.0, oversampling_ratio=2.5, n_beams=1),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "adc_enob" in metrics
        assert "adc_snr_db" in metrics
        assert "adc_sample_rate_hz" in metrics
        assert "bf_data_rate_gbps" in metrics
        assert "bf_compute_gops" in metrics

    def test_no_digital_config_no_metrics(self, sample_scenario):
        """Without digital config, no digital metrics should appear."""
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "adc_enob" not in metrics
        assert "bf_data_rate_gbps" not in metrics

    def test_processing_margin_with_fpga(self, sample_scenario):
        """Processing margin should appear when fpga_throughput_gops is set."""
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            digital=DigitalConfig(
                adc_enob=12.0,
                fpga_throughput_gops=500.0,
            ),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "processing_margin_db" in metrics
        assert "fpga_utilization_pct" in metrics

    def test_no_processing_margin_without_fpga(self, sample_scenario):
        """No processing margin without fpga_throughput_gops."""
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            digital=DigitalConfig(adc_enob=12.0),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "processing_margin_db" not in metrics
        assert "fpga_utilization_pct" not in metrics

    def test_data_rate_scales_with_elements(self, sample_scenario):
        """bf_data_rate_gbps should increase with more elements."""
        arch_small = Architecture(
            array=ArrayConfig(nx=4, ny=4),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            digital=DigitalConfig(adc_enob=12.0),
        )
        arch_large = Architecture(
            array=ArrayConfig(nx=16, ny=16),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            digital=DigitalConfig(adc_enob=12.0),
        )
        m_small = evaluate_case(arch_small, sample_scenario)
        m_large = evaluate_case(arch_large, sample_scenario)
        assert m_large["bf_data_rate_gbps"] > m_small["bf_data_rate_gbps"]

    def test_adc_snr_matches_enob(self, sample_scenario):
        """ADC SNR should follow 6.02*ENOB + 1.76 formula."""
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            digital=DigitalConfig(adc_enob=14.0),
        )
        metrics = evaluate_case(arch, sample_scenario)
        expected_snr = 6.02 * 14.0 + 1.76
        assert metrics["adc_snr_db"] == pytest.approx(expected_snr)


class TestDigitizationLevels:
    """Tests for element/subarray/analog digitization trades."""

    @pytest.fixture
    def sample_scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=100e6,
            range_m=100e3,
            required_snr_db=10.0,
        )

    def _arch(self, level, **digital_kwargs):
        return Architecture(
            array=ArrayConfig(nx=16, ny=16, max_subarray_nx=8, max_subarray_ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
            digital=DigitalConfig(digitization_level=level, **digital_kwargs),
        )

    def test_channel_counts(self, sample_scenario):
        m_elem = evaluate_case(self._arch("element"), sample_scenario)
        m_sub = evaluate_case(self._arch("subarray"), sample_scenario)
        m_analog = evaluate_case(self._arch("analog"), sample_scenario)

        assert m_elem["n_digital_channels"] == 256
        assert m_sub["n_digital_channels"] == 4  # 16x16 with 8x8 subarrays
        assert m_analog["n_digital_channels"] == 1

    def test_data_rate_scales_with_channels(self, sample_scenario):
        m_elem = evaluate_case(self._arch("element"), sample_scenario)
        m_sub = evaluate_case(self._arch("subarray"), sample_scenario)

        assert m_elem["bf_data_rate_gbps"] == pytest.approx(
            64 * m_sub["bf_data_rate_gbps"], rel=1e-9
        )

    def test_system_dynamic_range_gains_with_channels(self, sample_scenario):
        """Combining N channels adds 10*log10(N) to system dynamic range."""
        import math

        m_elem = evaluate_case(self._arch("element"), sample_scenario)
        assert m_elem["dynamic_range_system_db"] == pytest.approx(
            m_elem["adc_snr_db"] + 10 * math.log10(256)
        )

    def test_jitter_lowers_adc_snr(self, sample_scenario):
        m_ideal = evaluate_case(self._arch("element"), sample_scenario)
        m_jitter = evaluate_case(
            self._arch("element", adc_jitter_ps_rms=1.0, adc_input_freq_hz=10e9),
            sample_scenario,
        )
        assert m_jitter["adc_snr_db"] < m_ideal["adc_snr_db"]
        assert m_jitter["adc_enob_effective"] < m_ideal["adc_enob_effective"]


class TestSearchTimeline:
    """Radar search timeline metrics (scheduling -> detection wiring)."""

    def _scenario(self, **kw):
        from phased_array_systems.scenarios import RadarDetectionScenario

        base = {
            "freq_hz": 10e9,
            "bandwidth_hz": 50e6,
            "range_m": 15e3,
            "target_rcs_dbsm": 10.0,
            "n_pulses": 16,
        }
        base.update(kw)
        return RadarDetectionScenario(**base)

    def _arch(self):
        return Architecture(
            array=ArrayConfig(nx=32, ny=32),
            rf=RFChainConfig(tx_power_w_per_elem=4.0),
        )

    def test_hand_computed_frame_time(self):
        import math

        scn = self._scenario(
            prf_hz=2000.0,
            search_az_extent_deg=90.0,
            search_el_extent_deg=30.0,
            beam_overhead_us=10.0,
            search_frame_time_ms=2000.0,
        )
        m = evaluate_case(self._arch(), scn)

        dwell_us = 16 / 2000.0 * 1e6
        beam_sr = math.radians(m["beamwidth_az_deg"]) * math.radians(m["beamwidth_el_deg"])
        volume_sr = math.radians(90.0) * math.radians(30.0)
        n_pos = math.ceil(volume_sr / beam_sr)
        frame_s = n_pos * (dwell_us + 10.0) / 1e6

        assert m["dwell_time_ms"] == pytest.approx(8.0)
        assert m["n_beam_positions"] == n_pos
        assert m["search_frame_time_s"] == pytest.approx(frame_s, abs=1e-9)
        assert m["search_update_rate_hz"] == pytest.approx(1 / frame_s, rel=1e-9)
        assert m["timeline_occupancy"] == pytest.approx(frame_s * 1000 / 2000.0, rel=1e-9)

    def test_oversubscription_flagged(self):
        """Big volume + long dwell + tight budget -> occupancy > 1."""
        scn = self._scenario(
            prf_hz=500.0,  # 32 ms dwell
            search_az_extent_deg=120.0,
            search_el_extent_deg=60.0,
            search_frame_time_ms=1000.0,
        )
        m = evaluate_case(self._arch(), scn)
        assert m["timeline_occupancy"] > 1.0

    def test_metrics_absent_without_fields(self):
        m = evaluate_case(self._arch(), self._scenario())
        assert "search_update_rate_hz" not in m
        assert "timeline_occupancy" not in m

    def test_larger_array_searches_slower(self):
        """Narrower beams -> more positions -> lower update rate."""
        scn = self._scenario(prf_hz=2000.0, search_az_extent_deg=90.0, search_el_extent_deg=30.0)
        small = Architecture(
            array=ArrayConfig(nx=8, ny=8), rf=RFChainConfig(tx_power_w_per_elem=4.0)
        )
        m_small = evaluate_case(small, scn)
        m_large = evaluate_case(self._arch(), scn)
        assert m_large["search_update_rate_hz"] < m_small["search_update_rate_hz"]


class TestThermalReliabilityCoupling:
    """Feed-forward power -> junction temperature -> Arrhenius derating."""

    def _arch(self, r_th=None, duty_scenario=False, tx_w=2.0):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8),
            rf=RFChainConfig(tx_power_w_per_elem=tx_w, pa_efficiency=0.4),
            reliability=ReliabilityConfig(
                thermal_resistance_c_per_w=r_th,
                ambient_temp_c=25.0,
            ),
        )

    def _scenario(self, duty=1.0):
        from phased_array_systems.scenarios import RadarDetectionScenario

        return RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            duty_cycle=duty,
        )

    def test_junction_temperature_hand_value(self):
        m = evaluate_case(self._arch(r_th=20.0), self._scenario())
        # heat = dc - rf_avg; per element / 64; T_j = 25 + 20 * heat_per_elem
        heat_per_elem = (m["dc_power_w"] - m["rf_avg_power_w"]) / 64
        assert m["junction_temp_c"] == pytest.approx(25.0 + 20.0 * heat_per_elem, abs=1e-9)

    def test_mtbf_decreases_with_duty_cycle(self):
        """More average power -> hotter junction -> shorter MTBF (Arrhenius)."""
        low = evaluate_case(self._arch(r_th=20.0), self._scenario(duty=0.05))
        high = evaluate_case(self._arch(r_th=20.0), self._scenario(duty=1.0))
        assert high["junction_temp_c"] > low["junction_temp_c"]
        assert high["trm_mtbf_hours"] < low["trm_mtbf_hours"]

    def test_static_temperature_unchanged_without_rth(self):
        """R_th unset -> v0.8 behavior: static operating_temp_c, no metric."""
        m = evaluate_case(self._arch(r_th=None), self._scenario())
        assert "junction_temp_c" not in m
        assert "trm_mtbf_hours" in m


class TestTXCascadeIntegration:
    """Tests for TX cascade integration in evaluate_case."""

    @pytest.fixture
    def tx_architecture(self):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(
                tx_power_w_per_elem=1.0,  # 30 dBm at the element
                noise_figure_db=3.0,
                feed_loss_db=1.0,
                tx_stages=[
                    {"name": "driver", "gain_db": 20.0, "nf_db": 5.0, "p1db_dbm": 5.0},
                    {"name": "pa", "gain_db": 13.0, "nf_db": 8.0, "p1db_dbm": 20.0},
                ],
            ),
            cost=CostConfig(cost_per_elem_usd=100.0),
        )

    @pytest.fixture
    def sample_scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
        )

    def test_tx_cascade_metrics_present(self, tx_architecture, sample_scenario):
        metrics = evaluate_case(tx_architecture, sample_scenario)
        for key in (
            "tx_cascade_gain_db",
            "tx_cascade_op1db_dbm",
            "tx_cascade_ip1db_dbm",
            "tx_min_p1db_headroom_db",
            "tx_p1db_binding_stage",
            "tx_compressed",
        ):
            assert key in metrics

    def test_tx_gain_is_sum(self, tx_architecture, sample_scenario):
        metrics = evaluate_case(tx_architecture, sample_scenario)
        assert metrics["tx_cascade_gain_db"] == pytest.approx(33.0)

    def test_tx_headroom_hand_computed(self, tx_architecture, sample_scenario):
        """30 dBm out through 33 dB gain -> -3 dBm chain input.
        driver: level 17 vs OP1dB 25 -> headroom 8
        pa: level 30 vs OP1dB 33 -> headroom 3 (binds)."""
        metrics = evaluate_case(tx_architecture, sample_scenario)
        assert metrics["tx_min_p1db_headroom_db"] == pytest.approx(3.0)
        assert metrics["tx_p1db_binding_stage"] == "pa"
        assert metrics["tx_compressed"] is False

    def test_no_tx_stages_no_tx_metrics(self, sample_scenario):
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0, noise_figure_db=3.0),
            cost=CostConfig(cost_per_elem_usd=100.0),
        )
        metrics = evaluate_case(arch, sample_scenario)
        assert "tx_cascade_gain_db" not in metrics

    def test_backoff_shifts_operating_point(self, tx_architecture, sample_scenario):
        """3 dB scenario backoff lowers the drive level, so headroom grows
        by exactly 3 dB."""
        backed_off = CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
            tx_backoff_db=3.0,
        )
        m0 = evaluate_case(tx_architecture, sample_scenario)
        m3 = evaluate_case(tx_architecture, backed_off)
        assert m3["tx_min_p1db_headroom_db"] - m0["tx_min_p1db_headroom_db"] == pytest.approx(3.0)


class TestDACIntegration:
    """Tests for the TX digital (DAC) path in evaluate_case."""

    def _arch(self, **digital_kwargs):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0, noise_figure_db=3.0),
            cost=CostConfig(cost_per_elem_usd=100.0),
            digital=DigitalConfig(digitization_level="element", **digital_kwargs),
        )

    def _scenario(self):
        return CommsLinkScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=100e3,
            required_snr_db=10.0,
        )

    def test_bits_per_sample_uses_physical_bits(self):
        """ENOB 11 -> 13 physical bits in each of I and Q, not int(11)."""
        arch = self._arch(adc_enob=11.0)
        assert arch.digital.adc_bits_physical == 13
        m = evaluate_case(arch, self._scenario())
        # Data rate scales linearly in bits/sample; verify against an
        # explicit adc_bits that matches the derived value
        arch_explicit = self._arch(adc_enob=11.0, adc_bits=13)
        m_explicit = evaluate_case(arch_explicit, self._scenario())
        assert m["bf_data_rate_gbps"] == m_explicit["bf_data_rate_gbps"]

    def test_data_rate_hand_value(self):
        """64 channels * 25 MS/s * 12 bits * 2 (I and Q) * 1.25 overhead = 48 Gbps."""
        m = evaluate_case(
            self._arch(adc_enob=10.0, adc_bits=12, dac_enob=10.0, dac_bits=12), self._scenario()
        )
        assert m["adc_sample_rate_hz"] == pytest.approx(25e6)
        assert m["bf_data_rate_gbps"] == pytest.approx(64 * 25e6 * 12 * 2 * 1.25 / 1e9)
        assert m["tx_bf_data_rate_gbps"] == pytest.approx(48.0)

    def test_explicit_adc_bits_override(self):
        m16 = evaluate_case(self._arch(adc_enob=11.0, adc_bits=16), self._scenario())
        m13 = evaluate_case(self._arch(adc_enob=11.0, adc_bits=13), self._scenario())
        assert m16["bf_data_rate_gbps"] == pytest.approx(m13["bf_data_rate_gbps"] * 16.0 / 13.0)

    def test_no_dac_no_dac_metrics(self):
        m = evaluate_case(self._arch(), self._scenario())
        assert "dac_operating_power_dbm" not in m
        assert "tx_bf_data_rate_gbps" not in m
        assert m["dac_power_w"] == 0.0

    def test_dac_metrics_present(self):
        m = evaluate_case(self._arch(dac_enob=10.0), self._scenario())
        # 6.02*10 + 1.76 = 61.96 dB SNR; 0 dBm full scale - 6 dB backoff
        assert m["dac_snr_db"] == pytest.approx(61.96)
        assert m["dac_operating_power_dbm"] == pytest.approx(-6.0)
        assert m["tx_bf_data_rate_gbps"] > 0
        assert m["dac_power_w"] > 0

    def test_dac_power_joins_dc_budget(self):
        m_no_dac = evaluate_case(self._arch(), self._scenario())
        m_dac = evaluate_case(self._arch(dac_enob=10.0), self._scenario())
        assert m_dac["dc_power_w"] - m_no_dac["dc_power_w"] == pytest.approx(m_dac["dac_power_w"])

    def test_dac_power_walden_hand_value(self):
        """64 channels * 100 fJ * 2^10 * 25 MHz = 0.16384 W."""
        m = evaluate_case(self._arch(dac_enob=10.0), self._scenario())
        assert m["dac_power_w"] == pytest.approx(64 * 100e-15 * 2**10 * 25e6)

    def test_tx_rate_mirrors_rx_at_equal_bits(self):
        """Same ENOB both directions -> same stream rate."""
        m = evaluate_case(self._arch(adc_enob=10.0, dac_enob=10.0), self._scenario())
        assert m["tx_bf_data_rate_gbps"] == pytest.approx(m["bf_data_rate_gbps"])


class TestScanBroadeningAppliedOnce:
    """The antenna model reports beamwidths at the scan angle; the track block
    must consume them, not broaden them again.

    Until v0.15.0 evaluate_case multiplied both principal planes by 1/cos(phi)
    on top of what the pattern path had already measured, so azimuth carried
    the factor squared (4x at a 75 degree scan) and elevation carried one it
    has no physical source for, since the scan is azimuth-only. Because the
    analytical fallback emitted broadside widths, the size of the error also
    depended on whether the pattern backend happened to be installed.
    """

    @staticmethod
    def _arch():
        return Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5, scan_limit_deg=75.0),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3, noise_figure_db=3.0),
        )

    @staticmethod
    def _scenario(scan_angle_deg: float):
        return RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            n_pulses=64,
            prf_hz=5000.0,
            integration_type="coherent",
            track_revisit_s=1.0,
            target_accel_max_ms2=40.0,
            scan_angle_deg=scan_angle_deg,
        )

    def test_angle_sigma_is_consistent_with_the_reported_beamwidth(self):
        """The regression test for the double count, and the reason it is
        stated this way: sigma_angle must be exactly what angle_sigma_deg
        returns for the beamwidth the same run reports. Any second broadening
        applied anywhere in between breaks this identity."""
        from phased_array_systems.models.radar.tracking import angle_sigma_deg

        for scan in (0.0, 30.0, 60.0):
            m = evaluate_case(self._arch(), self._scenario(scan))
            for axis in ("az", "el"):
                expected = angle_sigma_deg(m["snr_measurement_db"], m[f"beamwidth_{axis}_deg"], 1.6)
                assert m[f"sigma_angle_{axis}_deg"] == pytest.approx(expected, rel=1e-12)

    def test_azimuth_broadens_once_with_scan(self):
        """1/cos(60) = 2.0, not 4.0. Held to 10% because the element pattern
        interacts weakly with the steered azimuth cut."""
        broadside = evaluate_case(self._arch(), self._scenario(0.0))
        scanned = evaluate_case(self._arch(), self._scenario(60.0))
        ratio = scanned["beamwidth_az_deg"] / broadside["beamwidth_az_deg"]
        assert ratio == pytest.approx(2.0, rel=0.1)

    def test_elevation_does_not_broaden_with_azimuth_scan(self):
        """The width is measured along the steered beam's ridge, which for an
        unimpaired array is the broadside width at any azimuth scan. Held to 2%
        as the original regression bound."""
        broadside = evaluate_case(self._arch(), self._scenario(0.0))
        scanned = evaluate_case(self._arch(), self._scenario(60.0))
        assert scanned["beamwidth_el_deg"] == pytest.approx(broadside["beamwidth_el_deg"], rel=0.02)

    def test_broadside_keys_are_scan_invariant(self):
        """What the search timeline consumes: the beam tiles the whole volume,
        so its footprint cannot be pinned to one scan angle."""
        broadside = evaluate_case(self._arch(), self._scenario(0.0))
        scanned = evaluate_case(self._arch(), self._scenario(60.0))
        for key in ("beamwidth_az_broadside_deg", "beamwidth_el_broadside_deg"):
            assert scanned[key] == pytest.approx(broadside[key], rel=0.02)

    def test_nan_beamwidth_falls_back_instead_of_raising(self):
        """compute_beamwidth returns NaN when a pattern never crosses -3 dB.
        NaN is truthy, so `float(value or 5.0)` passed it straight through and
        every downstream guard is a `<= 0` comparison it also slips past; it
        used to surface as "alpha must satisfy 0 <= alpha < 1", which names
        nothing that went wrong. The full fallback order is pinned in
        TestBeamwidthResolution."""
        from phased_array_systems.models.antenna.beamwidths import resolve_beamwidths

        az, el, fallback = resolve_beamwidths(
            {"beamwidth_az_deg": float("nan"), "beamwidth_el_deg": 2.0},
            at_scan=True,
            scan_angle_deg=0.0,
            analytic_broadside=(1.25, 9.0),
        )
        assert (az, el, fallback) == (1.25, 2.0, True)


class TestMeasurementSnrIsNotTheDetectionSnr:
    @staticmethod
    def _case(cfar_type):
        arch = Architecture(
            array=ArrayConfig(nx=32, ny=32, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3, noise_figure_db=3.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            n_pulses=64,
            prf_hz=5000.0,
            integration_type="coherent",
            track_revisit_s=1.0,
            target_accel_max_ms2=40.0,
            cfar_type=cfar_type,
        )
        return evaluate_case(arch, scenario)

    def test_cfar_loss_moves_detection_but_not_measurement(self):
        """A CFAR loss is a threshold penalty, not a reduction in received
        power, so it belongs in the detection margin and nowhere near
        sigma = dR / sqrt(2 SNR). Selecting a detector used to inflate every
        measurement sigma and flip monopulse_snr_ok."""
        plain = self._case("none")
        cfar = self._case("CA")
        assert cfar["cfar_loss_db"] > 0
        assert cfar["snr_integrated_db"] < plain["snr_integrated_db"]
        assert cfar["snr_measurement_db"] == pytest.approx(plain["snr_measurement_db"])
        assert cfar["sigma_range_m"] == pytest.approx(plain["sigma_range_m"])
        assert cfar["sigma_crossrange_az_m"] == pytest.approx(plain["sigma_crossrange_az_m"])

    def test_measurement_snr_is_the_integrated_snr_before_cfar(self):
        plain = self._case("none")
        assert plain["snr_measurement_db"] == pytest.approx(plain["snr_integrated_db"])


class TestRadarScanLoss:
    """Scan loss enters the radar equation once per antenna pass, not twice."""

    def test_snr_drops_by_two_way_scan_loss(self):
        from phased_array_systems.scenarios import RadarDetectionScenario

        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=2.0),
        )

        def run(scan_deg):
            scenario = RadarDetectionScenario(
                freq_hz=10e9,
                bandwidth_hz=50e6,
                range_m=20e3,
                target_rcs_dbsm=0.0,
                scan_angle_deg=scan_deg,
            )
            return evaluate_case(arch, scenario)

        boresight, scanned = run(0.0), run(60.0)
        scan_loss = scanned["scan_loss_db"]
        assert scan_loss == pytest.approx(3.0103, abs=1e-3)  # 10*log10(1/cos 60°)
        # The radar gain is the antenna's scanned gain, with no second scan-loss term
        assert scanned["g_ant_db"] == pytest.approx(scanned["g_peak_db"])
        # Gain appears on transmit and receive: SNR drops by 2x the one-way loss
        drop = boresight["snr_single_pulse_db"] - scanned["snr_single_pulse_db"]
        assert drop == pytest.approx(2 * scan_loss, abs=0.01)


class TestBroadsideWidthsExcludeImpairments:
    """Both broadside keys describe the array's nominal tiling footprint.

    They are measured from the clean taper, so neither carries phase
    quantization or element failures. Aliasing the elevation key to the
    steered, impaired width would have put a clean azimuth width and an
    impaired elevation width inside one solid angle.
    """

    @staticmethod
    def _metrics(phase_bits=None):
        arch = Architecture(
            array=ArrayConfig(
                nx=32,
                ny=32,
                dx_lambda=0.5,
                dy_lambda=0.5,
                taper_type="taylor",
                phase_bits=phase_bits,
            ),
            rf=RFChainConfig(tx_power_w_per_elem=10.0, pa_efficiency=0.3, noise_figure_db=3.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=10e6,
            range_m=50e3,
            target_rcs_dbsm=0.0,
            scan_angle_deg=45.0,
        )
        return evaluate_case(arch, scenario)

    def test_quantization_does_not_move_either_broadside_width(self):
        clean = self._metrics()
        coarse = self._metrics(phase_bits=2)
        for key in ("beamwidth_az_broadside_deg", "beamwidth_el_broadside_deg"):
            assert coarse[key] == pytest.approx(clean[key], rel=1e-12), key

    def test_the_two_planes_agree_on_a_square_array(self):
        """A square array with a separable taper has the same nominal footprint
        in both planes; if one key were impaired and the other clean, or one
        scanned and the other not, they would not."""
        metrics = self._metrics(phase_bits=3)
        assert metrics["beamwidth_az_broadside_deg"] == pytest.approx(
            metrics["beamwidth_el_broadside_deg"], rel=1e-9
        )


class TestElevationWidthIsMeasuredAlongTheRidge:
    """The scanned elevation width is measured along the steered beam's -3 dB
    ridge, u = sin(theta_s), with v = sin(e) swept over [-1, 1] and the element
    pattern taken as on the broadside elevation cut.

    For an unimpaired array this is the broadside width at any azimuth scan,
    which is what monopulse elevation accuracy and the clutter cell depend on.
    Three earlier cuts measured something else. phi = 90 passes through
    broadside and returned NaN at a 30-degree scan. The same ridge traced in
    visible space lost its window near endfire. The great circle through the
    beam and the y axis leaves the ridge, so a fan beam read narrow from modest
    scans: 32x4 at 0.85x broadside at 60 degrees, 16x2 at 0.81x at 30.
    """

    @staticmethod
    def _metrics(nx, ny, scan_deg, **array_kwargs):
        arch = Architecture(
            array=ArrayConfig(nx=nx, ny=ny, dx_lambda=0.5, dy_lambda=0.5, **array_kwargs),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=30e3,
            target_rcs_dbsm=0.0,
            scan_angle_deg=scan_deg,
        )
        return evaluate_case(arch, scenario)

    @pytest.mark.parametrize(("nx", "ny", "scan"), [(32, 4, 60.0), (16, 2, 30.0), (32, 4, 30.0)])
    def test_fan_beam_keeps_its_broadside_elevation_width(self, nx, ny, scan):
        metrics = self._metrics(nx, ny, scan)
        assert metrics["beamwidth_el_deg"] == pytest.approx(
            metrics["beamwidth_el_broadside_deg"], rel=1e-6
        )

    def test_wide_elevation_beam_at_high_scan_is_finite(self):
        """16x2 with an isotropic element at 70 degrees: the visible-space
        ridge cut never reached -3 dB inside its +/-20 degree window."""
        metrics = self._metrics(16, 2, 70.0, element_cos_exp=0.0)
        assert math.isfinite(metrics["beamwidth_el_deg"])

    def test_square_taylor_array_holds_its_broadside_width_near_endfire(self):
        metrics = self._metrics(16, 16, 75.0, taper_type="taylor")
        assert metrics["beamwidth_el_deg"] == pytest.approx(
            metrics["beamwidth_el_broadside_deg"], rel=1e-6
        )

    def test_small_array_at_grazing_scan_keeps_its_elevation_beam(self):
        """2x2 at 89 degrees: the visible-space cut's window was +/-1 degree,
        so it reported 1.6 degrees for a 52-degree beam."""
        metrics = self._metrics(2, 2, 89.0)
        assert metrics["beamwidth_el_deg"] == pytest.approx(
            metrics["beamwidth_el_broadside_deg"], rel=1e-6
        )

    def test_broadside_is_unchanged(self):
        metrics = self._metrics(32, 32, 0.0, taper_type="taylor")
        assert metrics["beamwidth_el_deg"] == pytest.approx(
            metrics["beamwidth_el_broadside_deg"], rel=1e-9
        )

    def test_impairments_still_reach_the_scanned_width(self):
        """The ridge cut uses the steered, impaired weights; copying the
        broadside width would drop element failures and quantization."""
        from phased_array_systems.models.antenna.adapter import PhasedArrayAdapter

        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9, bandwidth_hz=1e6, range_m=30e3, target_rcs_dbsm=0.0, scan_angle_deg=45.0
        )
        impaired = PhasedArrayAdapter().evaluate(
            arch, scenario, {"failure_rate": 0.3, "meta.seed": 7}
        )
        assert impaired["beamwidth_el_deg"] != pytest.approx(
            impaired["beamwidth_el_broadside_deg"], rel=1e-3
        )


class TestUnusableBeamwidthsFallBackVisibly:
    """A NaN, infinite, zero or missing antenna width is replaced by the best
    available estimate, and ``beamwidth_fallback_used`` says so.

    It used to become a fixed 5-degree beam in the track block, which is a
    plausible width for a 20x20 array and so looks like a real answer, and to
    reach RadarModel's clutter cell unguarded, where NaN made rain clutter
    vanish.
    """

    @staticmethod
    def _run(monkeypatch, el_override):
        """Evaluate with the adapter's scanned elevation width replaced."""
        from phased_array_systems import evaluate as evaluate_module

        real = evaluate_module.PhasedArrayAdapter.evaluate

        def patched(self, arch, scenario, context):
            metrics = dict(real(self, arch, scenario, context))
            metrics["beamwidth_el_deg"] = el_override(metrics)
            return metrics

        monkeypatch.setattr(evaluate_module.PhasedArrayAdapter, "evaluate", patched)
        arch = Architecture(
            array=ArrayConfig(nx=16, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=30e3,
            target_rcs_dbsm=10.0,
            n_pulses=10,
            prf_hz=2000.0,
            clutter_type="rain",
            rain_rate_mm_hr=10.0,
            scan_angle_deg=30.0,
            target_accel_max_ms2=40.0,
            track_revisit_s=1.0,
        )
        return evaluate_case(arch, scenario)

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0.0, -1.0])
    def test_track_and_clutter_use_the_broadside_elevation_width(self, monkeypatch, bad):
        reference = self._run(monkeypatch, lambda m: m["beamwidth_el_broadside_deg"])
        degraded = self._run(monkeypatch, lambda m: bad)
        assert degraded["sigma_angle_el_deg"] == pytest.approx(reference["sigma_angle_el_deg"])
        assert degraded["scr_db"] == pytest.approx(reference["scr_db"])
        assert degraded["beamwidth_fallback_used"] is True
        assert reference["beamwidth_fallback_used"] is False


class TestBeamwidthResolution:
    """The lookup the track block, the search timeline and RadarModel share."""

    ANALYTIC = (6.0, 12.0)

    def _resolve(self, metrics, at_scan, scan_deg=60.0):
        from phased_array_systems.models.antenna.beamwidths import resolve_beamwidths

        return resolve_beamwidths(
            metrics, at_scan=at_scan, scan_angle_deg=scan_deg, analytic_broadside=self.ANALYTIC
        )

    def test_scanned_keys_win_for_a_scanned_consumer(self):
        metrics = {
            "beamwidth_az_deg": 8.0,
            "beamwidth_el_deg": 9.0,
            "beamwidth_az_broadside_deg": 2.0,
            "beamwidth_el_broadside_deg": 3.0,
        }
        assert self._resolve(metrics, at_scan=True) == (8.0, 9.0, False)

    def test_broadside_keys_win_for_the_timeline(self):
        metrics = {
            "beamwidth_az_deg": 8.0,
            "beamwidth_el_deg": 9.0,
            "beamwidth_az_broadside_deg": 2.0,
            "beamwidth_el_broadside_deg": 3.0,
        }
        assert self._resolve(metrics, at_scan=False) == (2.0, 3.0, False)

    def test_scanned_azimuth_is_rebuilt_from_broadside_with_one_cosine(self):
        az, el, fallback = self._resolve(
            {"beamwidth_az_broadside_deg": 2.0, "beamwidth_el_broadside_deg": 3.0}, at_scan=True
        )
        assert az == pytest.approx(4.0, rel=5e-3)  # 2 / cos(60), to first order
        assert el == 3.0
        assert fallback is True

    def test_broadside_azimuth_is_rebuilt_from_the_scanned_width(self):
        az, el, fallback = self._resolve(
            {"beamwidth_az_deg": 4.0, "beamwidth_el_deg": 3.0}, at_scan=False
        )
        assert az == pytest.approx(2.0, rel=5e-3)  # 4 * cos(60), to first order
        assert el == 3.0
        assert fallback is True

    def test_analytic_widths_are_the_last_resort(self):
        az, el, fallback = self._resolve({}, at_scan=True)
        assert az == pytest.approx(12.0, rel=0.02)  # 6 / cos(60), to first order
        assert el == 12.0
        assert fallback is True
        assert self._resolve({}, at_scan=False) == (6.0, 12.0, True)

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0.0, -2.0, "wide", True])
    def test_unusable_values_are_skipped(self, bad):
        metrics = {
            "beamwidth_az_deg": bad,
            "beamwidth_el_deg": 9.0,
            "beamwidth_az_broadside_deg": 2.0,
        }
        az, el, fallback = self._resolve(metrics, at_scan=True)
        assert az == pytest.approx(4.0, rel=5e-3)
        assert el == 9.0
        assert fallback is True


class TestCommsScanStopsShortOfEndfire:
    def test_endfire_scan_is_rejected(self):
        """Matches RadarDetectionScenario: at 90 degrees the projected
        aperture vanishes, the analytic path gives an infinite azimuth width
        and the elevation cut has no extent."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            CommsLinkScenario(
                freq_hz=10e9,
                bandwidth_hz=10e6,
                range_m=100e3,
                required_snr_db=10.0,
                scan_angle_deg=90.0,
            )


class TestScanBroadeningStaysBoundedNearEndfire:
    """The 1/cos(scan) law (Curry Eq. 8.9) has no bound: at 85 degrees it gives
    a 16x16 array a 73-degree azimuth beam. The beam's sine-space extent is
    what is scan-invariant, so the fallback and the analytical path map it back
    to angle with arcsin, which agrees with 1/cos at moderate scan and stays
    finite at endfire."""

    def test_matches_curry_at_moderate_scan(self):
        from phased_array_systems.models.antenna.beamwidths import scan_broadened_width_deg

        assert scan_broadened_width_deg(2.0, 30.0) == pytest.approx(
            2.0 / math.cos(math.radians(30.0)), rel=1e-3
        )

    def test_bounded_near_endfire(self):
        from phased_array_systems.models.antenna.beamwidths import scan_broadened_width_deg

        assert scan_broadened_width_deg(6.35, 85.0) < 25.0

    @pytest.mark.parametrize("scan", [90.0, 120.0, -60.0])
    def test_fallback_stays_finite_and_positive_at_any_scan(self, scan):
        """model_copy and setattr skip the scenario's lt=90 bound."""
        from phased_array_systems.models.antenna.beamwidths import resolve_beamwidths

        az, el, _ = resolve_beamwidths(
            {}, at_scan=True, scan_angle_deg=scan, analytic_broadside=(6.35, 6.35)
        )
        assert 0 < az <= 180.0
        assert 0 < el <= 180.0

    def test_analytical_path_is_bounded_near_endfire(self):
        from phased_array_systems.models.antenna.adapter import PhasedArrayAdapter

        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9, bandwidth_hz=1e6, range_m=30e3, target_rcs_dbsm=0.0, scan_angle_deg=85.0
        )
        metrics = PhasedArrayAdapter()._evaluate_analytical(arch, scenario, 85.0)
        assert metrics["beamwidth_az_deg"] < 25.0


class TestScanConversionsInvertEachOther:
    @pytest.mark.parametrize("broadside", [2.0, 6.33, 20.0, 60.0, 120.0])
    @pytest.mark.parametrize("scan", [0.0, 30.0, 60.0, 85.0, 89.9])
    def test_round_trip(self, broadside, scan):
        """The inverse placed the scanned edges symmetrically about the scan
        angle; the forward map is asymmetric, so at 85 degrees a 6.33-degree
        beam came back as 1.92."""
        from phased_array_systems.models.antenna.beamwidths import (
            broadside_width_from_scanned_deg,
            scan_broadened_width_deg,
        )

        scanned = scan_broadened_width_deg(broadside, scan)
        assert broadside_width_from_scanned_deg(scanned, scan) == pytest.approx(broadside, rel=1e-9)

    def test_beam_wider_than_a_hemisphere_is_returned_unchanged(self):
        """0.886/(N d) passes 180 degrees for N d < 0.28 wavelengths, where
        sin(width/2) is no longer monotonic: 338 degrees became 22."""
        from phased_array_systems.models.antenna.beamwidths import scan_broadened_width_deg

        assert scan_broadened_width_deg(338.0, 0.0) == 338.0
        assert scan_broadened_width_deg(338.0, 45.0) == 338.0


@pytest.mark.parametrize("name", ["scan_broadened_width_deg", "broadside_width_from_scanned_deg"])
def test_width_conversions_propagate_nan(name):
    """min and max return their first argument against NaN, so NaN came back
    as 180 or 0 degrees."""
    from phased_array_systems.models.antenna import beamwidths

    assert math.isnan(getattr(beamwidths, name)(float("nan"), 30.0))
