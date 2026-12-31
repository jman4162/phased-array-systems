# Changelog

All notable changes to phased-array-systems will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- **A radar was charged once for a passive feed it crosses twice**
  (`models/radar/equation.py`). `feed_loss_db` is now a one-way loss. The transmit
  pass stays in `system_loss_db`, and the receive pass enters the system temperature
  with its own noise, T_sys = T_ant + 290 (L F - 1). **Radar results change** for
  every architecture with `feed_loss_db > 0`, which includes the 1 dB default, that
  has no `trm`, or has its own `rx_stages`. At the default, SNR falls by
  1 dB with a 290 K antenna and by 1.55 dB at 60 K with a 3 dB noise figure. A
  `trm` with a `tx_chain`, and no `rx_chain` or with your own `rx_stages`, is charged
  for the receive pass alone, because its feed drives the PAs; at 290 K its SNR is
  unchanged.
  `noise_temp_system_k` rises with it. Set `feed_loss_db=0` if the feed is already a
  stage in `rx_stages`. T/R module arrays with the feed behind the amplifiers, and
  the comms model, are unchanged.
- **Digital beamformer data rates were twice the real rate** (`evaluate.py`). I and Q
  were counted by the caller and again by `digital_beamformer_data_rate`.
  `bf_data_rate_gbps` and `tx_bf_data_rate_gbps` are now half their earlier values:
  64 channels at 25 MS/s and 12 bits need 48 Gbps with overhead, not 96.
- **A PA filled in from the technology catalog almost never compressed**
  (`models/rf/trm.py`). The catalog's output power was stored as an input P1dB, so a
  45 dBm GaN PA with 20 dB of gain had an output P1dB of 64 dBm. It is now referred
  to the input through the gain. `CommsLinkModel` also applied 1 dB of compression
  when the commanded power equaled `pa_op1db_dbm_per_elem`, although OP1dB is the
  output after that loss; there it now applies 0.68 dB. **Results change** for `trm`
  architectures with a `technology` and a `pa` without its own `p1db_dbm` (EIRP
  falls 0.62 dB for that GaN PA at 30 W per element), and for any comms case with
  `pa_op1db_dbm_per_elem` set (EIRP rises by up to 1 dB, for a PA far into
  compression).
- **`array_availability` was the availability of one T/R module**
  (`models/rf/reliability.py`). It now uses the MTBF of the array, which is down once
  more modules have failed than the gain and sidelobe margins allow. **Values fall**:
  a 1,024-element array with the default reliability settings goes from 0.9994 to
  0.9952.
- **Settings that no model used were accepted without notice**
  (`architecture/config.py`). `geometry` other than `"rectangular"` was evaluated as a
  rectangular array, and `n_tx_beams` above 1 scored the same as 1. Both now raise at
  load.
- **`detection_range_m` ignored that weather loss depends on range, and read 0 below
  a -40 dB margin** (`models/radar/equation.py`). It scaled the margin by R^4 alone,
  so the answer depended on the range evaluated: at 10 GHz in 25 mm/h rain one radar
  read 11.5, 7.1 or 0 km from 20, 50 or 100 km. It is now the nearest range where the
  margin is zero with the loss at that range, and reads 14.4 km from all three.
  **Results change** with `include_atmos_loss` or `rain_rate_mm_hr` set and no
  clutter, and wherever the margin was below -40 dB. With clutter the R^4 scaling
  stays, as an estimate. A target in the MTI null still reads 0.
- **`pyarrow` was not a declared dependency** (`pyproject.toml`). `pasys doe` writes
  Parquet by default and failed without it after a plain install.
- **DOE and Pareto runs dropped `trm.*` and `cooling.*` columns**
  (`trades/runner.py`). `default_architecture_builder` now passes them through, so a
  study can sweep `trm.technology`.
- **`system_noise_temperature` mixed two reference planes** (`models/rf/cascade.py`).
  The antenna and receiver terms were referred to the receiver input and the line
  term to the antenna. All three are now referred to the antenna terminals,
  T_sys = T_ant + (L - 1) T_line + L T_rx, and sum to the total. A 50 K antenna
  behind a 3 dB line and a 3 dB NF receiver gives 914 K, not 602 K. `system_nf_db`
  is now the noise figure of line and receiver together; it had depended on the
  antenna temperature and read 0 dB for any system below 290 K. **Results change**
  whenever `line_loss_db > 0`, and `system_nf_db` also changes whenever the antenna
  is not at 290 K. Negative inputs now raise. `evaluate_case` does not call this
  function.
- **`compute_detection_range` scaled the antenna temperature by the noise figure**
  (`models/radar/equation.py`). It used k T B F, where `RadarModel` uses
  T_sys = T_ant + 290 (F - 1). The two agree at 290 K; at 60 K with a 1 dB noise
  figure the helper read 16% long. It now matches `detection_range_m`.
- **Unphysical stages were accepted** (`architecture/config.py`). `rx_stages` and
  `tx_stages` entries now raise at load if `nf_db` is negative, or if `gain_db` or
  `nf_db` is missing or not finite. A negative value is an array noise figure with
  the combining gain folded in, and the antenna gain already carries that: for 256
  elements it added 24 dB of SNR. A NaN gain gave an infinite SNR. `TRComponent`
  gains and noise figures must be finite too.
- **`rx_noise_temp_k` was documented as receiver or system temperature.** The
  models use it as the antenna temperature and add the receiver through the noise
  figure. Descriptions and examples now say so, and the link budget formulas in the
  docs use T_sys = T_ant + 290 (F - 1); behavior is unchanged.
- **Receive loss ahead of the LNA was documented as `system_loss_db`**
  (`docs/user-guide/architecture.md`). That field attenuates the signal and adds no
  noise, so it is optimistic for an antenna colder than 290 K: at 60 K with an
  LNA noise figure of 1 dB, 2 dB of loss costs 4.1 dB of SNR, not 2.0. The guide now
  says to make it the first receive stage. Behavior is unchanged.
- **The worked example in the radar equation page was 20 dB off**
  (`docs/theory/radar-equation.md`), and its required-SNR table differed from
  `compute_snr_for_pd` by up to 2.4 dB. The two Swerling 0 formulas above the table
  did not reproduce it either; they are now the Marcum Q form and Albersheim's
  equation. A third in `docs/user-guide/radar-detection.md`, 3.6 dB low at Pd 0.9
  and Pfa 1e-6, now links there. Tests hold the table and both formulas to the model.

### Added

- `array_equivalent_channel` (`models/rf`): reduces per-channel gains and noise
  figures to the single channel a noise cascade needs, following Holzman (2026
  IEEE International Phased Array Symposium) and Gatti et al. (2004).
- Theory page: Receive Gain and Noise Figure.

## [0.16.0] - 2026-12-26

### Fixed

- **Beamformer loss behind the element amplifiers was charged in full**
  (`evaluate.py`, `models/radar/equation.py`, `models/comms/link_budget.py`).
  `feed_loss_db` was subtracted from SNR and EIRP even when a T/R module puts an
  LNA and a PA between the feed and the radiators. For an architecture with a
  `trm` that has an `rx_chain`, the feed is now the last stage of the RX cascade
  and no longer reduces EIRP. Behind a 25 dB, 3 dB NF LNA, 3 dB of feed loss now
  costs 0.01 dB of radar SNR, not 3 dB. **Results change for `trm`
  architectures**: SNR and EIRP rise by up to `feed_loss_db` (1 dB by default),
  `system_loss_db` in the radar metrics no longer includes the feed, and the
  `cascade_*` metrics do. Architectures without a `trm`, or with their own
  `rx_stages`, are unchanged.

### Added

- `RFChainConfig.feed_behind_amplifiers` overrides the automatic choice: `True`
  for `rx_stages` that all sit ahead of the feed, `False` to restore the full charge.

## [0.15.0] - 2026-12-06

### Fixed

- **Scan broadening was applied twice** (`evaluate.py`, `models/antenna/adapter.py`).
  `PhasedArrayAdapter` measures the azimuth beamwidth on the *steered* pattern, so
  it already carries Curry Eq. (8.9)'s 1/cos(phi); the track-accuracy block then
  applied it again, and applied it to elevation as well, which does not broaden at
  all because the scan is azimuth-only. Every `sigma_*` and `track_*` metric was
  wrong by 1/cos(phi) or its square whenever `scan_angle_deg > 0` (4x at the
  75-degree scan a 60-degree-limit array is swept to in a DOE), and by a
  different amount depending on whether the pattern backend was installed, since
  the analytical fallback emitted broadside widths. `beamwidth_{az,el}_deg` are
  now defined as the widths *at the scan angle* on both paths and are consumed as
  such. The analytical path computes the azimuth broadening in direction-cosine
  space, arcsin(sin(phi) + du/2) - arcsin(sin(phi) - du/2), which matches
  1/cos(phi) to first order (0.2% for a 2-degree beam at 60 degrees) and stays
  bounded near endfire, where 1/cos gives a 16x16 array a 73-degree beam at 85
  degrees against 20. No shipped config moves: both use `scan_angle_deg: 0.0`.
- **The elevation beamwidth was measured off the beam** (`models/antenna/adapter.py`).
  The elevation cut was taken at phi = 90, which passes through broadside while a
  steered beam is elsewhere. At a 30-degree scan that cut peaks at 5.8e-13, below
  the 1e-12 pattern floor, so `compute_beamwidth` saw a flat pattern and returned
  NaN; at 60 degrees it landed on a sidelobe and returned that sidelobe's skirt.
  The width is now measured along the steered beam's -3 dB ridge: u = sin(theta_s)
  held, v = sin(e) swept over [-1, 1], and the element pattern applied as on the
  broadside cut. An unimpaired array reports its broadside elevation width at any
  azimuth scan, and phase quantization and element failures still change it.
  Broadside results are unchanged. A cut in the beam's principal plane (the great
  circle through the beam and the y axis) was considered and rejected: it leaves a
  fan beam's ridge and reads it narrow from modest scans, 0.93x broadside for 32x4
  at 30 degrees and 0.85x at 60, which would make `sigma_angle_el_deg` and the
  rain-clutter cell optimistic.
- **The MTI improvement factor lost every significant digit on narrow clutter
  spectra** (`models/radar/mti.py`). Its denominator is a difference of terms of
  magnitude C(2N-2, N-1) whose value is O(sigma_omega^(2N-2)): at a 1 mm/s spread
  the three-pulse residue was 7.8e-16 assembled from terms of magnitude 6, so the
  reported 158 dB was rounding noise, and for N >= 4 the residue went negative and
  was reported to the user as an out-of-range input. Rewritten over the weight
  autocorrelation as a power series that starts at the canceller's (N-1)-order DC
  null, skipping the vanishing leading terms instead of computing them, with an
  `expm1` branch for wide spectra. Machine-accurate over N = 2..8 and
  sigma_omega = 1e-8..5, and it restores monotonicity in N, which the old form
  violated near sigma_omega = 2e-4. Perfectly stationary clutter now returns
  infinity, the documented limit, rather than raising, and so does a positive
  spread small enough that every term of the residue underflows.
- **A canceller's pulses were spent twice** (`models/radar/equation.py`). An
  N-pulse canceller over a dwell of n returns n - N + 1 outputs, but the
  integration gain still credited all n. The ARSR-3 case integrates 8 of its 10
  pulses, worth 0.70 dB. Emitted as `n_pulses_effective`.
- **The CFAR loss reached the measurement accuracy** (`models/radar/equation.py`,
  `evaluate.py`). A CFAR loss is a detection-threshold penalty, not a reduction in
  received power, so subtracting it from the SNR fed to sigma = dR/sqrt(2 SNR)
  made range and angle accuracy degrade when a detector was merely selected, and
  flipped `monopulse_snr_ok` on a quantity POMR Eq. (18.63) is not derived
  against. Track accuracy now consumes a separate `snr_measurement_db`.
- **POMR's maneuver fit returned a negative process noise**
  (`models/radar/tracking.py`). kappa_1_min is fitted over 0.01 <= Gamma_D <= 10
  and crosses zero at 5.2e4; a 4 g target on a 10 s revisit measured to 5 cm
  reaches 8e4 and the case aborted from inside `tracking_index` with an error
  naming none of this. Floored at 1% of the peak maneuver, with
  `track_fit_extrapolated_{range,crossrange}` marking cases outside the fitted
  band.
- **NaN slipped through the beamwidth guards** (`evaluate.py`,
  `models/radar/equation.py`). `compute_beamwidth` returns NaN when a pattern
  never crosses -3 dB. NaN is truthy, so `float(value or 5.0)` passed it straight
  through, and every downstream guard is a `<= 0` comparison it also evades; it
  surfaced a hundred lines later as "alpha must satisfy 0 <= alpha < 1".
  `RadarModel` read the widths with no guard at all, so the NaN elevation width the
  old phi = 90 cut produced at a 30-degree scan removed rain clutter from the SCR.
  The track block, the search timeline and the clutter cell now share
  `models/antenna/beamwidths.resolve_beamwidths`. It rejects non-numeric,
  non-finite, zero and negative widths, falls back to the other width convention
  (converting azimuth with the direction-cosine broadening the analytical path
  uses, or its exact inverse) and then to the analytic 0.886/(N d) widths, and sets `beamwidth_fallback_used` whenever it fell back. The fixed
  5-degree placeholder is gone: it is a plausible width for a 20x20 array, so
  results built on it looked real.
- **MTI configuration errors were found at evaluate time, or not at all**
  (`scenarios/radar.py`). `mti_n_pulse` without `prf_hz` raised mid-run, where the
  batch runner recorded it as bad physics rather than a bad config; with
  `clutter_type: none` it was silently ignored, the same vanishing-parameter
  failure that put `extra="forbid"` on `ScenarioBase`; and `mti_n_pulse > n_pulses`
  was accepted, awarding a single-pulse dwell 57 dB of three-pulse improvement.
  All three are now `model_validator` checks, as are `target_radial_velocity_ms`
  or a non-default `mti_improvement_limit_db` without `mti_n_pulse` (both
  silently ignored), a non-finite `target_radial_velocity_ms` or
  `mti_improvement_limit_db`, and a clutter
  spread that cancels perfectly with no improvement ceiling: zero, or small enough that the residue underflows (an infinite
  improvement written to the metrics, which `json.dump` serializes as
  `Infinity`). `RadarModel` raises on a dwell shorter
  than its canceller instead of clamping it to one output, because `model_copy`
  and `setattr` skip the validator. `scan_angle_deg` is bounded `lt=90`
  (endfire has no aperture, and `compute_scan_loss` already returned infinity
  there) and `target_accel_max_ms2` is `gt=0` (with no maneuver there is no
  tracking index).
- **Sensitivity sweeps skipped validation** (`trades/sensitivity.py`).
  `_set_nested_attr` assigned the swept value on a deep copy, and assignment is
  not validated, so an OAT sweep could run a case the validators reject: a
  one-pulse dwell under a three-pulse canceller ran and was credited the
  canceller's improvement. Swept objects are now rebuilt through
  `model_validate`, and rejected sweep points are skipped like any other invalid
  combination. Only a validation failure is skipped: a misspelled field or path
  still raises. Skipped points are counted in a warning per parameter, and a
  sweep with no valid points raises a `ValueError` naming the parameters, which
  `pasys sensitivity` prints before exiting 1. It does the same for a misspelled
  path and for a sweep that keeps fewer than two valid points per parameter,
  where `compute_sensitivity_coefficients` now returns an empty frame with its
  columns instead of one that raised `KeyError`.
- **`pasys sensitivity --metric` was ignored** (`cli.py`). The sweep tracked
  `oat_sensitivity`'s default comms metrics, so a radar metric such as
  `snr_margin_db` printed a header and no rows. The requested metric is now
  tracked in addition to the defaults (`DEFAULT_METRIC_KEYS`).
- `maneuver_lag_m` no longer carries a second copy of
  `variance_reduction_position`, and `evaluate.py` uses `MONOPULSE_SNR_FLOOR_DB`
  instead of a hardcoded 13.0.
- The documentation drift guard now reads ```yaml fences, which is where the
  `pulse_width_s` / `target_rcs_m2` drift it exists to prevent actually lived; it
  previously globbed `examples/configs/` and parsed ```python fences only.

### Added

- **A stability ceiling on the MTI improvement factor**
  (`RadarDetectionScenario.mti_improvement_limit_db`, default 60 dB). The
  canceller model is unbounded and passes 200 dB for a narrow spectrum and a long
  canceller; transmitter stability, phase noise and converter dynamic range hold
  real MTI to roughly 30-60 dB, none of which this model represents.
  `mti_improvement_limited` reports when the cap bit. ARSR-3's three-pulse 57.3 dB
  sits under the default, so no shipped number moves.
- **Blind speeds reach the metrics dict.** `mti_blind_speed_ms` and
  `mti_unambiguous_range_m` are emitted whenever a canceller is configured; they
  were computed and exported but nothing consumed them, so no requirement could
  test them. Setting the new `target_radial_velocity_ms` credits the canceller its
  response at the target Doppler (`mti_target_gain`,
  `mti_improvement_factor_at_doppler`) in place of the Doppler average, and emits
  `target_doppler_hz` and `mti_target_near_blind` (true when the canceller costs
  the target more than 1 dB; omitted when the velocity is unknown). A target sitting on a blind
  speed was previously awarded the full improvement factor and reported
  `pd_achieved` near 1.0 while the canceller was nulling it along with the clutter.
  The response reaches the thermal SNR as well as the SCR: the canceller passes
  noise with power gain G and the target with |H|^2, so the target loses
  10 log10(G / |H|^2) dB, emitted as `mti_target_snr_loss_db` (reported up to
  60 dB). Both paths are
  penalty only. At a favourable Doppler |H|^2 / G reaches 2 for a two-pulse
  canceller and 8/3 for a three-pulse, but that is the canceller combining pulses
  coherently, and the integration budget already treats its outputs as
  independent samples, so crediting it would count the gain twice. The thermal
  loss is therefore floored at zero, and the known-Doppler improvement factor is
  capped at the Doppler-averaged one, which it would otherwise exceed by up to
  4.3 dB against clutter. Without the thermal term, a target 0.1% off a blind speed
  in sea state 0 kept its 45 dB SNR and reported `pd_achieved = 1.0`.
- `beamwidth_{az,el}_broadside_deg`, the scan-invariant beam footprint, measured
  from the unsteered taper rather than by dividing the scanned width back out by
  cos(scan), which is 31% off by a 75-degree scan. The search timeline consumes
  these, because the beam tiles the whole search volume rather than looking in one
  direction; pinning its footprint to one scan angle understated the beam count by
  44% at 60 degrees, and so reported an optimistic frame time and
  `timeline_occupancy`.

- **A floor on what the canceller can do to a target** (`MTI_IMPROVEMENT_FLOOR_DB`,
  -60 dB) and `mti_target_nulled`. `mti_target_gain` is zero at zero Doppler and
  at every blind speed, so the improvement factor is zero there and its log is
  -inf. That is the right limit and an unusable metric: it serialized as
  `-Infinity`, which no strict JSON reader accepts, and it reached `range_sigma_m`
  as a zero linear SNR, aborting the case whenever `target_accel_max_ms2` was
  also set. Just outside the null the attenuation is finite but runs to hundreds
  of dB, which underflowed the tracking index and aborted the track chain the
  same way. A zero radial velocity is an ordinary crossing target, not just the
  blind-speed corner. The canceller may now take a target's SCNR no lower than
  min(its pre-canceller SCNR - 60 dB, -60 dB), and its `scr_db` likewise, for every
  target, so the metrics fall continuously to the floor as the velocity nears a
  blind speed and the null is their limit. Bounding the attenuation instead would
  leave a strong close-range target detectable in the null.
  `mti_improvement_db` and `mti_target_snr_loss_db` are reported clamped at
  -60 dB and 60 dB; the detection budget uses the full response.
  `mti_target_nulled` is true when the floor binds. The null itself is decided on
  the Doppler, within `NULL_DOPPLER_TOLERANCE_RAD` (1e-9 rad) of a multiple of
  2 pi, rather than on |H|^2 / G, because |H|^2 grows like omega^(2(N-1)) and a
  fixed gain threshold covers a wider band for a longer canceller.
  `mti_target_gain` is computed from the binomial closed form
  (2 sin(omega/2))^(2(N-1)), which keeps full relative accuracy near a null where
  a weighted sum of the taps does not (for N = 8 at omega = 1e-3 the sum gives
  6.5e-30 against a true 1e-42). The null needs a tolerance because sin(2 pi)
  evaluates to 2.4e-16 rather than zero, and a bare
  `gain > 0` test awarded a blind-speed target the full ceiling.
- `evaluate_case` exports the cascaded receive compression point,
  `cascade_ip1db_dbm` and `cascade_op1db_dbm`, beside the IP3 metrics it
  already returned, so requirements (and sysml2kit verification bindings)
  can target P1dB directly. The value is the reciprocal-sum cascade from
  `cascade_p1db`. The keys are emitted only when at least one RX stage states
  a `p1db_dbm` below the 100 dBm ideal. Unstated stages count as ideal inside
  the cascade, and so do `trm` components left at their 100 dBm default, which
  `chain_to_stages` writes onto every stage; exporting that placeholder sum
  would let a P1dB requirement pass on a chain with no compression data.

### Changed

- `mti_n_pulse` is bounded at `MAX_VALIDATED_N_PULSE` (8), the largest
  canceller the improvement-factor numerics are validated for. `SERIES_MAX_U`
  is not N-aware, so above the switchover the `expm1` form still cancels once
  C(2N-2, N-1) outgrows the residue: at N = 24 and sigma_omega = 0.1 the
  residue evaluates to -1.4e-4 against a true 1e-18 and the caller is told
  their input is out of range. Real binomial cancellers are 2 to 4 pulses, so
  the domain is bounded rather than the branch made N-aware. The two
  `# pragma: no cover - unreachable` markers on that guard were wrong and are
  gone.
- `scan_angle_deg` is bounded `lt=90` on both `RadarDetectionScenario` and
  `CommsLinkScenario` (an endfire beam has no aperture, and
  `compute_scan_loss` already returned infinity there) and
  `target_accel_max_ms2` is `gt=0` (with no maneuver there is no tracking
  index). Both were previously accepted. No shipped config uses either value.
- MTI misconfiguration is rejected at config load rather than mid-run:
  `mti_n_pulse` without `prf_hz`, with `clutter_type: none`, or greater than
  `n_pulses`; `target_radial_velocity_ms` or a non-default
  `mti_improvement_limit_db` without `mti_n_pulse`; and a `clutter_velocity_std_ms` of zero (or small enough that
  the residue underflows) with `mti_improvement_limit_db: null`.
- OAT sensitivity sweeps skip points the model validators reject, including the
  non-integer values `linspace` produces for an integer field such as
  `n_pulses`. Those points used to run with the invalid value. Each skipped
  point is counted in a warning, and a misspelled sweep parameter raises.
- Radar metrics carry `beamwidth_fallback_used`.
- `beamwidth_el_broadside_deg` is measured from the clean unsteered taper, as
  `beamwidth_az_broadside_deg` already was, instead of being aliased to the
  steered and impaired `beamwidth_el_deg`. The two keys are consumed together
  as one solid angle, so mixing a clean width with an impaired one was neither
  convention.
- When the broadside keys are missing, the search timeline converts the scanned
  widths (azimuth through the direction-cosine broadening) and then uses the
  analytic widths, so metrics
  from a source that does not emit the broadside keys no longer tile the search
  volume with a 5-degree placeholder beam.
- `required_clutter_attenuation_db` is renamed `required_improvement_factor_db`,
  with a deprecated alias for one release. It returns
  (S/C)_required - (sigma_t - sigma_c), which is a required *improvement factor*
  and must be judged against I, not CA. The two are a full signal gain G apart,
  3.0 dB for a two-pulse canceller and 7.8 dB for a three-pulse. `examples/08` and
  `docs/theory/mti-clutter-suppression.md` compared it against CA, which
  `examples/configs/radar_mti.yaml` had never done. No verdict in the shipped
  worked case changes: 47.6 dB falls outside the 49.5-57.3 dB window where the two
  disagree.

## [0.14.1] - 2026-10-04

### Fixed

- **Radar scan loss was counted twice.** `RadarModel` subtracted
  `scan_loss_db` from the antenna adapter's `g_peak_db`, which already has
  scan loss removed. Because the gain enters the radar equation on transmit
  and receive, scanned beams lost 4x the one-way scan loss instead of 2x: at
  60°, single-pulse SNR fell 12.04 dB instead of 6.02 dB, and Pd, margin and
  detection range were pessimistic to match. `g_ant_db` now equals
  `g_peak_db`; scan loss is applied only to the boresight-gain fallback, as the
  comms link budget already did. Boresight results are unchanged.

### Changed

- Requires `phased-array-modeling>=1.5.0`. 1.5.0 stopped squaring the
  element pattern twice, which widens `beamwidth_az_deg`/`_el_deg` slightly
  and raises `sll_db` (golden case: 4.0162° to 4.0186°, -30.394 dB to
  -30.356 dB). The golden snapshot is regenerated against it.

## [0.14.0] - 2026-08-21

### Added

- **Design-time track accuracy** (`models/radar/tracking.py`). The radar chain
  stopped at the detection decision: nothing said how well a held target is
  located, and `Function.RADAR_TRACK` had been a scheduler time budget with no
  model behind it. This adds the closed-form chain from SNR and revisit rate to
  steady-state track error. It is not a tracker and adds no recursion, no state,
  and no dependency; the non-goal barring a real-time DSP tracker stands. The
  steady-state Kalman result is algebra, so it fits the flat metrics contract.
  Emits `sigma_range_m`, `sigma_angle_az_deg`/`_el_deg`,
  `sigma_crossrange_az_m`/`_el_m`, `track_revisit_s`, `monopulse_snr_ok`, and
  per-axis `track_index_*`, `track_alpha_*`, `track_beta_*`,
  `track_pos_rms_*_m`, `track_vel_rms_*_ms`, `track_vrr_*`,
  `track_maneuver_lag_*_m`. Gated on `RadarDetectionScenario.target_accel_max_ms2`:
  unset, no keys are emitted and the golden snapshot is unchanged.
- **MTI clutter suppression** (`models/radar/mti.py`). `clutter.py` computed how
  much clutter a geometry produces but nothing said how much a radar can remove,
  so the detection chain was broken in the middle: a ground-based radar facing
  its own clutter scored as undetectable, which misrepresents every real MTI
  system. Adds clutter Doppler spread from velocity (Skolnik ch. 15), binomial
  N-pulse canceller weights, signal gain, clutter attenuation, improvement
  factor, blind speeds, and unambiguous range. `RadarModel` applies the
  improvement factor to SCR when `mti_n_pulse` is set, emitting
  `mti_improvement_db` and `mti_n_pulse`; the chain now runs clutter RCS -> MTI
  -> post-MTI SCNR -> detection, and through SNR into track accuracy. On the
  ARSR-3 case a target at Pd = 0.000 without MTI reaches Pd = 1.000 with a
  two-pulse canceller.
  Improvement factor is computed from the general quadratic form over the
  canceller weights rather than from tabulated closed forms. It reproduces
  Richards FRSP Eqs. (5.52)/(5.54) exactly, extends to N > 3 where no closed
  form is tabulated, and is better conditioned: the three-pulse closed form
  differences three terms near unity and loses precision as the clutter spectrum
  narrows (2.3e-8 relative at sigma_omega = 0.01 against a 50-digit evaluation,
  versus 1.2e-8 for the form used).
- **First worked-case test for the clutter model.** `compute_resolution_cell_area`
  had no end-to-end verification. The ARSR-3 case pins it at 3637 m^2 / 35.6 dBsm
  with a 47.6 dB required attenuation, cross-checked against `compute_scr`.
- **Angle error budget.** `models/antenna/errors.py` computed
  `pointing_error_rms_deg` but nothing consumed it. Thermal angle error now
  combines with it in quadrature, so phase-shifter bits and calibration residue
  reach track accuracy. This is the connection a tracking library cannot make:
  it needs the array model, not just the filter.
- Scenario fields `target_accel_max_ms2`, `track_revisit_s`, `monopulse_slope`,
  `range_resolution_alpha`. The maneuver is stated physically (m/s^2) rather
  than as a process-noise variance; POMR Eqs. (19.63)/(19.66) derive sigma_v.
- Scenario fields `mti_n_pulse` and `clutter_velocity_std_ms`. Gated like the
  track metrics: unset, no new keys are emitted and the golden snapshot is
  unchanged.
- `docs/theory/track-accuracy.md` and `docs/theory/mti-clutter-suppression.md`,
  twelve validation-table rows, `examples/07_track_accuracy_trade.py`,
  `examples/08_mti_clutter_suppression.py`, and configs `radar_track.yaml` and
  `radar_mti.yaml`.

### Fixed

- **Documentation described a constructor that has not existed for several
  releases.** `target_rcs_m2`, `required_pd`, `pulse_width_s` and
  `swerling_model` appeared across the radar user guide, the scenario reference
  table, three API pages and a tutorial. Every example is now correct and the
  outputs shown are real program output. Also corrected: `RadarEquationModel`
  (never exported; the class is `RadarModel`), `compute_required_snr` (the
  function is `compute_snr_for_pd`), and a `compute_detection_range` example
  whose entire signature was invented and which was imported from the wrong
  module. The basic-usage example specified an array that could not detect its
  own target, at a margin of -33 dB; it now shows a design with 2.7 dB of margin.
- **`system_loss_db` was silently discarded in three shipped configs.**
  `radar_basic.yaml`, `radar_doe.yaml` and `radar_track.yaml` each set it inside
  their `scenario` block, where it belongs to `RFChainConfig` and never reached
  the radar equation, so 2 dB of asserted loss quietly went missing. Moved to
  `architecture.rf` where it applies; no requirement verdict changed.
- **Scenarios now reject unknown fields** (`extra="forbid"` on `ScenarioBase`).
  That silent drop is the mechanism that let the bug above survive, and it turns
  any future typo or relocation into an error at construction.
- `tests/test_docs_api_drift.py` reads the documentation and example configs as
  data and checks every scenario keyword against the live models, so the next
  rename fails CI. 121 tests, one per documentation file and config.

### Notes

- **Two SNR conventions were reconciled.** POMR Eq. (18.33) uses SNR = 2E/N0
  while Curry Eq. (8.6) uses S/N = E/N0; the forms differ by sqrt(2) and are
  algebraically identical. This package's range equation produces the
  Curry/Barton S/N, so the sqrt(2*SNR) form is used throughout and documented in
  the module. Same discipline as 0.8's single noise-temperature convention.
- **Two steady-state covariance formulas were reconciled.** POMR Eq. (19.53) and
  Mahafza Eq. (11.94) disagree numerically because they answer different
  questions: total error with process noise, versus sensor-noise-only reduction.
  Both are emitted, each verified against a fixed-gain covariance recursion
  iterated to convergence. A third form circulating in the literature is wrong
  (it yields VRR > 1, i.e. noise amplification) and a canary test pins that the
  package does not implement it.
- `alpha_beta_gains` uses an algebraic rearrangement of POMR Eqs. (19.47)/(19.56)
  rather than Eqs. (19.54)/(19.55) literally: the literal form loses precision as
  alpha approaches 1, reaching 4e-5 relative error by Gamma = 1e5, against ~1e-12
  for the rearrangement. Both forms are pinned against each other in tests.

## [0.13.0] - 2026-08-21

### Added

- **sysml2kit requirement bridge** (`interop/sysml.py`, #1). A SysML v2 model
  built with [sysml2kit](https://github.com/jman4162/sysml2kit) carries
  requirements as metricKey/op/value attributes; `requirement_set_from_specs`
  maps its extracted `RequirementSpec` objects (or their dict form, as the
  sysml2kit MCP tool `requirements_extract` returns) into a `RequirementSet`
  ready for `verify(metrics)`. Duck-typed on purpose: sysml2kit is not a
  dependency of this package, and the bridge accepts plain dicts. Specs
  without an operator-form threshold are skipped by default
  (`skip_unthresholded=False` raises instead). Tested against the eight
  requirements of the aedl t3-001 satcom-terminal benchmark, including a
  failing-metric case.
- **sysml2kit verification engine** (#2). `run_study(payload) -> MetricsDict`
  wraps `StudyConfig.model_validate` + `evaluate_config` and is registered
  under the `sysml2kit.engines` entry-point group, so a SysML v2 analysis
  case carrying a `verificationBinding` that names `phased-array-systems`
  executes a study and checks its requirements against the returned metrics
  (`sysml2kit verify model.json` with sysml2kit >= 0.3.0). The entry-point
  test reads installed distribution metadata rather than parsing
  pyproject.toml, so it also proves packaging exposes the engine.

## [0.12.0] - 2026-08-13

### Added

- **Aperture power density.** Nothing in the package computed power per unit
  area: `ArrayConfig` is wavelength-normalized and carries no frequency, so a
  physical aperture in m2 was never formed. `PowerModel` now emits
  `aperture_area_m2`, `cell_area_cm2`, `heat_dissipation_w`,
  `heat_flux_w_per_cm2`, and radiated power density at peak and average.
  At half-wave spacing the cell is (lambda/2)^2, so heat flux rises as f^2 at
  fixed per-element dissipation: the same T/R module is an air-cooled design at
  X-band and a liquid-cooled one at Ka-band, which no other metric reveals.
  Heat flux is quoted on average power (cold-plate time constants are seconds,
  a PRI is microseconds); the junction does not average that way and no peak
  junction claim is made.
- **Cooling feasibility** (`Architecture.cooling`, `data/cooling.yaml`,
  `models/swapc/cooling.py`). `thermal_resistance_c_per_w` is an assertion
  about a cooling solution; this checks it against the flux the design actually
  produces, emitting `cooling_class`, `max_heat_flux_w_per_cm2`,
  `cooling_margin_w_per_cm2`, `cooling_feasible`. Thresholds are
  order-of-magnitude regime gates, each recording whether its number was
  **quoted** from a primary source or is a judgment gate consistent with one;
  the forced-air and cold-plate anchors are quoted verbatim from DARPA
  CS MANTECH 2013.
- **Junction temperature limit.** `tj_max_c` sat in the technology catalog
  unread, so a design could run its junction past the rated maximum and be
  penalized only indirectly through Arrhenius derating. New
  `ReliabilityConfig.tj_max_c` (falling back to the catalog when
  `Architecture.trm` names a technology) emits `junction_temp_max_c`,
  `junction_temp_margin_c`, `junction_temp_ok`.
- **Power-aperture product** (`models/radar/search.py`):
  `effective_aperture_m2` (A_e = G lambda^2/4pi, the direction never computed
  before), `power_aperture_product_w_m2`, and for search scenarios the required
  product from the Barton/Skolnik relation plus `power_aperture_margin_db`.
  It pairs with heat flux deliberately: P*A (W*m^2) says how much power and
  aperture the mission demands, heat flux (W/cm^2) constrains how tightly that
  power may be packaged, and the two are dimensional inverses.

### Fixed

- `compute_thermal_load` was dead code with zero callers while `evaluate`
  inlined a divergent copy of the same energy balance beside it. There is now
  one balance: `PowerModel` calls it and the junction-temperature feed-forward
  consumes the result. Junction temperature is numerically unchanged, pinned by
  a regression test.

### Changed

- Golden snapshot regenerated for eight added metric keys. **Additive only:**
  no existing value moved, verified by diffing the snapshot before and after.

## [0.11.0] - 2026-08-11

RF and digital front-end depth: T/R modules, the nonlinearity chain, the
DAC path, load-pull against EdgeFEM active-impedance scans, and a cited
technology catalog. All new behavior is opt-in; with default configs the
only metric drift is the adc_bits fix noted below.

### Added
- **T/R module abstraction**: `TRComponent` and `TRModuleConfig`
  (`Architecture.trm`). One component list (reliability vocabulary: lna,
  pa, phase_shifter, attenuator, switch, control_asic) derives the RF
  aggregates the models already consume — rx/tx stages, composite noise
  figure, RX DC power, TX output P1dB. Explicit `RFChainConfig` fields
  always override; an equivalence test pins that a TRM reproducing the
  explicit aggregates yields identical metrics.
- **Nonlinearity chain**: `cascade_p1db` (reciprocal-sum cascaded P1dB),
  `rapp_compression_db` (Rapp soft limiter, exactly 1 dB at P1dB by
  construction), `compression_check` (per-stage headroom and binding
  stage), `sndr_with_imd3` (thermal SNR + two-tone IM3 -> SNDR, EVM).
  `cascade_analysis` reports ip1db/op1db/headroom/compressed. TX chains:
  `RFChainConfig.tx_stages` runs the same cascade with headroom checked at
  the commanded drive level. Link budget: `tx_backoff_db` and
  `pa_op1db_dbm_per_elem` (Rapp-compressed EIRP), and
  `nonlinear_impairments=True` scores `link_margin_db` against SNDR when
  the RX cascade provides IIP3 (emits `sndr_rx_db`, `imd3_dbc`,
  `evm_rms_pct`).
- **DAC path**: `DigitalConfig.dac_enob/dac_fom_fj/dac_full_scale_dbm/
  dac_backoff_db`; DAC power joins the DC budget (Walden-form estimate,
  same caveats as the ADC); TX beamformer stream rate mirrors RX
  (`tx_bf_data_rate_gbps`); `dac_output_power` finally has a caller.
- **Load-pull + active impedance** (`models/rf/loadpull.py`):
  `LoadPullModel` (analytic elliptical contours; documented small-mismatch
  simplifications) and `LoadPullTable` (measured contours from CSV — the
  measurement seam); `load_scan_csv` reads EdgeFEM's `export_scan_csv`
  artifact (producer-owned contract, revision 2; golden fixture vendored
  under `tests/fixtures/edgefem/` with a refresh script); `eirp_vs_scan`
  aggregates per-element degradation into EIRP delta, PAE drop, and worst
  VSWR per scan angle.
- **Technology catalog** (`data/technologies.yaml`,
  `models/rf/technology.py`): SiGe / GaAs / GaN / CMOS / LDMOS survey and
  review ranges, every number carrying a fetched citation (source, url,
  access date, quote); `docs/technology-catalog.md` is generated from it.
  `TRModuleConfig.technology` fills lna NF/IIP3 and pa P1dB midpoints for
  components left at defaults.

### Fixed
- `bits_per_sample` for beamformer data rate used `int(adc_enob) * 2`,
  conflating ENOB with the physical word width a stream actually moves.
  Now `adc_bits` (explicit) or `ceil(adc_enob) + 2` sizes the stream.
  **Golden case drift**: `bf_data_rate_gbps` 110 -> 130 (22 -> 26
  bits/sample at the reference 11-ENOB ADC).

### Documentation
- `compute_rain_loss` is a terrestrial (P.530 effective-path) model and is
  now documented as unsuitable for slant paths, in the docstring and in
  `docs/theory/validation.md`: at 28 GHz / 8 mm/h it overpredicts an
  earth-space rain loss by an order of magnitude versus ITU-R P.618
  (finding from the AEDL t3-001 calibration). Use `rain_loss_db` to inject
  a P.618 value for satcom scenarios.

## [0.10.1] - 2026-08-11

### Fixed
- `n_failed_elements` reported the survivors: the failure mask is True for
  failed elements and the metric counted the zeros, so a 2% failure rate on
  256 elements reported 251 "failures". The applied physics (zeroed weights)
  was correct; only the reported count was inverted.

## [0.10.0] - 2026-08-10

### Fixed
- `compute_sidelobe_level` reported a sample on the main-lobe skirt instead
  of a sidelobe. It excluded the main beam out to one half-power beamwidth
  each side of the peak, but the first null of a tapered aperture sits at
  roughly 1.3 to 1.8 times the HPBW, and further as the taper deepens. The
  main lobe is now excluded out to its first null on each side. Pass
  `main_lobe_width_deg` to force a fixed angular exclusion window instead.

  **This changes reported `sll_db` values, in some cases by more than 20 dB.**
  A 32x32 Taylor -35 dB design at broadside previously reported -14.0 dB and
  now reports -35.2 dB. The golden-case snapshot moved from -16.56 dB to
  -30.39 dB. Any recorded trade study, Pareto front, or requirement
  verification that used `sll_db` should be re-run.

  Two reported symptoms came from the same cause and are also fixed.
  `sll_db` was non-monotonic in taper depth (-25 dB design read -17.5,
  -35 dB read -14.0, -45 dB read -14.7), because a deeper taper widens the
  beam and steepens the skirt, moving the first unmasked sample to a
  different point on it. And `sll_db` was nearly insensitive to `phase_bits`
  off broadside, because quantization lobes near -25 dB sat far below the
  skirt reading. A 32x32 Taylor -35 dB design scanned to 45 degrees now
  reports -4.96, -16.14, -28.64 and -32.26 dB for 2-bit, 3-bit, 6-bit and
  ideal phase control. At broadside every steering phase is zero, so
  quantization remains a no-op there, which is correct.

  This also closes a disagreement between the two code paths: the analytic
  fallback used when `phased-array-modeling` is absent returns the taper
  design SLL floored by the quantization error floor, so it read about
  -35 dB where the full-pattern path read about -14 dB. The two now agree to
  0.24 dB on that case.

## [0.9.0] - 2026-07-22

### Added
- True multi-objective optimization: `optimize_pareto()` (trades/moo.py)
  runs mixed-variable NSGA-II via pymoo and returns the nondominated set
  with full metrics; must-severity requirements become normalized
  inequality constraints. CLI: `pasys optimize --method nsga2`
- Optional `[mdao]` extra (pymoo, SALib); core install unchanged
- Constraint-aware DOE: `generate_doe(validate="architecture")` rejection-
  samples against Architecture construction with adaptive oversampling,
  eliminating per-case construction errors from batch studies
- Sobol global sensitivity: `sobol_sensitivity()` with S1/ST indices and
  confidence intervals; `pasys sensitivity --sens-method sobol`
- Search timeline metrics: radar scenarios accept prf_hz, search extents,
  beam overhead, and frame budget; antenna beamwidths and n_pulses/PRF
  dwell time drive dwell_time_ms, n_beam_positions, search_frame_time_s,
  search_update_rate_hz, timeline_occupancy
- Thermal-reliability coupling: `reliability.thermal_resistance_c_per_w`
  + `ambient_temp_c` estimate junction temperature from dissipated power
  and feed the Arrhenius MTBF derating (new junction_temp_c metric)
- Interactive plotly plots (`viz/interactive.py`, [plotting] extra) and
  self-contained interactive Pareto embeds in HTML reports

### Changed
- Weighted-sum optimizer penalty normalizes margins by requirement scale
  (mixed-unit requirements previously biased the penalty)
- `interleaved_timeline` uses deterministic priority-weighted round-robin
  instead of the placeholder priority sort
- mypy analysis target is 3.12 (numpy 2.2+ stubs); runtime 3.10 support
  unchanged, still tested in CI

## [0.8.0] - 2026-07-22

### Added
- `models/propagation/` package: full ITU-R P.676-13 Annex 1 line-by-line
  gaseous attenuation (44 O2 + 35 H2O vendored spectroscopic lines) and
  ITU-R P.838-3 rain k/alpha for H and V polarization; ITU-R P.530
  effective rain path length; all coefficient data vendored, no new
  dependencies
- NRL sea clutter model (Gregers-Hansen & Mittal 2012, fitted to the
  Nathanson tables) and Barton constant-gamma ground clutter
- `swerling` field on `RadarDetectionScenario`; required SNR, integration
  gain, and achieved Pd all use the exact detection statistics
- `models/antenna/errors.py`: Ruze gain loss, phase-quantization RMS and
  loss, average sidelobe floor, beam-pointing estimate; wired into both
  antenna adapter paths so `phase_bits` and taper affect metrics in
  analytic mode
- `generate_taper_weights()` from scipy window functions; taper losses
  computed from real windows
- Reproducibility: `evaluate_case(seed=...)` threads the element-failure
  RNG seed; `meta.seed`, `meta.package_version`, `meta.pam_version`
  stamped per case; batch results sorted by case_id; `pasys doe --cache
  PATH --resume`
- Validation suite (`tests/test_validation.py`, 35 tests) asserting
  models against their published sources; `docs/theory/validation.md`
  documents every reference and tolerance
- mypy at zero errors, enforced as a blocking CI step

### Changed (numeric results shift)
- Atmospheric and rain losses now come from the real ITU models (the
  previous 2-line/polynomial fits were hand-set approximations);
  elevation handling uses equivalent-height slant columns (the previous
  scale factor always evaluated to 1)
- Required radar SNR uses the exact Marcum-Q inversion instead of
  Albersheim (golden case: 13.115 -> 13.183 dB, margin -0.24 dB)
- One noise convention: `rx_noise_temp_k` is antenna temperature and
  T_sys = T_ant + 290*(F-1); identical at 290 K, corrects low-sky-temp
  satcom cases; the radar equation now honors cascaded NF like the comms
  path (golden case: +1.16 dB SNR with its 1.84 dB cascade)
- CA-CFAR loss follows the analytic universal curve, so Pfa now matters
  (N=16 at 1e-6: 2.0 dB, unchanged; other Pfa values shift)
- Clutter sigma0 values shift to the published models
- `friis_noise_figure` reports `stage_contribution_pct` (sums to 100)
  and `stage_nf_delta_db` instead of per-stage dB values that did not
  sum; `cascade_analysis` key renamed to `stage_nf_contribution_pct`

### Removed
- `compute_cost_per_db` (USD per dB is not a meaningful ratio)
- `swerling_snr_adjustment` and `cfar_required_snr_adjustment` empirical
  step tables (superseded by exact statistics and the universal curve)
- Hand-fit taper-loss polynomials, GIT-style clutter constants, and the
  fabricated rain-cell extent model

## [0.7.0] - 2026-07-22

### Added
- `digitization_level` (element / subarray / analog) on `DigitalConfig`; ADC count, beamformer data rate, compute, and power now follow the digitized channel count (`Architecture.n_digital_channels`) instead of assuming one ADC per element
- ADC aperture-jitter model: `adc_effective_snr()` combines quantization and jitter noise; new `adc_jitter_ps_rms` and `adc_input_freq_hz` config fields and `adc_enob_effective` metric
- System dynamic range metric `dynamic_range_system_db` including the 10*log10(N_channels) array processing gain
- Digital section power in the DC budget: ADC power from the Walden figure of merit (`adc_fom_fj`) and beamformer power from `dsp_efficiency_gops_per_w`
- Receive chain power per element (`rf.rx_power_w_per_elem`) and radar transmit `duty_cycle` in the power model; new metrics `rf_avg_power_w`, `pa_dc_power_w`, `rx_dc_power_w`, `adc_power_w`, `dsp_power_w`
- Exact Swerling 1-4 detection probabilities via gamma-mixture of the noncentral chi-square detector statistics
- Example `06_dbf_architecture_trade.py` and config `dbf_architecture_doe.yaml`: digitization-level trade study with Pareto extraction
- Golden-case regression test (`tests/test_golden_case.py` + `tests/data/golden_dbf_case.json`)

### Fixed
- `default_architecture_builder` silently dropped `digital.*` and `reliability.*` DOE variables, so batch studies could not vary digital or reliability parameters
- `augment_doe` reused the caller's seed and duplicated the original samples instead of drawing new points
- Swerling 0 Pd used a Gaussian-tail approximation with identical dead-code branches; replaced with the exact Marcum Q (noncentral chi-square survival function)
- Radar equation double-counted pulse integration: an empirical n^0.8 gain was added on top of Albersheim's own n-pulse law; required SNR and integration gain now come from a single consistent law

## [0.6.0] - 2026-03-21

### Added
- Design optimization module (`trades/optimization.py`) with `optimize_design()` using scipy solvers
- `OptimizationResult` dataclass with best architecture, metrics, convergence info, and optional history
- Three solver backends: `differential_evolution`, `dual_annealing`, `minimize` (L-BFGS-B)
- Weighted multi-objective scalarization and requirement-based constraint penalties
- CLI `pasys optimize` command with `--objective`, `--sense`, `--method`, `--max-iter` options
- Unit tests for RF cascade models (`test_rf_cascade.py`): Friis NF, IIP3/OIP3, SFDR, MDS, cascade analysis
- Unit tests for digital models (`test_digital.py`): converters, bandwidth, beamformer ops, scheduling
- Optimization tests (`test_optimization.py`): single/multi-objective, constraints, integer vars, CLI E2E
- Example script `05_optimization.py`: DOE baseline vs optimizer comparison

## [0.5.0] - 2026-03-21

### Added
- Digital beamformer integration: `DigitalConfig` for ADC ENOB, data rate, and FPGA processing margin
- Radar YAML configs: `radar_basic.yaml` and `radar_doe.yaml` examples
- CLI end-to-end tests for run, doe, report, pareto, and sensitivity commands
- I/O round-trip tests for Parquet, CSV, and JSON export/import
- Digital metrics in reports (HTML and Markdown): `adc_enob`, `bf_data_rate_gbps`, `processing_margin_db`

### Fixed
- CLI `pasys doe` command: was reading nonexistent `config.design_space` instead of `config.doe`
- CLI `pasys sensitivity` command: same `design_space` bug, now reads DOE variables correctly

## [0.4.0] - 2026-02-01

### Added
- Digital array model for digital beamforming calculations
- RF cascade model for noise figure and gain cascade analysis
- Documentation site with MkDocs Material
- API reference with mkdocstrings
- User guides for all major features
- Tutorials for communications and radar trade studies
- Theory documentation for phased arrays and link budgets

### Fixed
- Ruff linting errors in models module
- MathJax rendering in documentation
- Markdown list formatting in documentation

## [0.3.0] - 2024-01-15

### Added
- Radar detection model with pulse integration
- `RadarDetectionScenario` for radar trade studies
- Radar equation calculator with Swerling models
- Detection probability and false alarm rate computations
- CLI commands: `pasys run`, `pasys doe`, `pasys report`, `pasys pareto`
- HTML and Markdown report generation
- Example: `03_radar_detection_trade.py`

### Changed
- Improved Pareto extraction algorithm efficiency
- Enhanced visualization with 3D trade space plots

### Fixed
- Hypervolume calculation for 3+ objectives

## [0.2.0] - 2024-01-01

### Added
- Design of Experiments (DOE) generation with LHS, random, and grid methods
- `BatchRunner` for parallel evaluation with progress tracking
- Pareto frontier extraction and ranking (weighted sum, TOPSIS)
- Scatter matrix visualization
- Parquet and CSV export functionality
- Requirements verification with pass/fail and margins
- `DesignSpace` for defining variable bounds and types

### Changed
- Refactored architecture configuration to use Pydantic v2
- Improved error handling for batch evaluation

### Fixed
- Array gain calculation for non-square arrays
- Case ID generation collision in augmented DOE

## [0.1.0] - 2023-12-15

### Added
- Initial release
- `Architecture` configuration: `ArrayConfig`, `RFChainConfig`, `CostConfig`
- `CommsLinkScenario` for communications link analysis
- Communications link budget model (`CommsLinkModel`)
- Free space path loss propagation model
- Power and cost models for SWaP-C analysis
- `Requirement` and `RequirementSet` for requirements management
- Pareto plot visualization
- YAML/JSON configuration loading
- Example: `01_comms_single_case.py`
- Example: `02_comms_doe_trade.py`
- Tutorial Jupyter notebook

### Dependencies
- Requires `phased-array-modeling>=1.2.0`
- Python 3.10+

[Unreleased]: https://github.com/jman4162/phased-array-systems/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/jman4162/phased-array-systems/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/jman4162/phased-array-systems/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/jman4162/phased-array-systems/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/jman4162/phased-array-systems/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/jman4162/phased-array-systems/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/jman4162/phased-array-systems/releases/tag/v0.1.0
