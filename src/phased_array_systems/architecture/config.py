"""Architecture configuration models using Pydantic."""

import math
from typing import Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

# Valid power-of-two values for sub-array dimensions
VALID_POWERS_OF_TWO = [2**i for i in range(1, 10)]  # 2, 4, 8, 16, 32, 64, 128, 256, 512


def is_power_of_two(n: int) -> bool:
    """Check if n is a power of two (and >= 2)."""
    return n >= 2 and (n & (n - 1)) == 0


class ArrayConfig(BaseModel):
    """Configuration for the antenna array geometry.

    Attributes:
        geometry: Element lattice. Only "rectangular" is modeled
        nx: Number of elements in x-direction
        ny: Number of elements in y-direction
        dx_lambda: Element spacing in x-direction (wavelengths)
        dy_lambda: Element spacing in y-direction (wavelengths)
        scan_limit_deg: Maximum scan angle from boresight (degrees)
        max_subarray_nx: Maximum elements per sub-array in x (must be power of 2)
        max_subarray_ny: Maximum elements per sub-array in y (must be power of 2)
        enforce_subarray_constraint: Whether to enforce power-of-two sub-array constraint
    """

    geometry: Literal["rectangular", "circular", "triangular"] = "rectangular"
    nx: int = Field(ge=1, description="Number of elements in x-direction")
    ny: int = Field(ge=1, description="Number of elements in y-direction")
    dx_lambda: float = Field(default=0.5, gt=0, description="Element spacing in x (wavelengths)")
    dy_lambda: float = Field(default=0.5, gt=0, description="Element spacing in y (wavelengths)")
    scan_limit_deg: float = Field(
        default=60.0, ge=0, le=90, description="Maximum scan angle (degrees)"
    )

    # Sub-array constraints for practical RF component design (power-of-two)
    max_subarray_nx: int = Field(
        default=8, ge=2, description="Max elements per sub-array in x (must be power of 2)"
    )
    max_subarray_ny: int = Field(
        default=8, ge=2, description="Max elements per sub-array in y (must be power of 2)"
    )
    enforce_subarray_constraint: bool = Field(
        default=True, description="Enforce power-of-two sub-array constraint"
    )

    # Taper configuration
    taper_type: Literal["uniform", "taylor", "chebyshev", "hamming", "cosine", "gaussian"] = Field(
        default="uniform", description="Amplitude taper type"
    )
    taper_sll_db: float = Field(
        default=-30.0, le=-10, description="Target SLL for taper (dB, negative)"
    )

    # Element pattern configuration
    element_cos_exp: float = Field(
        default=1.5, ge=0, description="Cosine exponent for element pattern (0=isotropic)"
    )

    # Impairments
    phase_bits: int | None = Field(
        default=None, ge=1, le=16, description="Phase shifter quantization bits (None=ideal)"
    )

    @field_validator("geometry")
    @classmethod
    def validate_geometry_is_modeled(cls, v: str) -> str:
        """The antenna model builds a rectangular grid whatever this says."""
        if v != "rectangular":
            raise ValueError(
                f"geometry={v!r} is not modeled yet; only 'rectangular' is. It used to "
                "be accepted and evaluated as a rectangular array"
            )
        return v

    @field_validator("max_subarray_nx", "max_subarray_ny")
    @classmethod
    def validate_power_of_two(cls, v: int) -> int:
        """Validate that max sub-array dimensions are powers of two."""
        if not is_power_of_two(v):
            raise ValueError(
                f"max_subarray value {v} must be a power of 2 (valid values: {VALID_POWERS_OF_TWO})"
            )
        return v

    @model_validator(mode="after")
    def validate_subarray_constraints(self) -> "ArrayConfig":
        """Validate that array dimensions result in power-of-two sub-arrays."""
        if not self.enforce_subarray_constraint:
            return self

        # Check x-direction
        if self.nx > self.max_subarray_nx:
            # Must be divisible by max_subarray_nx
            if self.nx % self.max_subarray_nx != 0:
                raise ValueError(
                    f"nx={self.nx} must be divisible by max_subarray_nx={self.max_subarray_nx} "
                    f"for arrays larger than max sub-array size. "
                    f"Set enforce_subarray_constraint=False to disable."
                )
        else:
            # Small array: nx itself must be power of two
            if not is_power_of_two(self.nx):
                raise ValueError(
                    f"nx={self.nx} must be a power of 2 (2, 4, 8, 16, ...) when "
                    f"enforce_subarray_constraint=True. Valid values: {VALID_POWERS_OF_TWO}"
                )

        # Check y-direction
        if self.ny > self.max_subarray_ny:
            # Must be divisible by max_subarray_ny
            if self.ny % self.max_subarray_ny != 0:
                raise ValueError(
                    f"ny={self.ny} must be divisible by max_subarray_ny={self.max_subarray_ny} "
                    f"for arrays larger than max sub-array size. "
                    f"Set enforce_subarray_constraint=False to disable."
                )
        else:
            # Small array: ny itself must be power of two
            if not is_power_of_two(self.ny):
                raise ValueError(
                    f"ny={self.ny} must be a power of 2 (2, 4, 8, 16, ...) when "
                    f"enforce_subarray_constraint=True. Valid values: {VALID_POWERS_OF_TWO}"
                )

        return self

    @property
    def n_elements(self) -> int:
        """Total number of elements in the array."""
        return self.nx * self.ny

    @property
    def subarray_nx(self) -> int:
        """Actual elements per sub-array in x-direction."""
        if self.nx <= self.max_subarray_nx:
            return self.nx
        return self.max_subarray_nx

    @property
    def subarray_ny(self) -> int:
        """Actual elements per sub-array in y-direction."""
        if self.ny <= self.max_subarray_ny:
            return self.ny
        return self.max_subarray_ny

    @property
    def n_subarrays_x(self) -> int:
        """Number of sub-arrays in x-direction."""
        return math.ceil(self.nx / self.max_subarray_nx)

    @property
    def n_subarrays_y(self) -> int:
        """Number of sub-arrays in y-direction."""
        return math.ceil(self.ny / self.max_subarray_ny)

    @property
    def n_subarrays(self) -> int:
        """Total number of sub-arrays."""
        return self.n_subarrays_x * self.n_subarrays_y

    @property
    def elements_per_subarray(self) -> int:
        """Number of elements per sub-array."""
        return self.subarray_nx * self.subarray_ny


class RFChainConfig(BaseModel):
    """Configuration for the RF chain.

    Attributes:
        tx_power_w_per_elem: Transmit power per element (Watts)
        pa_efficiency: Power amplifier efficiency (0-1)
        noise_figure_db: Receiver noise figure (dB)
        n_tx_beams: Number of simultaneous transmit beams. Only 1 is modeled
        feed_loss_db: One-way feed network (beamformer) loss (dB). What it costs
            depends on ``feed_behind_amplifiers``
        feed_behind_amplifiers: Whether the feed network sits behind the element
            amplifiers. None decides from the T/R module description
        system_loss_db: Additional system losses (dB)
    """

    tx_power_w_per_elem: float = Field(gt=0, description="TX power per element (W)")
    rx_power_w_per_elem: float = Field(
        default=0.0, ge=0, description="RX chain DC power per element (LNA, phase shifter, W)"
    )
    pa_efficiency: float = Field(default=0.3, gt=0, le=1, description="PA efficiency (0-1)")
    noise_figure_db: float = Field(default=3.0, ge=0, description="Noise figure (dB)")
    n_tx_beams: int = Field(default=1, ge=1, description="Number of TX beams")
    feed_loss_db: float = Field(default=1.0, ge=0, description="One-way feed network loss (dB)")
    feed_behind_amplifiers: bool | None = Field(
        default=None,
        description=(
            "True: the feed network follows every rx_stages entry on receive and "
            "precedes the PA on transmit, so its loss enters the RX cascade as a last "
            "stage and leaves radiated power alone. False: the feed is passive, so its "
            "loss reduces radiated power and, for radar, the echo too, with its noise. "
            "None: True when rx_stages comes from trm.rx_chain, otherwise False, "
            "except that for radar a trm.tx_chain still puts the feed ahead of the PAs."
        ),
    )
    system_loss_db: float = Field(default=0.0, ge=0, description="Additional system losses (dB)")
    rx_stages: list[dict[str, float | str]] | None = Field(
        default=None,
        description=(
            "RX chain stages of one element channel: list of {name, gain_db, nf_db, "
            "iip3_dbm, p1db_dbm}. Leave out the array's combining gain, which the "
            "antenna gain carries"
        ),
    )
    tx_stages: list[dict[str, float | str]] | None = Field(
        default=None,
        description="TX chain stages (driver to antenna): same shape as rx_stages",
    )
    pa_op1db_dbm_per_elem: float | None = Field(
        default=None,
        description=(
            "Per-element PA output P1dB (dBm). When set, the delivered "
            "per-element power follows a Rapp soft limiter instead of the "
            "commanded tx_power_w_per_elem; None keeps the linear behavior."
        ),
    )
    pa_compression_smoothness: float = Field(
        default=2.0,
        gt=0,
        description="Rapp smoothness parameter for the PA compression model",
    )

    @field_validator("pa_efficiency")
    @classmethod
    def validate_efficiency(cls, v: float) -> float:
        if not 0 < v <= 1:
            raise ValueError("PA efficiency must be between 0 and 1")
        return v

    @field_validator("n_tx_beams")
    @classmethod
    def validate_single_tx_beam(cls, v: int) -> int:
        """No model divides power or aperture between transmit beams."""
        if v != 1:
            raise ValueError(
                f"n_tx_beams={v} is not modeled; only 1 is. It used to be accepted and "
                "ignored. For receive or digital beams use DigitalConfig.n_beams"
            )
        return v

    @field_validator("rx_stages", "tx_stages")
    @classmethod
    def validate_stages(
        cls, v: list[dict[str, float | str]] | None, info: ValidationInfo
    ) -> list[dict[str, float | str]] | None:
        """Every stage needs a finite gain and noise figure, and no stage lowers
        the noise below its input. A negative figure is an array noise figure
        with the combining gain folded in."""
        for i, stage in enumerate(v or []):
            label = f"{info.field_name}: {stage.get('name', f'stage {i}')!r}"
            for key in ("gain_db", "nf_db"):
                if key not in stage:
                    raise ValueError(f"{label} has no {key}")
                if not math.isfinite(float(stage[key])):
                    raise ValueError(f"{label} has {key}={stage[key]}, which is not finite")
            if float(stage["nf_db"]) < 0.0:
                raise ValueError(
                    f"{label} has nf_db={stage['nf_db']}, and a noise figure cannot be "
                    "below 0 dB. Stages describe one element channel; the antenna gain "
                    "already carries the array's combining gain. array_equivalent_channel "
                    "in models.rf converts an array to one channel"
                )
        return v


class TRComponent(BaseModel):
    """One component inside a T/R module chain.

    Component names should come from the reliability vocabulary (lna, pa,
    phase_shifter, attenuator, switch, control_asic) so the same module
    description feeds RF, power, and reliability models. Passive components
    carry negative gain; their noise figure equals their loss.
    """

    name: str = Field(description="Component name (reliability vocabulary)")
    gain_db: float = Field(
        default=0.0, allow_inf_nan=False, description="Gain (dB, negative for loss)"
    )
    noise_figure_db: float = Field(
        default=0.0, ge=0, allow_inf_nan=False, description="Noise figure (dB)"
    )
    p1db_dbm: float = Field(default=100.0, description="Input P1dB (dBm; 100 = ideal)")
    iip3_dbm: float = Field(default=100.0, description="Input IP3 (dBm; 100 = ideal)")
    dc_power_w: float = Field(default=0.0, ge=0, description="DC power draw (W)")


class TRModuleConfig(BaseModel):
    """A T/R module described as TX and RX component chains.

    When an Architecture carries a TRModuleConfig, RF-chain aggregates the
    models consume today (rx_stages/tx_stages, composite noise figure, RX DC
    power, TX output P1dB) are derived from the chains. Any field set
    explicitly on the RFChainConfig overrides its derived value.

    Attributes:
        tx_chain: TX components in signal-flow order (driver to antenna)
        rx_chain: RX components in signal-flow order (antenna to output)
        technology: Optional semiconductor technology name (catalog key)
    """

    tx_chain: list[TRComponent] = Field(default_factory=list)
    rx_chain: list[TRComponent] = Field(default_factory=list)
    technology: str | None = Field(
        default=None, description="Semiconductor technology (e.g. GaN, SiGe)"
    )

    @property
    def component_names(self) -> set[str]:
        """All component names used across both chains."""
        return {c.name for c in self.tx_chain} | {c.name for c in self.rx_chain}


class CoolingConfig(BaseModel):
    """Declared cooling approach for the aperture.

    Optional. When present, the evaluation checks the design's aperture heat
    flux against what the named class can remove, which turns
    ``ReliabilityConfig.thermal_resistance_c_per_w`` from an unchecked
    assumption into a falsifiable one.
    """

    cooling_class: str = Field(
        default="forced_air",
        description="Cooling approach key from data/cooling.yaml",
    )
    max_heat_flux_w_per_cm2: float | None = Field(
        default=None,
        gt=0,
        description="Override the catalog ceiling for this class (W/cm^2)",
    )


class CostConfig(BaseModel):
    """Configuration for cost modeling.

    Attributes:
        cost_per_elem_usd: Recurring cost per element (USD)
        nre_usd: Non-recurring engineering cost (USD)
        integration_cost_usd: System integration cost (USD)
    """

    cost_per_elem_usd: float = Field(default=100.0, ge=0, description="Cost per element (USD)")
    nre_usd: float = Field(default=0.0, ge=0, description="NRE cost (USD)")
    integration_cost_usd: float = Field(default=0.0, ge=0, description="Integration cost (USD)")


class ReliabilityConfig(BaseModel):
    """Configuration for reliability analysis.

    Attributes:
        component_mtbfs: Component name -> MTBF hours
        operating_temp_c: Operating junction temperature (Celsius)
        mttr_hours: Mean time to repair (hours)
        mission_hours: Mission duration (hours)
    """

    component_mtbfs: dict[str, float] = Field(
        default_factory=lambda: {
            "lna": 500_000.0,
            "pa": 250_000.0,
            "phase_shifter": 2_000_000.0,
            "attenuator": 3_000_000.0,
            "switch": 1_000_000.0,
            "control_asic": 1_000_000.0,
        },
        description="Component name -> MTBF hours",
    )
    operating_temp_c: float = Field(default=85.0, description="Operating temperature (C)")
    thermal_resistance_c_per_w: float | None = Field(
        default=None,
        gt=0,
        description=(
            "Junction-to-ambient thermal resistance per TRM (C/W). When set, "
            "the operating temperature is estimated from dissipated power "
            "instead of the static operating_temp_c value."
        ),
    )
    ambient_temp_c: float = Field(
        default=25.0, description="Ambient/coldplate temperature (C) for thermal estimate"
    )
    tj_max_c: float | None = Field(
        default=None,
        description=(
            "Maximum rated junction temperature (C). None falls back to the "
            "technology catalog when Architecture.trm names a technology."
        ),
    )
    mttr_hours: float = Field(default=8.0, ge=0, description="Mean time to repair (hours)")
    mission_hours: float = Field(default=8760.0, gt=0, description="Mission duration (hours)")


class DigitalConfig(BaseModel):
    """Configuration for digital beamformer constraints.

    Attributes:
        digitization_level: Where digitization happens in the receive chain.
            "element" digitizes every element, "subarray" digitizes one channel
            per sub-array (analog combining within the sub-array), "analog"
            digitizes a single combined channel.
        adc_enob: ADC effective number of bits (quantization-limited)
        adc_jitter_ps_rms: ADC aperture jitter (ps RMS); None ignores jitter
        adc_input_freq_hz: Input frequency for jitter SNR; None uses fs/2
        oversampling_ratio: ADC oversampling ratio
        n_beams: Number of simultaneous digital beams
        fpga_throughput_gops: Available FPGA throughput (GOPS); None=skip margin calc
        adc_fom_fj: ADC Walden figure of merit (fJ per conversion step)
        dsp_efficiency_gops_per_w: Beamformer compute efficiency (GOPS/W)
    """

    digitization_level: Literal["element", "subarray", "analog"] = Field(
        default="element", description="Digitization granularity"
    )
    adc_enob: float = Field(default=12.0, ge=4, le=18, description="ADC effective number of bits")
    adc_jitter_ps_rms: float | None = Field(
        default=None, gt=0, description="ADC aperture jitter (ps RMS); None=ideal"
    )
    adc_input_freq_hz: float | None = Field(
        default=None, gt=0, description="Input frequency for jitter SNR (Hz); None=fs/2"
    )
    oversampling_ratio: float = Field(default=2.5, ge=2.0, description="ADC oversampling ratio")
    n_beams: int = Field(default=1, ge=1, description="Simultaneous digital beams")
    fpga_throughput_gops: float | None = Field(
        default=None, ge=0, description="Available FPGA throughput (GOPS); None=skip margin calc"
    )
    adc_fom_fj: float = Field(
        default=100.0, gt=0, description="ADC Walden FOM (fJ/conversion-step)"
    )
    adc_bits: int | None = Field(
        default=None,
        ge=4,
        le=24,
        description=(
            "Physical ADC bit width for data-rate sizing; None derives "
            "ceil(adc_enob) + 2 (physical bits run 1-3 above ENOB)"
        ),
    )
    dsp_efficiency_gops_per_w: float = Field(
        default=50.0, gt=0, description="Beamformer compute efficiency (GOPS/W)"
    )

    # TX digital path (DAC); None leaves the TX path unmodeled
    dac_enob: float | None = Field(
        default=None, ge=4, le=18, description="DAC effective number of bits; None=no DAC model"
    )
    dac_fom_fj: float = Field(
        default=100.0,
        gt=0,
        description="DAC power figure of merit (fJ/conversion-step, Walden-form estimate)",
    )
    dac_full_scale_dbm: float = Field(default=0.0, description="DAC full-scale output power (dBm)")
    dac_backoff_db: float = Field(
        default=6.0, ge=0, description="DAC operating backoff from full scale (dB)"
    )

    @property
    def adc_bits_physical(self) -> int:
        """Physical ADC bit width: explicit adc_bits, else ceil(ENOB) + 2."""
        if self.adc_bits is not None:
            return self.adc_bits
        return math.ceil(self.adc_enob) + 2

    @property
    def dac_bits_physical(self) -> int | None:
        """Physical DAC bit width (ceil(ENOB) + 2), None without a DAC."""
        if self.dac_enob is None:
            return None
        return math.ceil(self.dac_enob) + 2


class Architecture(BaseModel):
    """Complete system architecture configuration.

    This is the top-level configuration object that contains all
    subsystem configurations.

    Attributes:
        array: Antenna array configuration
        rf: RF chain configuration
        cost: Cost model configuration
        name: Optional name for this architecture
    """

    array: ArrayConfig
    rf: RFChainConfig
    cost: CostConfig = Field(default_factory=CostConfig)
    reliability: ReliabilityConfig | None = Field(
        default=None, description="Reliability analysis configuration"
    )
    digital: DigitalConfig | None = Field(
        default=None, description="Digital beamformer configuration"
    )
    cooling: CoolingConfig | None = Field(
        default=None, description="Declared cooling approach for feasibility checks"
    )
    trm: TRModuleConfig | None = Field(
        default=None, description="T/R module description (derives RF chain aggregates)"
    )
    name: str | None = Field(default=None, description="Architecture name")

    @model_validator(mode="after")
    def apply_trm_derivation(self) -> "Architecture":
        """Fill RF-chain fields implied by the T/R module description.

        Fields the user set explicitly on the RF chain win over derived
        values. Without a trm section this is a no-op.
        """
        if self.trm is None:
            return self
        from phased_array_systems.models.rf.trm import (
            apply_technology_defaults,
            derive_rf_chain_fields,
        )

        self.trm = apply_technology_defaults(self.trm)
        derived = derive_rf_chain_fields(self.trm, self.rf)
        if derived:
            self.rf = self.rf.model_copy(update=derived)
        return self

    @model_validator(mode="after")
    def check_feed_has_a_receive_chain(self) -> "Architecture":
        """A feed behind the amplifiers needs their gain to refer its loss to."""
        if self.rf.feed_behind_amplifiers and not self.rf.rx_stages:
            raise ValueError(
                "feed_behind_amplifiers=True needs rf.rx_stages or trm.rx_chain: the feed "
                "loss is divided by the gain ahead of it, which is otherwise unknown"
            )
        return self

    @property
    def feed_behind_amplifiers(self) -> bool:
        """Whether the feed network sits behind the element amplifiers.

        The explicit ``rf.feed_behind_amplifiers`` wins. Otherwise it is implied
        when ``rx_stages`` is the T/R module's own receive chain. Any other
        ``rx_stages`` may follow a passive feed, or run past the feed into a
        shared receiver, so where the feed sits among them is unknown.
        """
        if self.rf.feed_behind_amplifiers is not None:
            return self.rf.feed_behind_amplifiers
        if self.trm is None or not self.trm.rx_chain:
            return False
        from phased_array_systems.models.rf.trm import chain_to_stages

        return self.rf.rx_stages == chain_to_stages(self.trm.rx_chain)

    @property
    def feed_drives_element_pas(self) -> bool:
        """Whether the feed network precedes the element PAs on transmit.

        True for a module with a ``tx_chain`` even when its receive chain is not
        described, or your own ``rx_stages`` replace it. The explicit
        ``rf.feed_behind_amplifiers`` wins.
        """
        if self.rf.feed_behind_amplifiers is not None:
            return self.rf.feed_behind_amplifiers
        return self.feed_behind_amplifiers or bool(self.trm and self.trm.tx_chain)

    @property
    def n_elements(self) -> int:
        """Total number of elements (convenience property)."""
        return self.array.n_elements

    @property
    def n_digital_channels(self) -> int:
        """Number of digitized receive channels, set by digitization level.

        Returns 0 when no digital configuration is present.
        """
        if self.digital is None:
            return 0
        level = self.digital.digitization_level
        if level == "element":
            return self.array.n_elements
        if level == "subarray":
            return self.array.n_subarrays
        return 1  # analog: single combined channel

    def model_dump_flat(self) -> dict:
        """Return a flattened dictionary of all configuration values.

        Useful for DOE case generation where we need flat parameter names.
        """
        flat = {}
        configs: list[tuple[str, BaseModel]] = [
            ("array", self.array),
            ("rf", self.rf),
            ("cost", self.cost),
        ]
        if self.reliability is not None:
            configs.append(("reliability", self.reliability))
        if self.digital is not None:
            configs.append(("digital", self.digital))
        if self.cooling is not None:
            configs.append(("cooling", self.cooling))
        if self.trm is not None:
            configs.append(("trm", self.trm))
        for prefix, config in configs:
            for key, value in config.model_dump().items():
                flat[f"{prefix}.{key}"] = value
        if self.name:
            flat["name"] = self.name
        return flat

    @classmethod
    def from_flat(cls, flat_dict: dict) -> "Architecture":
        """Create an Architecture from a flattened dictionary.

        Args:
            flat_dict: Dictionary with keys like "array.nx", "rf.tx_power_w_per_elem"

        Returns:
            Architecture instance
        """
        array_dict = {}
        rf_dict = {}
        cost_dict = {}
        reliability_dict = {}
        digital_dict = {}
        cooling_dict = {}
        trm_dict = {}
        name = None

        for key, value in flat_dict.items():
            if key == "name":
                name = value
            elif key.startswith("array."):
                array_dict[key.replace("array.", "")] = value
            elif key.startswith("rf."):
                rf_dict[key.replace("rf.", "")] = value
            elif key.startswith("cost."):
                cost_dict[key.replace("cost.", "")] = value
            elif key.startswith("reliability."):
                reliability_dict[key.replace("reliability.", "")] = value
            elif key.startswith("digital."):
                digital_dict[key.replace("digital.", "")] = value
            elif key.startswith("cooling."):
                cooling_dict[key.replace("cooling.", "")] = value
            elif key.startswith("trm."):
                trm_dict[key.replace("trm.", "")] = value

        return cls(
            array=ArrayConfig(**array_dict),
            rf=RFChainConfig(**rf_dict),
            cost=CostConfig(**cost_dict) if cost_dict else CostConfig(),
            reliability=ReliabilityConfig(**reliability_dict) if reliability_dict else None,
            digital=DigitalConfig(**digital_dict) if digital_dict else None,
            cooling=CoolingConfig(**cooling_dict) if cooling_dict else None,
            trm=TRModuleConfig(**trm_dict) if trm_dict else None,
            name=name,
        )
