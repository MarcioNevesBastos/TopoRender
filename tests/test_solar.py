from datetime import datetime

import pytest

from toporender.solar import solar_position


def test_solar_position_matches_reference_cases():
    boulder = solar_position(
        40.0, -105.0, datetime(2010, 6, 21, 9, 54), "America/Denver"
    )
    assert boulder.azimuth_deg == pytest.approx(98.307, abs=0.12)
    assert boulder.elevation_deg == pytest.approx(47.347, abs=0.12)
    assert boulder.is_above_horizon

    london = solar_position(51.5, 0.0, datetime(2024, 3, 20, 12, 0), "Europe/London")
    utc = solar_position(51.5, 0.0, datetime(2024, 3, 20, 12, 0), "UTC")
    assert london.azimuth_deg == pytest.approx(utc.azimuth_deg, abs=1e-6)
    assert london.elevation_deg == pytest.approx(utc.elevation_deg, abs=1e-6)

    polar_day = solar_position(69.65, 18.96, datetime(2024, 6, 21, 12), "Europe/Oslo")
    polar_night = solar_position(69.65, 18.96, datetime(2024, 12, 21, 12), "Europe/Oslo")
    assert polar_day.is_above_horizon and polar_day.elevation_deg > 40
    assert not polar_night.is_above_horizon and polar_night.elevation_deg < 0


def test_solar_rejects_invalid_zone_and_nonexistent_local_time():
    with pytest.raises(ValueError, match="(?i)fuso"):
        solar_position(0, 0, datetime(2024, 1, 1, 12), "Mars/Olympus")
    with pytest.raises(ValueError, match="inexistente"):
        solar_position(39.7, -105.0, datetime(2024, 3, 10, 2, 30), "America/Denver")
    with pytest.raises(ValueError, match="Latitude"):
        solar_position(91, 0, datetime(2024, 1, 1, 12), "UTC")
    with pytest.raises(ValueError, match="Longitude"):
        solar_position(0, float("nan"), datetime(2024, 1, 1, 12), "UTC")
    with pytest.raises(ValueError, match="sem fuso"):
        solar_position(0, 0, datetime(2024, 1, 1, 12, tzinfo=datetime.now().astimezone().tzinfo), "UTC")


def test_ambiguous_dst_time_uses_first_occurrence():
    local = datetime(2024, 11, 3, 1, 30)
    chosen = solar_position(39.7, -105.0, local, "America/Denver")
    first = solar_position(39.7, -105.0, datetime(2024, 11, 3, 7, 30), "UTC")
    second = solar_position(
        39.7, -105.0, datetime(2024, 11, 3, 8, 30), "UTC"
    )
    assert chosen.fold == 0
    assert chosen.ambiguous_local_time
    assert chosen.utc_offset_minutes == -360
    assert chosen.azimuth_deg == pytest.approx(first.azimuth_deg, abs=1e-6)
    assert chosen.elevation_deg == pytest.approx(first.elevation_deg, abs=1e-6)
    assert abs(chosen.elevation_deg - second.elevation_deg) > 1
