"""Beamwidth lookup shared by every consumer of the antenna metrics.

The track block, the search timeline and ``RadarModel``'s clutter cell all read
the antenna widths out of a metrics dict. Each used to do it differently: the
track block substituted a fixed 5-degree beam for a NaN, and ``RadarModel``
read the keys with no guard at all, so a NaN elevation width made rain clutter
vanish from the SCR. This module is the one place that decides which width a
consumer gets and records when it had to fall back.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def analytic_broadside_beamwidths(
    nx: int, ny: int, dx_lambda: float, dy_lambda: float
) -> tuple[float, float]:
    """Uniform-aperture half-power widths at broadside, 0.886 / (N d), in degrees.

    The same closed form ``PhasedArrayAdapter``'s analytical path reports, used
    here as the last resort when a metrics dict carries no usable width.
    """
    return (
        math.degrees(0.886 / (nx * dx_lambda)),
        math.degrees(0.886 / (ny * dy_lambda)),
    )


def scan_broadened_width_deg(broadside_deg: float, scan_angle_deg: float) -> float:
    """Half-power width at a scan angle, from the broadside width, in degrees.

    What is scan-invariant is the beam's extent in direction-cosine space,
    du = 2 sin(theta_B / 2). Mapping that back to angle around
    u0 = sin(scan) gives arcsin(u0 + du/2) - arcsin(u0 - du/2), which agrees
    with Curry Eq. (8.9)'s theta_B / cos(scan) to first order in theta_B and
    stays bounded where 1/cos does not: for a 6.35-degree beam at 85 degrees
    this gives 20 degrees against 73. The upper edge is clipped at endfire, and
    the scan is clipped to [0, 90] so a value that bypassed the scenario's
    bounds still yields a finite, positive width.

    A width of 180 degrees or more is returned unchanged. The 0.886/(N d)
    estimate passes 180 degrees for N d < 0.28 wavelengths, where it has left
    its domain and sin(theta_B / 2) is no longer monotonic (338 degrees mapped
    to 22).
    """
    if math.isnan(broadside_deg) or broadside_deg >= 180.0:
        return broadside_deg
    scan = min(abs(scan_angle_deg), 90.0)
    u0 = math.sin(math.radians(scan))
    half_du = math.sin(math.radians(broadside_deg) / 2.0)
    upper = math.asin(min(1.0, u0 + half_du))
    lower = math.asin(max(-1.0, u0 - half_du))
    return math.degrees(upper - lower)


def broadside_width_from_scanned_deg(scanned_deg: float, scan_angle_deg: float) -> float:
    """Exact inverse of :func:`scan_broadened_width_deg`.

    With a = arcsin(u0 + h) and b = arcsin(u0 - h), the scanned width is
    W = a - b and sin a + sin b = 2 u0, so sin((a + b)/2) = u0 / cos(W/2) and
    h = cos((a + b)/2) sin(W/2). When the upper edge is clipped at endfire,
    W = pi/2 - b instead and h = u0 - cos(W). The two branches meet at the
    clipping boundary. The broadside width is 2 arcsin(h); at zero scan this
    returns its input.
    """
    if math.isnan(scanned_deg) or scanned_deg >= 180.0:
        return scanned_deg
    scan = min(abs(scan_angle_deg), 90.0)
    u0 = math.sin(math.radians(scan))
    width = math.radians(scanned_deg)
    ratio = u0 / math.cos(width / 2.0)
    if ratio <= 1.0 and math.asin(ratio) + width / 2.0 <= math.pi / 2.0:
        half_du = math.sqrt(max(0.0, 1.0 - ratio * ratio)) * math.sin(width / 2.0)
    else:
        half_du = u0 - math.cos(width)
    return math.degrees(2.0 * math.asin(min(1.0, max(0.0, half_du))))


def _usable(metrics: Mapping[str, Any], key: str) -> float | None:
    """The width under ``key`` if it is a finite positive number, else None.

    NaN needs the explicit check: it is truthy, so ``value or default`` passes
    it through, and every ``<= 0`` guard downstream compares False against it.
    Zero and negative widths are rejected too; they raise deep inside
    ``angle_sigma_deg`` or zero the clutter cell.
    """
    value = metrics.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value > 0 else None


def resolve_beamwidths(
    metrics: Mapping[str, Any],
    *,
    at_scan: bool,
    scan_angle_deg: float,
    analytic_broadside: tuple[float, float],
) -> tuple[float, float, bool]:
    """(azimuth, elevation, fallback_used) widths in degrees for one consumer.

    ``at_scan=True`` is for consumers that look in one direction (measurement
    accuracy, the clutter cell): they want ``beamwidth_{az,el}_deg``, the widths
    at the scan angle. ``at_scan=False`` is for the search timeline, which tiles
    the whole volume and wants ``beamwidth_{az,el}_broadside_deg``.

    When the preferred key is missing or unusable, the other convention is
    converted rather than copied: azimuth carries the scan broadening of
    :func:`scan_broadened_width_deg` (Curry Eq. (8.9) to first order) and
    elevation carries none, because the scan is azimuth-only.
    The analytic uniform-aperture widths are the last resort. ``fallback_used``
    is True whenever either plane did not come from its preferred key, so a
    result built on an estimate is never indistinguishable from a measured one.
    """
    az_scan = _usable(metrics, "beamwidth_az_deg")
    el_scan = _usable(metrics, "beamwidth_el_deg")
    az_bs = _usable(metrics, "beamwidth_az_broadside_deg")
    el_bs = _usable(metrics, "beamwidth_el_broadside_deg")
    az_analytic, el_analytic = analytic_broadside

    if at_scan:
        primary_az, primary_el = az_scan, el_scan
        az_candidates = (
            az_scan,
            None if az_bs is None else scan_broadened_width_deg(az_bs, scan_angle_deg),
            scan_broadened_width_deg(az_analytic, scan_angle_deg),
        )
        el_candidates = (el_scan, el_bs, el_analytic)
    else:
        primary_az, primary_el = az_bs, el_bs
        az_candidates = (
            az_bs,
            None if az_scan is None else broadside_width_from_scanned_deg(az_scan, scan_angle_deg),
            az_analytic,
        )
        el_candidates = (el_bs, el_scan, el_analytic)

    az = next(v for v in az_candidates if v is not None)
    el = next(v for v in el_candidates if v is not None)
    return az, el, primary_az is None or primary_el is None
