# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

`phased-array-systems` is an open-source Python package for phased array antenna system design, optimization, and performance visualization for wireless communications and radar applications. It implements an MBSE/MDAO workflow: requirements → architecture → analytical models → trade studies → Pareto selection → reporting.

**Core dependency:** `phased-array-modeling>=1.2.0` (provides array geometries, steering, tapering, impairments, and pattern visualization)

**Project status:** v0.9.0 - MDAO capability complete (NSGA-II, Sobol, constraint-aware DOE, timeline and thermal coupling) on top of the validated reference models. See `package_design_and_requirements.txt` for the original SDD and `CHANGELOG.md` for release history.

## Git Attribution

All GitHub commits and attributions for this repository should be attributed to:

- **Name:** John Hodge
- **GitHub:** jman4162
- **Email:** jhodge007@gmail.com

Do NOT commit as jah70@vt.edu: GitHub maps that email to the account
@jman41, which wrongly appears as a separate contributor.

## Build & Development Commands

```bash
# Installation
pip install -e .                            # Editable install
pip install -e ".[dev]"                     # Development deps (pytest, ruff, mypy)
pip install -e ".[plotting]"                # Visualization (plotly, kaleido)

# Testing
pytest tests/                               # Run all tests
pytest tests/test_comms_link_budget.py -v   # Run specific test file
pytest tests/ --cov=phased_array_systems    # With coverage

# Linting & Formatting
ruff check .
ruff format .
mypy src/phased_array_systems

# CLI
pasys run config.yaml                       # Single case evaluation
pasys doe config.yaml                       # DOE batch study
pasys optimize config.yaml --objective eirp_dbw --sense maximize  # Optimization
pasys pareto results.parquet --x cost_usd --y eirp_dbw  # Pareto analysis
pasys report results.parquet -o report.html # Generate HTML report
```

## Architecture

### Layer Structure
- **Layer 0:** `phased-array-modeling` (external) - EM/pattern computations
- **Layer 1:** This package - system models, trade studies, optimization
- **Layer 2:** Interfaces - Python API, CLI, config I/O

### Package Layout (`src/phased_array_systems/`)
- `requirements/` - Constraint/objective definitions, verification reports
- `architecture/` - ArrayConfig, RFChainConfig, CostConfig, DigitalConfig, ReliabilityConfig
- `models/antenna/` - Adapter wrapping `phased-array-modeling`, pattern metrics extraction
- `models/comms/` - Link budget (SNR, margin, EIRP), propagation models
- `models/radar/` - Radar equation, PD/PFA threshold helpers, integration gains
- `models/swapc/` - Power, thermal, and cost models
- `models/rf/` - RF cascade analysis (Friis NF, IIP3, SFDR), TRM reliability models
- `models/digital/` - ADC/DAC converters, beamformer bandwidth/ops, scheduling
- `trades/` - DOE generation, batch runner, Pareto extraction, optimization solvers
- `viz/` - Plots (Pareto, scatter-matrix), HTML/Markdown report generation
- `io/` - Config loading (YAML/JSON), results export (Parquet/CSV)
- `cli.py` - `pasys` command entrypoint

### Core Contracts

**ModelBlock Protocol:**
```python
class ModelBlock(Protocol):
    name: str
    def evaluate(self, arch: Architecture, scenario: Scenario, context: dict) -> dict:
        """Returns flat metrics dict"""
```

**Canonical Metrics Dictionary** (universal exchange format):
- Antenna: `g_peak_db`, `beamwidth_az_deg`, `beamwidth_el_deg` (at the scan angle), `beamwidth_az_broadside_deg`, `beamwidth_el_broadside_deg`, `sll_db`, `scan_loss_db`, `beamwidth_fallback_used` (radar: a width was unusable and a fallback was used)
- Comms: `eirp_dbw`, `path_loss_db`, `snr_rx_db`, `link_margin_db`
- Radar: `snr_single_pulse_db`, `snr_measurement_db`, `snr_required_db`, `snr_margin_db`, `scnr_db`, `pd_achieved`, `pd_required`, `pfa`, `n_pulses_effective`
- MTI (when `mti_n_pulse` is set): `mti_improvement_db`, `mti_improvement_limited`, `mti_blind_speed_ms`, `mti_unambiguous_range_m`, `mti_target_nulled`; with `target_radial_velocity_ms` also `target_doppler_hz`, `mti_target_snr_loss_db`, `mti_target_near_blind`
- RF Cascade: `cascade_nf_db`, `cascade_gain_db`, `cascade_iip3_dbm`, `cascade_oip3_dbm`, `cascade_ip1db_dbm`, `cascade_op1db_dbm` (when a stage states `p1db_dbm` below the 100 dBm ideal), `cascade_sfdr_db`, `cascade_mds_dbm`
- Digital: `adc_enob`, `adc_snr_db`, `bf_data_rate_gbps`, `bf_compute_gops`, `processing_margin_db`, `fpga_utilization_pct`
- Reliability: `trm_mtbf_hours`, `array_mtbf_hours`, `expected_failed_elements`, `array_availability`
- SWaP-C: `prime_power_w`, `weight_kg`, `cost_usd`
- Metadata: `meta.case_id`, `meta.runtime_s`, `meta.seed`, `meta.error`

### Data Flow
```
Config (YAML/JSON) → Pydantic validation → [Architecture + Scenario + RequirementSet]
    → DOE case generation → Batch evaluation (parallel, cached)
    → Requirement verification → Pareto extraction → Optimization → Visualization/Reports
```

## Design Principles

1. **Requirements as first-class objects** - Every run produces pass/fail + margins with traceability
2. **Trade-space first** - DOE + Pareto over single-point designs; grey-out infeasible cases
3. **Flat metrics dictionary** - All models return consistent `dict[str, float]` for interchange
4. **Config-driven reproducibility** - Stable case IDs, seed control, version stamping
5. **Safe configs** - No `eval()`, data-driven configs only
6. **Case-level error handling** - DOE runs never crash for single-case failures

## Implementation Phases

All phases are complete as of v0.4.0, with v0.5.0 adding digital/RF models and v0.6.0 adding optimization:

1. **Phase 1 (MVP):** ✅ Complete
   - Pydantic schemas for Architecture, Scenario, RequirementSet
   - YAML/JSON config loader with validation
   - Requirements verification with pass/fail and margin reporting
   - Antenna adapter wrapping `phased-array-modeling`
   - Comms link budget model (EIRP, path loss, SNR, margins)

2. **Phase 2:** ✅ Complete
   - DOE generator with full-factorial and Latin hypercube sampling
   - Batch runner with parallel execution and resume capability
   - Pareto extraction for multi-objective optimization
   - Interactive plots (Pareto fronts, scatter matrices)
   - Parquet/CSV export for results

3. **Phase 3:** ✅ Complete
   - Radar equation model (SNR, detection range)
   - Detection threshold helpers (PD/PFA calculations)
   - Integration gain for pulse integration
   - Radar trade study examples

4. **Phase 4:** ✅ Complete
   - `pasys` CLI with run, doe, pareto, and report commands
   - HTML and Markdown report generation
   - Ready for PyPI publish

5. **Phase 5 (v0.5.0):** ✅ Complete
   - RF cascade analysis (Friis NF, IIP3, SFDR, MDS)
   - TRM reliability and graceful degradation models
   - Digital beamformer models (ADC/DAC, bandwidth, scheduling)
   - DigitalConfig and ReliabilityConfig in Architecture

6. **Phase 6 (v0.6.0):** ✅ Complete
   - Design optimization via scipy solvers (DE, dual annealing, L-BFGS-B)
   - Weighted multi-objective scalarization with constraint penalties
   - `pasys optimize` CLI command
   - Unit tests for RF cascade and digital models

## Future Goals

**Interactive Web Application:** The package is designed to eventually power an interactive Streamlit or Vercel webapp for browser-based trade studies and visualization. Keep the core logic decoupled from CLI/reporting concerns to facilitate web integration.
