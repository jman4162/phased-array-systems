"""Radar detection scenario definition."""

import math
from typing import Literal

from pydantic import Field, computed_field, model_validator

from phased_array_systems.constants import C_LIGHT
from phased_array_systems.scenarios.base import ScenarioBase

ClutterType = Literal["none", "sea", "ground", "rain"]
TerrainType = Literal["rural", "urban", "forest", "desert", "wetland"]
CFARType = Literal["none", "CA", "OS", "GO", "SO"]
PolarizationType = Literal["HH", "VV", "HV"]


class RadarDetectionScenario(ScenarioBase):
    """Scenario for radar detection analysis.

    Defines the operating conditions for monostatic radar detection,
    including target characteristics, detection requirements, pulse
    integration parameters, clutter environment, and propagation effects.

    Attributes:
        freq_hz: Operating frequency (Hz)
        bandwidth_hz: Signal bandwidth (Hz)
        range_m: Target range (meters)
        target_rcs_dbsm: Target radar cross section (dBsm)
        rx_noise_temp_k: Antenna noise temperature (K); the receiver adds its
            own noise through RFChainConfig.noise_figure_db
        pfa: Probability of false alarm
        pd_required: Required probability of detection
        n_pulses: Number of pulses integrated
        scan_angle_deg: Beam scan angle from boresight (degrees)
        integration_type: Coherent or non-coherent integration
        clutter_type: Type of clutter environment
        sea_state: Sea state for sea clutter (0-6 Douglas scale)
        terrain_type: Terrain type for ground clutter
        rain_rate_mm_hr: Rain rate for rain clutter/attenuation
        grazing_angle_deg: Grazing angle for clutter calculations
        antenna_height_m: Antenna height above surface
        target_height_m: Target height above surface
        polarization: Antenna polarization
        cfar_type: CFAR detector type
        cfar_ref_cells: Number of CFAR reference cells
        cfar_guard_cells: Number of CFAR guard cells
        mti_n_pulse: Binomial MTI canceller length; enables clutter suppression
        clutter_velocity_std_ms: Clutter Doppler spread in velocity (m/s)
        mti_improvement_limit_db: System-limited ceiling on the MTI improvement factor
        target_radial_velocity_ms: Target radial velocity; enables blind-speed awareness
        target_accel_max_ms2: Max target acceleration; enables track metrics
        track_revisit_s: Track revisit interval (defaults to search frame time)
        monopulse_slope: Monopulse difference-pattern slope k_m
        range_resolution_alpha: Range resolution degradation factor
        include_atmos_loss: Include atmospheric attenuation
        temperature_c: Ambient temperature for atmos model
        humidity_pct: Relative humidity for atmos model
    """

    bandwidth_hz: float = Field(gt=0, description="Signal bandwidth (Hz)")
    range_m: float = Field(gt=0, description="Target range (m)")
    target_rcs_dbsm: float = Field(description="Target RCS (dBsm)")
    rx_noise_temp_k: float = Field(default=290.0, gt=0, description="Antenna noise temperature (K)")
    pfa: float = Field(default=1e-6, gt=0, lt=1, description="Probability of false alarm")
    pd_required: float = Field(
        default=0.9, gt=0, lt=1, description="Required probability of detection"
    )
    n_pulses: int = Field(default=1, ge=1, description="Number of pulses integrated")
    swerling: Literal[0, 1, 2, 3, 4] = Field(
        default=0, description="Swerling target fluctuation model (0 = non-fluctuating)"
    )
    duty_cycle: float = Field(
        default=1.0, gt=0, le=1, description="Transmit duty cycle (avg/peak power ratio)"
    )
    scan_angle_deg: float = Field(
        default=0.0,
        ge=0,
        lt=90,
        description="Scan angle from boresight (deg); < 90, an endfire beam has no aperture",
    )
    integration_type: Literal["coherent", "noncoherent"] = Field(
        default="noncoherent", description="Integration type"
    )

    # Clutter parameters
    clutter_type: ClutterType = Field(default="none", description="Type of clutter environment")
    sea_state: int = Field(default=3, ge=0, le=6, description="Sea state (0-6 Douglas scale)")
    terrain_type: TerrainType = Field(
        default="rural", description="Terrain type for ground clutter"
    )
    rain_rate_mm_hr: float = Field(default=0.0, ge=0, description="Rain rate (mm/hour)")
    grazing_angle_deg: float | None = Field(
        default=None,
        ge=0.1,
        le=90,
        description="Grazing angle (deg). If None, computed from geometry.",
    )
    antenna_height_m: float = Field(
        default=10.0, ge=0, description="Antenna height above surface (m)"
    )
    target_height_m: float = Field(default=0.0, ge=0, description="Target height above surface (m)")
    polarization: PolarizationType = Field(default="HH", description="Antenna polarization")

    # CFAR parameters
    cfar_type: CFARType = Field(default="none", description="CFAR detector type")
    cfar_ref_cells: int = Field(default=16, ge=2, description="Number of CFAR reference cells")
    cfar_guard_cells: int = Field(
        default=2, ge=0, description="Number of CFAR guard cells per side"
    )

    # Search timeline parameters (all set -> timeline metrics are computed)
    prf_hz: float | None = Field(
        default=None, gt=0, description="Pulse repetition frequency (Hz); dwell = n_pulses/PRF"
    )
    search_az_extent_deg: float | None = Field(
        default=None, gt=0, le=360, description="Search volume azimuth extent (deg)"
    )
    search_el_extent_deg: float | None = Field(
        default=None, gt=0, le=90, description="Search volume elevation extent (deg)"
    )
    beam_overhead_us: float = Field(
        default=0.0, ge=0, description="Beam-switching overhead per position (us)"
    )
    search_frame_time_ms: float | None = Field(
        default=None,
        gt=0,
        description="Allotted search frame budget (ms); sets timeline_occupancy",
    )

    # MTI clutter suppression (mti_n_pulse set -> improvement factor applied)
    mti_n_pulse: int | None = Field(
        default=None,
        ge=2,
        description=(
            "Binomial MTI canceller length (2=two-pulse, 3=three-pulse); needs prf_hz. "
            "Upper-bounded by the improvement-factor model's validated domain "
            "(MAX_VALIDATED_N_PULSE); real cancellers are 2 to 4 pulses"
        ),
    )
    clutter_velocity_std_ms: float = Field(
        default=0.322,
        ge=0,
        description="Clutter Doppler spread as velocity std dev (m/s); ~0.32 = wooded hills",
    )
    mti_improvement_limit_db: float | None = Field(
        default=60.0,
        gt=0,
        allow_inf_nan=False,
        description=(
            "System-limited MTI improvement ceiling (dB). The canceller model is "
            "unbounded and passes 200 dB for a narrow spectrum and a long canceller; "
            "real MTI is held to roughly 30-60 dB by transmitter stability, phase "
            "noise and converter dynamic range, none of which this model represents. "
            "None disables the cap"
        ),
    )
    target_radial_velocity_ms: float | None = Field(
        default=None,
        allow_inf_nan=False,
        description=(
            "Target radial velocity (m/s). When set, the canceller is credited its "
            "actual response at the target Doppler instead of the Doppler-averaged "
            "gain, so a target at a blind speed is not credited with being detected"
        ),
    )

    # Track accuracy parameters (target_accel_max_ms2 set -> track metrics computed)
    target_accel_max_ms2: float | None = Field(
        default=None,
        gt=0,
        description=(
            "Max target acceleration (m/s^2); set to enable track accuracy metrics. "
            "Must be > 0: with no maneuver there is no tracking index, and the "
            "alpha = beta = 0 filter that follows leaves the VRR and lag terms undefined"
        ),
    )
    track_revisit_s: float | None = Field(
        default=None,
        gt=0,
        description="Track revisit interval (s); defaults to the search frame time",
    )
    monopulse_slope: float = Field(
        default=1.6, gt=0, description="Monopulse difference-pattern slope k_m"
    )
    range_resolution_alpha: float = Field(
        default=1.0,
        ge=1.0,
        le=2.0,
        description="Range resolution degradation factor (1=matched filter, 2=heavy windowing)",
    )

    # Propagation parameters
    include_atmos_loss: bool = Field(default=False, description="Include atmospheric attenuation")
    temperature_c: float = Field(default=15.0, description="Ambient temperature (Celsius)")
    humidity_pct: float = Field(default=50.0, ge=0, le=100, description="Relative humidity (%)")

    @model_validator(mode="after")
    def _check_mti_configuration(self) -> "RadarDetectionScenario":
        """Reject an MTI setup that cannot mean what it says.

        These used to be discovered inside ``RadarModel.evaluate`` or not at
        all, which is the wrong place for a configuration error. A missing
        ``prf_hz`` surfaced as a per-case failure that the batch runner recorded
        as bad physics rather than a bad config. A canceller requested without
        clutter, or a target velocity given without a canceller, simply
        vanished: the silent-drop failure that put ``extra="forbid"`` on
        ``ScenarioBase``. Stationary clutter with no improvement ceiling put
        inf in the metrics.
        """
        if self.mti_n_pulse is None:
            if self.target_radial_velocity_ms is not None:
                raise ValueError(
                    "target_radial_velocity_ms is only used by the MTI canceller's "
                    "Doppler response; set mti_n_pulse, or it would be silently ignored"
                )
            # Compared with the default rather than read from model_fields_set:
            # save_config and the sensitivity sweep rebuild scenarios from a
            # full model_dump, which marks every field as set, so a set-field
            # test rejected every radar scenario without a canceller.
            default = type(self).model_fields["mti_improvement_limit_db"].default
            if self.mti_improvement_limit_db != default:
                raise ValueError(
                    "mti_improvement_limit_db caps the MTI canceller's improvement; "
                    "set mti_n_pulse, or it would be silently ignored"
                )
            return self
        # Deferred: models.radar imports this module back through equation.py.
        from phased_array_systems.models.radar.mti import MAX_VALIDATED_N_PULSE

        if self.mti_n_pulse > MAX_VALIDATED_N_PULSE:
            raise ValueError(
                f"mti_n_pulse ({self.mti_n_pulse}) exceeds {MAX_VALIDATED_N_PULSE}, the largest "
                "canceller the improvement-factor numerics are validated for: above it the "
                "residue evaluation cancels and reports a spurious out-of-range error. Real "
                "binomial cancellers are 2 to 4 pulses"
            )
        if self.prf_hz is None:
            raise ValueError(
                "mti_n_pulse requires prf_hz: the clutter spectrum is only "
                "defined relative to the pulse repetition frequency"
            )
        if self.clutter_type == "none":
            raise ValueError(
                "mti_n_pulse requires a clutter_type other than 'none': there is "
                "nothing for the canceller to suppress, and the requested filter "
                "would be silently ignored"
            )
        if self.mti_improvement_limit_db is None and self.prf_hz is not None:
            from phased_array_systems.models.radar.mti import (
                clutter_spectral_std_hz,
                mti_improvement_factor,
                normalized_clutter_spread_rad,
            )

            sigma_omega = normalized_clutter_spread_rad(
                clutter_spectral_std_hz(self.clutter_velocity_std_ms, self.wavelength_m),
                self.prf_hz,
            )
            if math.isinf(mti_improvement_factor(self.mti_n_pulse, sigma_omega)):
                raise ValueError(
                    f"clutter_velocity_std_ms = {self.clutter_velocity_std_ms} cancels "
                    "perfectly (zero, or small enough that the clutter residue underflows), "
                    "so the MTI improvement is infinite; with mti_improvement_limit_db = None "
                    "nothing caps it and the metrics would carry inf. Set "
                    "mti_improvement_limit_db"
                )
        if self.mti_n_pulse > self.n_pulses:
            raise ValueError(
                f"mti_n_pulse ({self.mti_n_pulse}) exceeds n_pulses ({self.n_pulses}): "
                f"an N-pulse canceller consumes N pulses and returns "
                f"n_pulses - N + 1 outputs, so the dwell cannot support it"
            )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def wavelength_m(self) -> float:
        """Wavelength in meters."""
        return C_LIGHT / self.freq_hz

    @computed_field  # type: ignore[prop-decorator]
    @property
    def target_rcs_m2(self) -> float:
        """Target RCS in square meters."""
        return 10 ** (self.target_rcs_dbsm / 10)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def range_resolution_m(self) -> float:
        """Range resolution in meters (c / 2B)."""
        return C_LIGHT / (2 * self.bandwidth_hz)
