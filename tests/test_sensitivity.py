"""Tests for sensitivity analysis module."""

import pytest

from phased_array_systems.architecture import Architecture, ArrayConfig, RFChainConfig
from phased_array_systems.scenarios import CommsLinkScenario
from phased_array_systems.trades.sensitivity import (
    compute_sensitivity_coefficients,
    oat_sensitivity,
)


@pytest.fixture
def baseline_arch():
    return Architecture(
        array=ArrayConfig(
            nx=8,
            ny=8,
            dx_lambda=0.5,
            dy_lambda=0.5,
            enforce_subarray_constraint=False,
        ),
        rf=RFChainConfig(tx_power_w_per_elem=1.0),
    )


@pytest.fixture
def baseline_scenario():
    return CommsLinkScenario(
        freq_hz=10e9,
        bandwidth_hz=10e6,
        range_m=100e3,
        required_snr_db=10.0,
    )


class TestOATSensitivity:
    """Tests for one-at-a-time sensitivity analysis."""

    def test_basic_sweep(self, baseline_arch, baseline_scenario):
        """Test basic parameter sweep runs without error."""
        param_ranges = {
            "rf.tx_power_w_per_elem": [0.5, 2.0],
        }
        df = oat_sensitivity(
            baseline_arch,
            baseline_scenario,
            param_ranges,
            metric_keys=["g_peak_db", "eirp_dbw"],
            n_steps=3,
        )

        assert len(df) == 3  # 3 steps for 1 parameter
        assert "parameter" in df.columns
        assert "value" in df.columns
        assert "g_peak_db" in df.columns
        assert "eirp_dbw" in df.columns

    def test_multiple_parameters(self, baseline_arch, baseline_scenario):
        """Test sweep with multiple parameters."""
        param_ranges = {
            "rf.tx_power_w_per_elem": [0.5, 2.0],
            "array.dx_lambda": [0.4, 0.6],
        }
        df = oat_sensitivity(
            baseline_arch,
            baseline_scenario,
            param_ranges,
            metric_keys=["g_peak_db"],
            n_steps=3,
        )

        # 3 steps * 2 parameters = 6 rows
        assert len(df) == 6
        assert set(df["parameter"].unique()) == {"rf.tx_power_w_per_elem", "array.dx_lambda"}

    def test_scenario_parameter(self, baseline_arch, baseline_scenario):
        """Test sweeping a scenario parameter."""
        param_ranges = {
            "scenario.range_m": [50e3, 200e3],
        }
        df = oat_sensitivity(
            baseline_arch,
            baseline_scenario,
            param_ranges,
            metric_keys=["link_margin_db"],
            n_steps=3,
        )

        assert len(df) == 3
        # Longer range should reduce link margin
        margins = df.sort_values("value")["link_margin_db"].values
        assert margins[-1] < margins[0]

    def test_tx_power_affects_eirp(self, baseline_arch, baseline_scenario):
        """Higher TX power should increase EIRP monotonically."""
        param_ranges = {
            "rf.tx_power_w_per_elem": [0.5, 5.0],
        }
        df = oat_sensitivity(
            baseline_arch,
            baseline_scenario,
            param_ranges,
            metric_keys=["eirp_dbw"],
            n_steps=5,
        )

        eirp_values = df.sort_values("value")["eirp_dbw"].values
        # Each step should have higher EIRP
        for i in range(len(eirp_values) - 1):
            assert eirp_values[i + 1] > eirp_values[i]


class TestSensitivityCoefficients:
    """Tests for sensitivity coefficient computation."""

    def test_coefficients_computed(self, baseline_arch, baseline_scenario):
        """Test that coefficients are computed correctly."""
        param_ranges = {
            "rf.tx_power_w_per_elem": [0.5, 5.0],
        }
        df = oat_sensitivity(
            baseline_arch,
            baseline_scenario,
            param_ranges,
            metric_keys=["eirp_dbw"],
            n_steps=5,
        )

        coeffs = compute_sensitivity_coefficients(df, metric_keys=["eirp_dbw"])

        assert len(coeffs) == 1
        assert coeffs.iloc[0]["parameter"] == "rf.tx_power_w_per_elem"
        assert coeffs.iloc[0]["metric"] == "eirp_dbw"
        assert coeffs.iloc[0]["sensitivity"] > 0
        assert coeffs.iloc[0]["delta"] > 0

    def test_relative_sensitivity_ranking(self, baseline_arch, baseline_scenario):
        """Test that high-impact parameters rank higher."""
        param_ranges = {
            "rf.tx_power_w_per_elem": [0.1, 10.0],  # 20x range, big impact on EIRP
            "array.dx_lambda": [0.45, 0.55],  # Small range, small impact on EIRP
        }
        df = oat_sensitivity(
            baseline_arch,
            baseline_scenario,
            param_ranges,
            metric_keys=["eirp_dbw"],
            n_steps=5,
        )

        coeffs = compute_sensitivity_coefficients(df, metric_keys=["eirp_dbw"])
        coeffs = coeffs.sort_values("sensitivity", ascending=False)

        # TX power should be more sensitive than element spacing for EIRP
        assert coeffs.iloc[0]["parameter"] == "rf.tx_power_w_per_elem"


class TestSweptCasesAreValidated:
    """A swept value goes back through the model's validators.

    _set_nested_attr used setattr on a deep copy, and validate_assignment is
    off, so a sweep could build exactly the case a validator exists to reject:
    a one-pulse dwell credited with a three-pulse canceller ran to completion.
    """

    def test_dwell_shorter_than_the_canceller_is_skipped(self):
        from phased_array_systems.scenarios import RadarDetectionScenario

        arch = Architecture(
            array=ArrayConfig(nx=16, ny=16, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=10.0),
        )
        scenario = RadarDetectionScenario(
            freq_hz=10e9,
            bandwidth_hz=1e6,
            range_m=30e3,
            target_rcs_dbsm=0.0,
            n_pulses=10,
            prf_hz=400.0,
            mti_n_pulse=3,
            clutter_type="ground",
        )
        with pytest.warns(UserWarning, match=r"scenario\.n_pulses: skipped 2 of 5"):
            df = oat_sensitivity(
                arch,
                scenario,
                {"scenario.n_pulses": [1, 5]},
                metric_keys=["n_pulses_effective"],
            )
        # linspace(1, 5, 5) = 1..5; 1 and 2 cannot carry a 3-pulse canceller
        assert sorted(df["value"]) == [3.0, 4.0, 5.0]
        assert list(df["n_pulses_effective"]) == [1, 2, 3]

    def test_swept_architecture_is_validated(self, baseline_scenario):
        arch = Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
        )
        with pytest.warns(UserWarning, match=r"rf\.pa_efficiency: skipped 1 of 3"):
            df = oat_sensitivity(
                arch, baseline_scenario, {"rf.pa_efficiency": [0.5, 1.5]}, n_steps=3
            )
        # pa_efficiency is bounded le=1: 1.5 evaluates without error (it just
        # reports less DC power than RF out), so only the validator stops it
        assert list(df["value"]) == [0.5, 1.0]


class TestMisspelledSweepParametersAreReported:
    def test_unknown_field_raises(self, baseline_arch, baseline_scenario):
        """Only validation failures are skipped. A typo used to raise from
        setattr; inside the sweep's try block it would vanish, leave an empty
        frame, and crash compute_sensitivity_coefficients with KeyError."""
        with pytest.raises((ValueError, AttributeError), match="nxx"):
            oat_sensitivity(baseline_arch, baseline_scenario, {"array.nxx": [4, 16]})

    def test_unknown_path_raises(self, baseline_arch, baseline_scenario):
        with pytest.raises(AttributeError):
            oat_sensitivity(baseline_arch, baseline_scenario, {"arry.nx": [4, 16]})


class TestRadarScenarioSweepsSurviveTheRebuild:
    def test_scenario_sweep_without_a_canceller_returns_rows(self, baseline_arch):
        """The rebuild marks every field as user-set. A validator that read
        model_fields_set then saw mti_improvement_limit_db as explicitly given
        without a canceller and rejected every sweep point, leaving an empty
        frame (and a KeyError in pasys sensitivity)."""
        from phased_array_systems.scenarios import RadarDetectionScenario

        scenario = RadarDetectionScenario(
            freq_hz=10e9, bandwidth_hz=1e6, range_m=50e3, target_rcs_dbsm=0.0
        )
        df = oat_sensitivity(
            baseline_arch,
            scenario,
            {"scenario.range_m": [40e3, 60e3]},
            metric_keys=["snr_single_pulse_db"],
            n_steps=3,
        )
        assert sorted(df["value"]) == [40e3, 50e3, 60e3]


class TestSkippedSweepPointsAreReported:
    """With the default subarray constraint, nx above 8 must be a multiple of 8."""

    @pytest.fixture
    def constrained_arch(self):
        return Architecture(
            array=ArrayConfig(nx=8, ny=8, dx_lambda=0.5, dy_lambda=0.5),
            rf=RFChainConfig(tx_power_w_per_elem=1.0),
        )

    def test_partly_rejected_sweep_warns_with_a_count(self, constrained_arch, baseline_scenario):
        """array.nx over [4, 16] in 4 steps gives 4, 8, 12, 16; 12 is rejected."""
        with pytest.warns(UserWarning, match=r"array\.nx: skipped 1 of 4"):
            df = oat_sensitivity(
                constrained_arch, baseline_scenario, {"array.nx": [4, 16]}, n_steps=4
            )
        assert sorted(df["value"]) == [4, 8, 16]

    def test_sweep_with_no_valid_points_names_the_parameter(
        self, constrained_arch, baseline_scenario
    ):
        """10, 15, 20, 25, 30 are all rejected. It used to return a frame with
        no columns, and compute_sensitivity_coefficients raised
        KeyError('parameter')."""
        with pytest.raises(ValueError, match=r"array\.nx"), pytest.warns(UserWarning):
            oat_sensitivity(constrained_arch, baseline_scenario, {"array.nx": [10, 30]}, n_steps=5)


class TestSweepsTooThinForACoefficient:
    def test_coefficients_of_a_one_point_sweep_keep_their_columns(self):
        """One valid point per parameter gives no coefficient; the frame used
        to have no columns, so coeffs['metric'] raised KeyError."""
        import pandas as pd

        df = pd.DataFrame([{"parameter": "array.nx", "value": 16.0, "g_peak_db": 20.0}])
        coeffs = compute_sensitivity_coefficients(df)
        assert coeffs.empty
        assert "metric" in coeffs.columns

    def test_empty_parameter_set_returns_an_empty_frame(self, baseline_arch, baseline_scenario):
        assert oat_sensitivity(baseline_arch, baseline_scenario, {}).empty
