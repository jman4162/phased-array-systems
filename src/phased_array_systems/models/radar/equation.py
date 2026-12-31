"""Radar range equation model."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from scipy.optimize import brentq

from phased_array_systems.architecture import Architecture
from phased_array_systems.constants import C_LIGHT, K_B, W_TO_DBW
from phased_array_systems.models.radar.cfar import cfar_loss_db
from phased_array_systems.models.radar.clutter import (
    compute_resolution_cell_area,
    compute_resolution_volume,
    compute_scnr,
    compute_scr,
    ground_clutter_rcs,
    rain_clutter_rcs,
    sea_clutter_rcs,
)
from phased_array_systems.models.radar.detection import compute_pd_from_snr, compute_snr_for_pd
from phased_array_systems.models.radar.integration import coherent_integration_gain
from phased_array_systems.models.radar.propagation import (
    atmospheric_loss_db,
    rain_attenuation_db,
)
from phased_array_systems.models.radar.propagation import (
    grazing_angle_deg as compute_grazing_angle,
)
from phased_array_systems.models.rf.cascade import system_noise_temperature
from phased_array_systems.scenarios import RadarDetectionScenario
from phased_array_systems.types import MetricsDict


@lru_cache(maxsize=256)
def _required_snr(pd: float, pfa: float, swerling: int, n_pulses: int) -> float:
    """Cached exact required per-pulse SNR (noncoherent statistics).

    The (pd, pfa, swerling, n_pulses) tuple is constant across the cases
    of a DOE study, so the brentq/quad inversion runs once per study
    rather than once per case.
    """
    return compute_snr_for_pd(
        pd=pd,
        pfa=pfa,
        swerling=swerling,  # type: ignore[arg-type]
        n_pulses=n_pulses,
        integration="noncoherent",
    )


def _propagation_losses(
    scenario: RadarDetectionScenario, range_m: float
) -> tuple[float, float, float]:
    """Grazing angle (deg) and two-way gas and rain losses (dB) at a range."""
    if scenario.grazing_angle_deg is not None:
        grazing_angle = scenario.grazing_angle_deg
    else:
        grazing_angle = compute_grazing_angle(
            range_m,
            scenario.antenna_height_m,
            scenario.target_height_m,
        )
        grazing_angle = max(0.5, min(90.0, grazing_angle))

    atmos_loss = 0.0
    if scenario.include_atmos_loss:
        atmos_loss = atmospheric_loss_db(
            scenario.freq_hz,
            range_m,
            elevation_deg=grazing_angle,
            temperature_c=scenario.temperature_c,
            humidity_pct=scenario.humidity_pct,
        )

    rain_loss = 0.0
    if scenario.rain_rate_mm_hr > 0:
        rain_loss = rain_attenuation_db(scenario.freq_hz, range_m, scenario.rain_rate_mm_hr)

    return grazing_angle, atmos_loss, rain_loss


# Fastest growth of propagation loss at any range, relative to the first metre. Gas
# loss never exceeds 1. Rain reaches 1.9 near 15 km, where the ITU-R P.530 path
# factor changes quickest.
_MAX_LOSS_GROWTH = 2.5


def _zero_margin_range_m(
    scenario: RadarDetectionScenario, snr_margin_db: float, propagation_loss_db: float
) -> float:
    """Nearest range at which a noise-limited margin reaches zero (m).

    The margin is 40 log10(R_free / R) less the propagation loss at R, where
    R_free is the range without that loss. Modeled gas loss can fall at long
    range, because the computed grazing angle rises there, so the margin may
    cross zero more than once. The search starts from R_free and not from
    scenario.range_m, so the answer does not depend on where the case is
    evaluated. It works in log10(R) because the loss can reach thousands of dB.

    The growth of the loss is bounded (_MAX_LOSS_GROWTH), so the margin in hand
    sets how far the search can move without passing a crossing. Steps stop
    shrinking at 0.05% in range, so a dip that only just reaches zero, by a few
    hundredths of a dB, can still be passed.
    """
    farthest = math.log10(scenario.range_m) + (snr_margin_db + propagation_loss_db) / 40.0
    if propagation_loss_db == 0.0:
        return float(10.0**farthest)

    def loss_db(log_range: float) -> float:
        _, atmos_loss, rain_loss = _propagation_losses(scenario, 10.0**log_range)
        return atmos_loss + rain_loss

    def margin_db(log_range: float) -> float:
        return 40.0 * (farthest - log_range) - loss_db(log_range)

    min_step, max_step = 0.0002, 0.05
    loss_db_per_m = loss_db(0.0)
    # Loss averaged over the path is never above its first-metre rate. Start where
    # that rate would still leave margin.
    low = farthest
    while 40.0 * (farthest - low) <= loss_db_per_m * 10.0**low:
        low -= max_step
    # Walk outward to the first crossing. There is one by R_free, where all of
    # the margin is gone and only the loss is left.
    margin = margin_db(low)
    while True:
        growth_db_per_m = _MAX_LOSS_GROWTH * loss_db_per_m
        steepest = 40.0 + math.log(10.0) * growth_db_per_m * 10.0 ** (low + max_step)
        high = min(low + min(max(margin / steepest, min_step), max_step), farthest)
        margin = margin_db(high)
        if margin <= 0.0 or high >= farthest:
            return float(10.0 ** brentq(margin_db, low, high, xtol=1e-12))
        low = high


class RadarModel:
    """Radar range equation calculator.

    Implements the monostatic radar range equation:

        P_r = (P_t * G^2 * λ^2 * σ) / ((4π)^3 * R^4 * L_sys)

    Or in dB form:
        SNR = P_t + 2*G + 2*λ_dB + σ_dBsm - 4*R_dB - L_sys - (4π)^3_dB - N_dB

    Where:
        P_t = Peak transmit power (W)
        G = Antenna gain (same for Tx/Rx in monostatic)
        λ = Wavelength (m)
        σ = Target radar cross section (m^2)
        R = Range to target (m)
        L_sys = System losses: system_loss_db, plus the one-way transmit loss
            of a passive feed
        N = Noise power = k*T_sys*B, T_sys = T_ant + 290*(L_feed*F - 1) at the
            antenna terminals, where L_feed is the one-way receive loss of a
            passive feed (1 if there is none)

    Attributes:
        name: Model block name for identification
    """

    name: str = "radar"

    def evaluate(
        self,
        arch: Architecture,
        scenario: RadarDetectionScenario,
        context: dict[str, Any],
    ) -> MetricsDict:
        """Evaluate radar detection performance.

        Args:
            arch: Architecture configuration
            scenario: Radar detection scenario
            context: Additional context (may include antenna metrics):
                - g_peak_db: Antenna gain at the scan angle, scan loss already
                  removed (uses this if provided)
                - scan_loss_db: Scan loss, applied only when g_peak_db is
                  absent and the boresight directivity is used instead
                - beamwidth_az_deg: Azimuth beamwidth (for clutter cell)
                - beamwidth_el_deg: Elevation beamwidth (for clutter cell)
                - feed_loss_in_cascade: True when cascade_nf_db already holds
                  the feed network loss, which is then not charged here

        Returns:
            Dictionary with radar metrics:
                - peak_power_w: Peak transmit power (W)
                - peak_power_dbw: Peak transmit power (dBW)
                - g_ant_db: Antenna gain (dB)
                - wavelength_m: Wavelength (m)
                - target_rcs_dbsm: Target RCS (dBsm)
                - target_rcs_m2: Target RCS (m^2)
                - range_m: Target range (m)
                - noise_power_dbw: Noise power (dBW)
                - noise_temp_system_k: System noise temperature at the antenna
                  terminals (K), including a passive feed
                - noise_figure_used_db: Receiver noise figure (dB), without a
                  passive feed
                - system_loss_db: Losses taken from the signal (dB), including
                  the transmit loss of a passive feed
                - snr_single_pulse_db: Single-pulse SNR (dB)
                - integration_gain_db: Integration gain (dB)
                - snr_integrated_db: Integrated SNR (dB)
                - snr_required_db: Required SNR for Pd/Pfa (dB)
                - snr_margin_db: SNR margin (dB)
                - pd_achieved: Achieved probability of detection
                - detection_range_m: Max detection range for required Pd (m)
                - clutter_rcs_dbsm: Clutter RCS if applicable (dBsm)
                - scr_db: Signal-to-clutter ratio if applicable (dB)
                - scnr_db: Signal-to-clutter-plus-noise ratio (dB)
                - atmos_loss_db: Two-way atmospheric loss (dB)
                - rain_loss_db: Two-way rain attenuation (dB)
                - cfar_loss_db: CFAR processing loss (dB)
        """
        # Get antenna gain from context or compute approximate.  The antenna
        # adapter's g_peak_db already has scan loss removed, so scan_loss_db
        # applies only to the boresight approximation (as in the link budget).
        if "g_peak_db" in context:
            g_ant_db = context["g_peak_db"]
        else:
            # Approximate gain for uniform rectangular array
            # G ≈ 4*pi*A/λ^2 = 4*pi * (nx*dx) * (ny*dy) when spacing in wavelengths
            aperture_lambda_sq = (
                arch.array.nx * arch.array.dx_lambda * arch.array.ny * arch.array.dy_lambda
            )
            g_ant_linear = 4 * math.pi * aperture_lambda_sq
            g_ant_db = 10 * math.log10(g_ant_linear)

            # Apply scan loss if provided
            if "scan_loss_db" in context:
                g_ant_db -= context["scan_loss_db"]

        # The widths at the scan angle, through the same guarded lookup the
        # track block uses. Read raw, a NaN elevation width passed through the
        # clutter cell volume, the max() floors downstream swallowed it, and
        # rain clutter vanished from the SCR.
        from phased_array_systems.models.antenna.beamwidths import (
            analytic_broadside_beamwidths,
            resolve_beamwidths,
        )

        beamwidth_az_deg, beamwidth_el_deg, beamwidth_fallback_used = resolve_beamwidths(
            context,
            at_scan=True,
            scan_angle_deg=scenario.scan_angle_deg,
            analytic_broadside=analytic_broadside_beamwidths(
                arch.array.nx, arch.array.ny, arch.array.dx_lambda, arch.array.dy_lambda
            ),
        )

        # Transmit power (peak)
        n_elements = arch.array.n_elements
        peak_power_w = arch.rf.tx_power_w_per_elem * n_elements
        peak_power_dbw = W_TO_DBW(peak_power_w)

        # Wavelength
        wavelength_m = C_LIGHT / scenario.freq_hz
        wavelength_db = 10 * math.log10(wavelength_m)

        # Range resolution
        range_resolution_m = scenario.range_resolution_m

        # System losses. A passive feed is crossed on transmit, charged here, and
        # again on receive, charged in the system temperature below. A feed
        # already counted in the RX cascade (it sits behind the element
        # amplifiers) must not be charged again, and one that drives the element
        # PAs takes nothing from the power they radiate.
        feed_loss_db = 0.0 if context.get("feed_loss_in_cascade") else arch.rf.feed_loss_db
        tx_feed_loss_db = 0.0 if arch.feed_drives_element_pas else feed_loss_db
        system_loss_db = tx_feed_loss_db + arch.rf.system_loss_db

        # Target RCS
        rcs_dbsm = scenario.target_rcs_dbsm
        rcs_m2 = 10 ** (rcs_dbsm / 10)

        # Range
        range_m = scenario.range_m
        range_db = 10 * math.log10(range_m)

        # Grazing angle and propagation losses
        grazing_angle, atmos_loss, rain_loss = _propagation_losses(scenario, range_m)
        propagation_loss_db = atmos_loss + rain_loss

        # Noise convention: rx_noise_temp_k is the ANTENNA temperature.
        # T_sys = T_ant + T0*(L_feed*F - 1) at the antenna terminals, where g_ant_db
        # is defined, and N = k*T_sys*B. Cascaded NF from context (RF cascade
        # model) wins over the flat arch.rf value, matching the comms link budget.
        nf_raw = context.get("cascade_nf_db", arch.rf.noise_figure_db)
        nf_db = float(nf_raw) if isinstance(nf_raw, (int, float)) else arch.rf.noise_figure_db
        t_sys_k = system_noise_temperature(
            scenario.rx_noise_temp_k, nf_db, line_loss_db=feed_loss_db
        )["system_temp_k"]
        noise_power_dbw = W_TO_DBW(K_B * t_sys_k * scenario.bandwidth_hz)

        # Radar equation constant: (4π)^3 in dB
        radar_constant_db = 30 * math.log10(4 * math.pi)  # ≈ 32.98 dB

        # Single-pulse SNR (monostatic radar equation in dB)
        # SNR = Pt + 2*G + 2*λ_dB + σ - 4*R_dB - L - (4π)^3_dB - N - L_prop
        snr_single_db = (
            peak_power_dbw
            + 2 * g_ant_db
            + 2 * wavelength_db
            + rcs_dbsm
            - 4 * range_db
            - system_loss_db
            - radar_constant_db
            - noise_power_dbw
            - propagation_loss_db
        )

        # Clutter calculations
        clutter_rcs_dbsm = -100.0  # Default: no clutter
        scr_db = 100.0  # Default: no clutter (infinite SCR)

        if scenario.clutter_type != "none":
            # Compute resolution cell area/volume
            cell_area = compute_resolution_cell_area(range_m, range_resolution_m, beamwidth_az_deg)
            cell_volume = compute_resolution_volume(
                range_m, range_resolution_m, beamwidth_az_deg, beamwidth_el_deg
            )

            if scenario.clutter_type == "sea":
                clutter_rcs_dbsm = sea_clutter_rcs(
                    scenario.sea_state,
                    grazing_angle,
                    scenario.freq_hz,
                    cell_area,
                    scenario.polarization,
                )
            elif scenario.clutter_type == "ground":
                clutter_rcs_dbsm = ground_clutter_rcs(
                    scenario.terrain_type,
                    grazing_angle,
                    scenario.freq_hz,
                    cell_area,
                )
            elif scenario.clutter_type == "rain":
                clutter_rcs_dbsm = rain_clutter_rcs(
                    scenario.rain_rate_mm_hr,
                    scenario.freq_hz,
                    cell_volume,
                )

            scr_db = compute_scr(rcs_dbsm, clutter_rcs_dbsm)

        # MTI clutter suppression, when a canceller is configured. Without it a
        # ground-based radar looking at clutter is judged undetectable, which
        # misrepresents every real MTI system. Improvement factor rather than
        # clutter attenuation is applied, because I = G*CA carries both the
        # filter's gain on the target and its rejection of clutter, and it is
        # the SCR that the detection budget consumes.
        mti_improvement_db = 0.0
        mti_thermal_loss_db = 0.0
        mti_metrics: MetricsDict = {}
        # Set when a canceller runs: the SCNR and SCR the canceller can take the
        # target down to (see where they are applied, after the SCNR).
        mti_scnr_floor_db: float | None = None
        mti_scr_floor_db = 0.0
        if scenario.mti_n_pulse is not None and scenario.clutter_type != "none":
            from phased_array_systems.models.radar.mti import (
                MTI_IMPROVEMENT_FLOOR_DB,
                blind_speed_ms,
                clutter_spectral_std_hz,
                doppler_in_null,
                doppler_shift_hz,
                mti_improvement_factor,
                mti_improvement_factor_at_doppler,
                mti_signal_gain,
                mti_target_gain,
                normalized_clutter_spread_rad,
                unambiguous_range_m,
            )

            # RadarDetectionScenario's validator rejects this at load, but
            # model_copy and setattr skip validators, so check rather than assert.
            if scenario.prf_hz is None:
                raise ValueError("mti_n_pulse requires prf_hz")
            sigma_omega = normalized_clutter_spread_rad(
                clutter_spectral_std_hz(scenario.clutter_velocity_std_ms, scenario.wavelength_m),
                scenario.prf_hz,
            )

            v_blind = blind_speed_ms(scenario.prf_hz, scenario.wavelength_m)
            mti_metrics["mti_blind_speed_ms"] = v_blind
            mti_metrics["mti_unambiguous_range_m"] = unambiguous_range_m(scenario.prf_hz)

            averaged = mti_improvement_factor(scenario.mti_n_pulse, sigma_omega)
            if scenario.target_radial_velocity_ms is None:
                # Target velocity unknown: credit the Doppler-averaged gain.
                improvement = averaged
            else:
                # Target velocity known: credit what the filter does to *this*
                # target. The averaged figure is not merely optimistic at a
                # blind speed, it is qualitatively wrong: the canceller nulls
                # the target along with the clutter, and the averaged model
                # still reports a detection.
                #
                # Penalty only, on both paths. At a favourable Doppler the
                # canceller combines pulses coherently and |H|^2 exceeds the
                # noise gain G (by 2x for N = 2, 8/3x for N = 3). The
                # integration budget below already treats the canceller outputs
                # as independent samples, so crediting that coherent gain as
                # well would count it twice. A known velocity can therefore
                # lower the credited figure below the Doppler average, never
                # raise it above.
                f_d = doppler_shift_hz(scenario.target_radial_velocity_ms, scenario.wavelength_m)
                omega_d = 2.0 * math.pi * f_d / scenario.prf_hz
                mti_metrics["target_doppler_hz"] = f_d
                improvement = min(
                    averaged,
                    mti_improvement_factor_at_doppler(scenario.mti_n_pulse, sigma_omega, omega_d),
                )

                # The same response on the thermal path. The canceller passes
                # noise with power gain G and the target with |H(omega_d)|^2, so
                # the target's SNR changes by |H|^2 / G. Crediting the response
                # to the SCR alone left a target near a blind speed detected
                # whenever the clutter was weak. Zero Doppler and the blind
                # speeds (see NULL_DOPPLER_TOLERANCE_RAD) remove the target.
                relative_gain = mti_target_gain(scenario.mti_n_pulse, omega_d) / mti_signal_gain(
                    scenario.mti_n_pulse
                )
                if doppler_in_null(omega_d) or relative_gain <= 0.0:
                    mti_thermal_loss_db = math.inf
                elif relative_gain < 1.0:
                    mti_thermal_loss_db = -10.0 * math.log10(relative_gain)
                # Reported to the floor, so it rises monotonically to the null;
                # the detection budget below uses the full response.
                mti_metrics["mti_target_snr_loss_db"] = min(
                    mti_thermal_loss_db, -MTI_IMPROVEMENT_FLOOR_DB
                )
                # Reported only when the velocity is known; without it the
                # answer is unknown, and False would pass a "not near blind"
                # requirement on no evidence.
                mti_metrics["mti_target_near_blind"] = mti_thermal_loss_db > 1.0

            improvement_db = 10.0 * math.log10(improvement) if improvement > 0 else -math.inf

            # The ceiling is physical: the canceller model is unbounded
            # (infinite for perfectly stationary clutter) while real MTI is held
            # to roughly 30-60 dB by transmitter stability, phase noise and
            # converter dynamic range.
            limit = scenario.mti_improvement_limit_db
            if limit is None and improvement_db == math.inf:
                # Perfectly stationary clutter, or a spread so narrow the residue
                # underflows. The validator rejects both at load; this catches a
                # scenario that skipped validation rather than writing inf to
                # the metrics.
                raise ValueError(
                    "MTI improvement is unbounded (the clutter cancels perfectly) and "
                    "mti_improvement_limit_db is None; set a ceiling"
                )
            if limit is not None and improvement_db > limit:
                mti_improvement_db = float(limit)
                mti_metrics["mti_improvement_limited"] = True
            else:
                mti_improvement_db = improvement_db
                mti_metrics["mti_improvement_limited"] = False

            # The floor is numerical, not physical. In the null the improvement
            # and the target's SNR are zero (log -inf), and just outside it they
            # are hundreds of dB down: -Infinity is not valid JSON, and a -500 dB
            # measurement SNR underflows the tracking index and aborts the
            # track chain. The canceller may therefore take the SCNR no lower
            # than min(pre-canceller SCNR - 60 dB, -60 dB), and the SCR
            # likewise. Applied to every target, so the metrics fall
            # continuously to the floor as the velocity nears a blind speed and
            # the null is their limit. Bounding the attenuation instead would
            # leave a strong close-range target detectable in the null. The
            # floor sits 60 dB under a weak target's own SCNR rather than at it,
            # so a canceller loss on a target already below -60 dB is still
            # shown instead of erased.
            mti_scnr_floor_db = min(
                compute_scnr(snr_single_db, scr_db) + MTI_IMPROVEMENT_FLOOR_DB,
                MTI_IMPROVEMENT_FLOOR_DB,
            )
            mti_scr_floor_db = min(scr_db + MTI_IMPROVEMENT_FLOOR_DB, MTI_IMPROVEMENT_FLOOR_DB)
            scr_db += mti_improvement_db
            mti_improvement_db = max(mti_improvement_db, MTI_IMPROVEMENT_FLOOR_DB)

        # Compute SCNR (signal-to-clutter-plus-noise ratio). snr_single_db stays
        # the radar-equation figure in the metrics; the canceller's effect on
        # the target enters here.
        scnr_db = compute_scnr(snr_single_db - mti_thermal_loss_db, scr_db)
        if mti_scnr_floor_db is not None:
            # True when the floor binds: the canceller took the target 60 dB
            # or more below its own SCNR and below -60 dB, in the null or
            # close enough that nothing usable is left.
            mti_metrics["mti_target_nulled"] = bool(scnr_db < mti_scnr_floor_db)
            scnr_db = max(scnr_db, mti_scnr_floor_db)
            scr_db = max(scr_db, mti_scr_floor_db)

        # CFAR loss
        cfar_loss = 0.0
        if scenario.cfar_type != "none":
            cfar_loss = cfar_loss_db(
                scenario.cfar_type,
                scenario.cfar_ref_cells,
                scenario.pfa,
            )

        # Integration gain and required SNR must come from the same law to
        # avoid double-counting. Both use the exact detection statistics
        # (noncentral chi-square / gamma mixtures), so target fluctuation
        # affects the margin consistently; the implied noncoherent gain is
        # the drop in required single-pulse SNR vs n=1.
        n_pulses = scenario.n_pulses
        swerling = scenario.swerling

        # An N-pulse canceller run over the dwell returns n_pulses - N + 1
        # outputs, so the integration budget cannot go on crediting all of them.
        # Without this a 1-pulse dwell through a 3-pulse canceller was accepted
        # and awarded the full three-pulse improvement (the scenario validator
        # now rejects that outright) while a 10-pulse dwell kept a full 10-pulse
        # integration gain it no longer has.
        #
        # Approximation: an MTI canceller correlates the noise between adjacent
        # outputs, so the true post-MTI integration gain is somewhat below the
        # independent-sample figure used here. Modelling that needs the output
        # covariance and is out of scope; this is the standard design-time
        # accounting and it errs on the optimistic side by well under a dB.
        n_integrated = n_pulses
        if scenario.mti_n_pulse is not None and scenario.clutter_type != "none":
            if n_pulses < scenario.mti_n_pulse:
                # Rejected at load; reachable only through model_copy or
                # setattr, which skip validators. Clamping to one output
                # credited a dwell with a canceller it cannot run.
                raise ValueError(
                    f"n_pulses ({n_pulses}) is shorter than the {scenario.mti_n_pulse}-pulse "
                    "canceller it feeds"
                )
            n_integrated = n_pulses - scenario.mti_n_pulse + 1

        snr_required_db = _required_snr(
            pd=scenario.pd_required,
            pfa=scenario.pfa,
            swerling=swerling,
            n_pulses=1,
        )
        if scenario.integration_type == "coherent":
            integration_gain_db = coherent_integration_gain(n_integrated)
        else:
            snr_required_single_db = _required_snr(
                pd=scenario.pd_required,
                pfa=scenario.pfa,
                swerling=swerling,
                n_pulses=n_integrated,
            )
            integration_gain_db = snr_required_db - snr_required_single_db

        # Integrated SCNR (use SCNR when clutter is present, SNR otherwise)
        effective_snr_single = scnr_db if scenario.clutter_type != "none" else snr_single_db

        # The SNR available to a *measurement*, which is not the same quantity
        # as the SNR the detection budget works in. A CFAR loss is a threshold
        # penalty, not a reduction in received signal power, so it belongs in
        # the detection margin and nowhere near sigma = dR / sqrt(2 SNR). This
        # is the number models/radar/tracking.py consumes; see
        # docs/theory/track-accuracy.md for what the integration term means
        # for a noncoherent dwell.
        snr_measurement_db = effective_snr_single + integration_gain_db

        snr_integrated_db = snr_measurement_db - cfar_loss

        # SNR margin (snr_required_db is referenced to the integrated SNR)
        snr_margin_db = snr_integrated_db - snr_required_db

        # Achieved Pd from per-pulse SNR using exact n-pulse statistics
        pd_achieved = compute_pd_from_snr(
            effective_snr_single - cfar_loss,
            scenario.pfa,
            swerling=swerling,
            n_pulses=n_integrated,
            integration=scenario.integration_type,
        )

        # Detection range (range where margin = 0). Against noise, solve with the
        # losses that depend on range. Against clutter the margin does not follow
        # R^4, since the resolution cell and the clutter return change with range
        # too, so scaling by R^4 is an estimate. A target the canceller has
        # removed is not detected at any range.
        if scenario.clutter_type == "none":
            detection_range_m = _zero_margin_range_m(scenario, snr_margin_db, propagation_loss_db)
        elif mti_metrics.get("mti_target_nulled"):
            detection_range_m = 0.0
        else:
            detection_range_m = range_m * 10 ** (snr_margin_db / 40)

        metrics: MetricsDict = {
            # Power
            "peak_power_w": peak_power_w,
            "peak_power_dbw": peak_power_dbw,
            # Antenna
            "g_ant_db": g_ant_db,
            # Target/Environment
            "wavelength_m": wavelength_m,
            "target_rcs_dbsm": rcs_dbsm,
            "target_rcs_m2": rcs_m2,
            "range_m": range_m,
            "grazing_angle_deg": grazing_angle,
            # Noise
            "noise_power_dbw": noise_power_dbw,
            "noise_temp_system_k": t_sys_k,
            "noise_figure_used_db": nf_db,
            "system_loss_db": system_loss_db,
            # Propagation losses
            "atmos_loss_db": atmos_loss,
            "rain_loss_db": rain_loss,
            "propagation_loss_db": propagation_loss_db,
            # Clutter
            "clutter_type": scenario.clutter_type,
            "clutter_rcs_dbsm": clutter_rcs_dbsm,
            "scr_db": scr_db,
            "scnr_db": scnr_db,
            # CFAR
            "cfar_type": scenario.cfar_type,
            "cfar_loss_db": cfar_loss,
            # SNR
            "snr_single_pulse_db": snr_single_db,
            "integration_gain_db": integration_gain_db,
            "snr_measurement_db": snr_measurement_db,
            "snr_integrated_db": snr_integrated_db,
            "snr_required_db": snr_required_db,
            "snr_margin_db": snr_margin_db,
            # Detection
            "pd_achieved": pd_achieved,
            "pd_required": scenario.pd_required,
            "pfa": scenario.pfa,
            "swerling": swerling,
            "n_pulses": n_pulses,
            "n_pulses_effective": n_integrated,
            "integration_type": scenario.integration_type,
            "detection_range_m": detection_range_m,
            "beamwidth_fallback_used": beamwidth_fallback_used,
        }

        # Emitted only when a canceller is configured, so a run without MTI
        # produces exactly the keys it did before.
        if scenario.mti_n_pulse is not None and scenario.clutter_type != "none":
            metrics["mti_improvement_db"] = mti_improvement_db
            metrics["mti_n_pulse"] = scenario.mti_n_pulse
            metrics.update(mti_metrics)

        return metrics


def compute_detection_range(
    peak_power_w: float,
    g_ant_db: float,
    freq_hz: float,
    rcs_dbsm: float,
    noise_temp_k: float,
    bandwidth_hz: float,
    noise_figure_db: float,
    system_loss_db: float,
    snr_required_db: float,
) -> float:
    """Compute maximum detection range from radar parameters.

    Standalone function for quick range calculations without
    full Architecture/Scenario objects.

    Args:
        peak_power_w: Peak transmit power (W)
        g_ant_db: Antenna gain (dB)
        freq_hz: Operating frequency (Hz)
        rcs_dbsm: Target RCS (dBsm)
        noise_temp_k: Antenna noise temperature T_ant (K); the receiver
            contribution comes from noise_figure_db, as in RadarModel
        bandwidth_hz: Receiver bandwidth (Hz)
        noise_figure_db: Receiver noise figure (dB, referenced to 290 K)
        system_loss_db: Total system losses (dB)
        snr_required_db: Required SNR for detection (dB)

    Returns:
        Maximum detection range in meters
    """
    # Convert to dB
    pt_dbw = W_TO_DBW(peak_power_w)
    wavelength_m = C_LIGHT / freq_hz
    wavelength_db = 10 * math.log10(wavelength_m)
    t_sys_k = noise_temp_k + 290.0 * (10.0 ** (noise_figure_db / 10.0) - 1.0)
    noise_power_dbw = W_TO_DBW(K_B * t_sys_k * bandwidth_hz)
    radar_constant_db = 30 * math.log10(4 * math.pi)

    # Solve for range: 4*R_dB = Pt + 2*G + 2*λ_dB + σ - L - const - N - SNR_req
    four_r_db = (
        pt_dbw
        + 2 * g_ant_db
        + 2 * wavelength_db
        + rcs_dbsm
        - system_loss_db
        - radar_constant_db
        - noise_power_dbw
        - snr_required_db
    )

    r_db = four_r_db / 4
    range_m = 10 ** (r_db / 10)

    return range_m
