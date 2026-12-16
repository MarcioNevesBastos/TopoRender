"""NOAA low-precision solar position with explicit IANA local-time handling."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class SolarPosition:
    azimuth_deg: float
    elevation_deg: float
    is_above_horizon: bool
    fold: int
    ambiguous_local_time: bool
    utc_offset_minutes: int


def _aware_local_time(local_time: datetime, zone_name: str) -> tuple[datetime, bool]:
    if not isinstance(local_time, datetime):
        raise ValueError("Data e hora local inválidas")
    if local_time.tzinfo is not None:
        raise ValueError("Informe data e hora local sem fuso; o fuso deve ser selecionado à parte")
    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError(f"Fuso IANA inválido: {zone_name!r}") from exc
    first = local_time.replace(tzinfo=zone, fold=0)
    roundtrip = first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
    if roundtrip != local_time:
        raise ValueError("O horário local informado é inexistente nesta transição de fuso")
    second = local_time.replace(tzinfo=zone, fold=1)
    ambiguous = first.utcoffset() != second.utcoffset()
    return first, ambiguous


def _validate_location(latitude: float, longitude: float) -> tuple[float, float]:
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        raise ValueError("Latitude e longitude devem ser números")
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError) as exc:
        raise ValueError("Latitude e longitude devem ser números") from exc
    if not math.isfinite(lat) or not -90 <= lat <= 90:
        raise ValueError("Latitude deve estar entre -90 e 90 graus")
    if not math.isfinite(lon) or not -180 <= lon <= 180:
        raise ValueError("Longitude deve estar entre -180 e 180 graus")
    return lat, lon


def _noaa_angles(latitude: float, longitude: float, instant: datetime) -> tuple[float, float]:
    day_fraction = (instant.hour - 12 + instant.minute / 60 + instant.second / 3600) / 24
    gamma = 2 * math.pi / 365 * (instant.timetuple().tm_yday - 1 + day_fraction)
    eq_time = 229.18 * (
        0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma)
    )
    decl = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
            - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
            - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
    utc_minutes = instant.hour * 60 + instant.minute + instant.second / 60
    solar_minutes = (utc_minutes + eq_time + 4 * longitude) % 1440
    hour_angle = solar_minutes / 4 - 180
    lat_rad, hour_rad = math.radians(latitude), math.radians(hour_angle)
    cos_zenith = (math.sin(lat_rad) * math.sin(decl)
                  + math.cos(lat_rad) * math.cos(decl) * math.cos(hour_rad))
    elevation = 90 - math.degrees(math.acos(max(-1.0, min(1.0, cos_zenith))))
    azimuth = math.degrees(math.atan2(
        math.sin(hour_rad),
        math.cos(hour_rad) * math.sin(lat_rad) - math.tan(decl) * math.cos(lat_rad),
    )) + 180
    return azimuth % 360, elevation


def solar_position(
    latitude: float,
    longitude: float,
    local_time: datetime,
    zone_name: str,
) -> SolarPosition:
    """Calculate NOAA solar azimuth (clockwise from north) and elevation."""
    lat, lon = _validate_location(latitude, longitude)
    local, ambiguous = _aware_local_time(local_time, zone_name)
    utc = local.astimezone(timezone.utc)
    azimuth, elevation = _noaa_angles(lat, lon, utc)
    offset = int(local.utcoffset().total_seconds() / 60)
    return SolarPosition(azimuth, elevation, elevation > 0, 0, ambiguous, offset)
