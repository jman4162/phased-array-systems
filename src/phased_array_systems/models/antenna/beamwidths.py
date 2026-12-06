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
    converted rather than copied: azimuth carries the 1/cos(scan) broadening of
    Curry Eq. (8.9) and elevation carries none, because the scan is azimuth-only.
    The analytic uniform-aperture widths are the last resort. ``fallback_used``
    is True whenever either plane did not come from its preferred key, so a
    result built on an estimate is never indistinguishable from a measured one.
    """
    cos_scan = math.cos(math.radians(scan_angle_deg))
    az_scan = _usable(metrics, "beamwidth_az_deg")
    el_scan = _usable(metrics, "beamwidth_el_deg")
    az_bs = _usable(metrics, "beamwidth_az_broadside_deg")
    el_bs = _usable(metrics, "beamwidth_el_broadside_deg")
    az_analytic, el_analytic = analytic_broadside

    if at_scan:
        primary_az, primary_el = az_scan, el_scan
        az_candidates = (
            az_scan,
            None if az_bs is None else az_bs / cos_scan,
            az_analytic / cos_scan,
        )
        el_candidates = (el_scan, el_bs, el_analytic)
    else:
        primary_az, primary_el = az_bs, el_bs
        az_candidates = (
            az_bs,
            None if az_scan is None else az_scan * cos_scan,
            az_analytic,
        )
        el_candidates = (el_bs, el_scan, el_analytic)

    az = next(v for v in az_candidates if v is not None)
    el = next(v for v in el_candidates if v is not None)
    return az, el, primary_az is None or primary_el is None
