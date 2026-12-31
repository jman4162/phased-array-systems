"""Receive array reduced to one equivalent channel.

An active array has many inputs and one output, while a Friis cascade and the
radar equation want a two-port: one gain, one noise figure. This module turns a
set of per-element channels feeding a uniform combiner into that two-port.

The radar equation already carries the beamformer's combining gain in the
antenna directivity, so the channel handed to the cascade must leave it out.

References:
    - Holzman, E.L. "Defining Active Array Receive Gain and Noise Figure for
      Use in the Radar Equation", 2026 IEEE International Phased Array
      Symposium
    - Gatti, R.V., Dionigi, M. and Sorrentino, R. "Computation of gain, noise
      figure, and third-order intercept of active array antennas", IEEE Trans.
      Antennas Propag., vol. 52, no. 11, 2004
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import ArrayLike


def array_equivalent_channel(
    gains_db: ArrayLike,
    noise_figures_db: ArrayLike,
) -> dict[str, float]:
    """Reduce M receive channels and a uniform combiner to one channel.

    With channel gains g_m and noise factors f_m in linear units, signals in
    phase at the combiner and noise independent between channels:

        g_array = (sum sqrt(g_m))^2 / M
        f_array = sum(g_m f_m) / (sum sqrt(g_m))^2

    Both include the combining gain. Two channels leave it out, and differ in
    where they put the taper loss:

        equivalent:  g_eq  = g_array / M,   f_eq  = M f_array
        average:     g_avg = mean(g_m),     f_avg = sum(g_m f_m) / sum(g_m)

    with g_eq = eta_t g_avg and f_eq = f_avg / eta_t for taper efficiency
    eta_t. Pair the average channel with tapered gain, or the equivalent
    channel with the gain of the uniform aperture. Both give the same SNR for
    an antenna at 290 K. At other antenna temperatures only the average channel
    is exact in T_sys = T_ant + 290 (F - 1). This package uses that form and
    reports tapered gain (``g_peak_db``), so the average channel is the one to
    put first in ``rx_stages``.

    Args:
        gains_db: Gain of each channel from the element to the combiner input
            (dB), including its attenuator setting. Leave out the 1/M split
            of the combiner; include its dissipative loss. ``-inf`` is a path
            the combiner gives zero weight, which adds no signal and no noise.
            A load at the combiner input still adds its own noise: enter it as
            a deep pad, -80 dB with an 80 dB noise figure. A load ahead of a
            live LNA adds more, because the LNA amplifies it: enter the pad and
            the LNA in cascade, -55 dB and 83 dB for a 25 dB, 3 dB NF LNA.
            Failed channels also raise ``taper_loss_db``, and ``g_peak_db``
            does not include that rise: add it to ``system_loss_db``
        noise_figures_db: Noise figure of each channel over the same path (dB)

    Returns:
        Dictionary with:
            - array_gain_db: Signal gain with the combining gain included
              (Holzman Eq. 4)
            - array_nf_db: Noise figure with the combining gain included
              (Holzman Eq. 5); negative for most arrays, and not usable in a
              cascade
            - channel_gain_eq_db, channel_nf_eq_db: Equivalent channel
              (Holzman Eqs. 6 and 7)
            - channel_gain_avg_db, channel_nf_avg_db: Average channel
            - taper_efficiency: eta_t of the weights sqrt(g_m), 0 to 1
            - taper_loss_db: The same as a loss (positive dB)
            - n_channels: M

    Raises:
        ValueError: If the inputs are empty, not one-dimensional, of different
            lengths, not physical, or every channel has zero gain

    Examples:
        >>> ch = array_equivalent_channel([25.0] * 64, [3.0] * 64)
        >>> round(ch["channel_gain_avg_db"], 2), round(ch["channel_nf_avg_db"], 2)
        (25.0, 3.0)
        >>> round(ch["array_nf_db"], 2)  # combining gain folded in
        -15.06
    """
    g_db = np.asarray(gains_db, dtype=float)
    nf_db = np.asarray(noise_figures_db, dtype=float)
    if g_db.ndim != 1 or nf_db.ndim != 1:
        raise ValueError("gains_db and noise_figures_db must be one-dimensional")
    if g_db.size != nf_db.size:
        raise ValueError(
            f"gains_db and noise_figures_db must have the same length "
            f"({g_db.size} and {nf_db.size})"
        )
    if g_db.size == 0:
        raise ValueError("at least one channel is required")
    if np.isnan(g_db).any() or np.isposinf(g_db).any():
        raise ValueError("gains_db must be finite, or -inf for a path with zero weight")
    if not (np.isfinite(nf_db).all() and (nf_db >= 0.0).all()):
        raise ValueError("noise_figures_db must be finite and >= 0")
    if np.isneginf(g_db).all():
        raise ValueError("every channel has zero gain")

    # Scale out the strongest channel, so extreme gains neither overflow nor
    # vanish; the ratios below do not depend on it.
    ref_db = float(g_db.max())
    g = 10.0 ** ((g_db - ref_db) / 10.0)
    f = 10.0 ** (nf_db / 10.0)
    m = g.size

    g_eq = float(np.sqrt(g).sum() ** 2) / m**2
    g_avg = float(g.mean())
    f_avg = float((g * f).sum() / g.sum())
    # At most 1 by Cauchy-Schwarz; rounding can land a uniform array just above
    eta_t = min(1.0, g_eq / g_avg)

    combining_db = 10.0 * math.log10(m)
    taper_loss_db = abs(10.0 * math.log10(eta_t))
    gain_eq_db = ref_db + 10.0 * math.log10(g_eq)
    nf_avg_db = 10.0 * math.log10(f_avg)
    nf_eq_db = nf_avg_db + taper_loss_db

    return {
        "array_gain_db": gain_eq_db + combining_db,
        "array_nf_db": nf_eq_db - combining_db,
        "channel_gain_eq_db": gain_eq_db,
        "channel_nf_eq_db": nf_eq_db,
        "channel_gain_avg_db": ref_db + 10.0 * math.log10(g_avg),
        "channel_nf_avg_db": nf_avg_db,
        "taper_efficiency": eta_t,
        "taper_loss_db": taper_loss_db,
        "n_channels": float(m),
    }
