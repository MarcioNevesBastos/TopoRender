"""Automated verification suite for TopoRender 4.0."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from toporender.config import PRESETS, SolarConfig, catalog_payload, parse_spec
from toporender.shade import palette_lut_linear
from toporender.dem import generate_demo_dem, load_dem
from toporender.lighting import (
    compute_normals,
    solve_micro_ao,
    solve_sky_gtao,
    solve_sun_visibility,
)
from toporender.pipeline import RenderEngine
from toporender.pipeline import resolve_solar_light
from toporender.server import _StudioHandler
from toporender.spatial import SpatialReference
from affine import Affine


def test_config_presets_and_validation():
    for pid in PRESETS:
        spec = parse_spec({"preset": pid})
        assert spec.preset == pid
        assert spec.terrain.smooth_px == 0.0  # native DEM sharpness preserved!
    with pytest.raises(ValueError):
        parse_spec({"dem": {"source": "terrarium", "bbox": [10, 10, -10, 20]}})


def test_solar_settings_are_serialized_and_preserve_manual_light():
    manual = {"azimuth": 222, "elevation": 31, "sun_intensity": 1.8, "cast_shadows": False}
    spec = parse_spec({"light": manual, "solar": {
        "enabled": True, "latitude": -23.5, "longitude": -46.6,
        "local_date": "2024-06-21", "local_time": "12:30", "timezone": "America/Sao_Paulo",
    }})
    assert spec.light.azimuth == 222
    assert spec.light.elevation == 31
    assert spec.light.sun_intensity == 1.8
    assert not spec.light.cast_shadows
    assert spec.to_dict()["solar"]["timezone"] == "America/Sao_Paulo"
    assert parse_spec(spec.to_dict()).to_dict() == spec.to_dict()


def test_solar_resolution_keeps_manual_values_and_disables_night_sun():
    spec = parse_spec({"light": {"azimuth": 222, "elevation": 31, "sun_intensity": 1.8,
                                  "cast_shadows": True}, "solar": {
        "enabled": True, "latitude": 69.65, "longitude": 18.96,
        "local_date": "2024-12-21", "local_time": "12:00", "timezone": "Europe/Oslo",
    }})
    light, position, location = resolve_solar_light(spec, None)
    assert position is not None and not position.is_above_horizon
    assert light.azimuth != spec.light.azimuth
    assert light.sun_intensity == 0 and not light.cast_shadows
    assert light.sky_intensity == spec.light.sky_intensity
    assert spec.light.azimuth == 222 and spec.light.elevation == 31
    assert spec.light.sun_intensity == 1.8 and spec.light.cast_shadows
    assert location == (69.65, 18.96)


def test_solar_resolution_uses_geospatial_center_or_requires_location():
    spec = parse_spec({"solar": {"enabled": True, "local_date": "2024-06-21",
                                 "local_time": "12:00", "timezone": "UTC"}})
    reference = SpatialReference("EPSG:4326", Affine(0.1, 0, -1, 0, -0.1, 1), 20, 10)
    _, _, location = resolve_solar_light(spec, reference)
    assert location == pytest.approx((0.5, 0.0))
    with pytest.raises(ValueError, match="latitude e longitude"):
        resolve_solar_light(spec, None)
    projected = SpatialReference("EPSG:3857", Affine(1000, 0, -1000, 0, -1000, 1000), 2, 2)
    _, _, projected_center = resolve_solar_light(spec, projected)
    assert projected_center == pytest.approx((0, 0), abs=1e-5)


def test_night_solar_matches_manual_scene_without_direct_sun():
    spec = parse_spec({"solar": {"enabled": True, "latitude": 69.65, "longitude": 18.96,
                                 "local_date": "2024-12-21", "local_time": "12:00",
                                 "timezone": "Europe/Oslo"},
                       "floor": {"mode": "ocean", "sun_glint": 2.0},
                       "clouds": {"type": "cumulus", "seed": 42},
                       "render": {"long_side": 128, "quality": "fast"}})
    effective_light, position, _ = resolve_solar_light(spec, None)
    assert position is not None and not position.is_above_horizon
    manual_equivalent = replace(
        spec,
        solar=SolarConfig(),
        light=effective_light,
        floor=replace(spec.floor, sun_glint=0.0),
        clouds=replace(spec.clouds, shadow=0.0),
    )
    engine = RenderEngine()
    night = engine.render(spec, use_cache=False)
    manual = engine.render(manual_equivalent, use_cache=False)
    assert night.image_bytes == manual.image_bytes


@pytest.mark.parametrize("solar", [
    {"enabled": "yes"}, {"latitude": 91, "longitude": 0},
    {"latitude": 0, "longitude": 181}, {"timezone": "Mars/Olympus"},
    {"local_date": "2024-02-30"}, {"local_time": "25:00"},
])
def test_solar_config_rejects_invalid_values(solar):
    with pytest.raises(ValueError):
        parse_spec({"solar": solar})


def test_vector_config_serializes_and_requires_an_asset_for_use():
    assert parse_spec().to_dict()["vector"] == {"path": None, "enabled": False, "clip": False}
    configured = parse_spec({"vector": {"path": "/tmp/areas.geojson", "enabled": True, "clip": True}})
    assert configured.vector.enabled and configured.vector.clip
    with pytest.raises(ValueError, match="vetor"):
        parse_spec({"vector": {"enabled": True}})


def test_cartography_config_is_validated_and_serialized():
    config = {
        "contours_enabled": True, "contour_interval_m": 25,
        "scale_bar_enabled": True, "scale_anchor": "top-left",
        "north_arrow_enabled": True, "north_anchor": "bottom-right",
        "grid_enabled": True, "grid_interval": 500,
        "grid_crs": "EPSG:32610", "labels_enabled": True,
        "line_color": "#123456", "line_width": 2,
    }
    parsed = parse_spec({"cartography": config})
    assert parsed.to_dict()["cartography"]["grid_crs"] == "EPSG:32610"
    assert parsed.cartography.contour_interval_m == 25
    for invalid in ({"grid_enabled": "false"}, {"grid_interval": 0},
                    {"north_anchor": "center"}, {"line_color": "red"},
                    {"grid_crs": "unknown:crs"}, {"line_width": True}, []):
        with pytest.raises(ValueError):
            parse_spec({"cartography": invalid})


def test_custom_palette_uses_altitude_stops():
    stops = ((0.0, "#000000"), (500.0, "#ff0000"), (1000.0, "#ffffff"))
    spec = parse_spec({"style": {"palette": "custom", "custom_palette": stops}})
    assert spec.style.custom_palette == stops
    lut = palette_lut_linear("custom", stops, 0.0, 1000.0)
    assert lut.dtype == np.float32 and lut.shape == (2048, 3)
    assert np.allclose(lut[0], (0, 0, 0))
    assert np.allclose(lut[1024], (0.86, 0, 0), atol=0.002)
    assert np.allclose(lut[-1], (0.86, 0.86, 0.86))
    maximum_stops = tuple((index, "#31572c") for index in range(32))
    assert len(parse_spec({"style": {"palette": "custom", "custom_palette": maximum_stops}})
               .style.custom_palette) == 32
    with pytest.raises(ValueError, match="faixa do DEM"):
        palette_lut_linear("custom", stops, 1.0, 1000.0)


def test_custom_palette_error_preserves_dem_range_precision():
    lower, upper = 1000.0010986328125, 3105.138427734375
    stops = ((1000.0, "#000000"), (3100.0, "#ffffff"))

    with pytest.raises(ValueError) as error:
        palette_lut_linear("custom", stops, lower, upper)

    assert str(error.value) == (
        "Paleta fora da faixa do DEM: Faixa do DEM: "
        "1000.0010986328125 até 3105.138427734375 m")


@pytest.mark.parametrize("stops", [
    ((0, "#000000"), (0, "#ffffff")),
    ((100, "#000000"), (0, "#ffffff")),
    ((0, "red"), (100, "#ffffff")),
    ((0, "#000000"),),
    (),
    ((False, "#000000"), (100, "#ffffff")),
    ((float("nan"), "#000000"), (100, "#ffffff")),
    tuple((index, "#000000") for index in range(33)),
])
def test_custom_palette_rejects_invalid_altitude_stops(stops):
    with pytest.raises(ValueError, match="(?i)paleta"):
        parse_spec({"style": {"palette": "custom", "custom_palette": stops}})


def test_custom_palette_renders_and_reports_dem_range():
    demo = generate_demo_dem(128)
    elevations = demo.elev[demo.valid]
    lower, upper = float(elevations.min()), float(elevations.max())
    spec = parse_spec({
        "style": {"palette": "custom", "custom_palette": [
            [lower, "#31572c"], [(lower + upper) / 2, "#f4a261"], [upper, "#fff3b0"]]},
        "render": {"long_side": 128, "quality": "fast"},
    })

    result = RenderEngine().render(spec, fmt="png", use_cache=False)

    assert result.image_bytes.startswith(b"\x89PNG")
    assert result.elevation_range_m == pytest.approx((lower, upper))


def test_flat_plane_lighting_invariants():
    z = np.full((64, 64), 10.0, dtype=np.float32)
    zT = np.ascontiguousarray(z.T)
    nrm = compute_normals(z, 1.0, 1.0, detail=1.0)
    assert np.allclose(nrm[:, :, 2], 1.0, atol=1e-5)
    vis = solve_sun_visibility(z, zT, 310.0, 24.0, sun_angle=3.5, slices=3)
    assert np.allclose(vis, 1.0, atol=1e-3)
    sky, _, _ = solve_sky_gtao(z, 1.0, 1.0, n_pairs=6, scale_div=1)
    assert np.allclose(sky, 1.0, atol=2e-2)
    mao = solve_micro_ao(z)
    assert np.allclose(mao, 1.0, atol=1e-5)


def test_cliff_casts_shadow_and_penumbra():
    z = np.zeros((128, 128), dtype=np.float32)
    z[:, :48] = 30.0  # tall western wall
    zT = np.ascontiguousarray(z.T)
    # Sun from West (270 deg) at 25 deg elevation casts shadow eastward onto x > 48
    vis = solve_sun_visibility(z, zT, 270.0, 25.0, sun_angle=4.0, slices=3)
    assert float(vis[64, 52]) < 0.05   # deep shadow right behind cliff
    assert float(vis[64, 120]) > 0.95  # fully sunlit far away
    assert float(vis[64, 20]) > 0.99   # top of plateau is sunlit


def test_pipeline_renders_and_caches(tmp_path: Path):
    eng = RenderEngine()
    out_png = tmp_path / "clay.png"
    spec = parse_spec({
        "preset": "clay_cycles",
        "clouds": {"type": "cumulus", "coverage": 0.25},
        "render": {"long_side": 256, "quality": "fast", "bit_depth": 16},
    })
    res1 = eng.render(spec, save_to=out_png)
    assert out_png.is_file()
    assert res1.width == 256
    assert not res1.cache_hits

    # Second render with different exposure hits dem + geometry + lighting!
    spec2 = parse_spec({
        "preset": "clay_cycles",
        "light": {"exposure": 0.25},
        "render": {"long_side": 256, "quality": "fast"},
    })
    res2 = eng.render(spec2, fmt="jpg")
    assert "dem" in res2.cache_hits
    assert "geometry" in res2.cache_hits
    assert "lighting" in res2.cache_hits
    assert res2.image_bytes and len(res2.image_bytes) > 1000


def test_local_png_dem_and_overlay(tmp_path: Path):
    # Write a 16-bit synthetic DEM + color overlay and render through pipeline
    demo = generate_demo_dem(128)
    r0, r1, c0, c1 = demo.core
    dem_arr = np.clip(demo.elev[r0:r1, c0:c1] * 10.0, 0, 65000).astype(np.uint16)
    dem_file = tmp_path / "local_dem.png"
    Image.fromarray(dem_arr).save(dem_file)

    ov_arr = np.full((64, 64, 3), [210, 120, 90], dtype=np.uint8)
    ov_file = tmp_path / "map_overlay.png"
    Image.fromarray(ov_arr, "RGB").save(ov_file)

    spec = parse_spec({
        "preset": "vintage_relief",
        "dem": {"source": "file", "path": str(dem_file), "scale": 0.1, "mpp": 50.0},
        "style": {"overlay_path": str(ov_file), "overlay_opacity": 0.9},
        "render": {"long_side": 128, "quality": "fast"},
    })
    res = RenderEngine().render(spec, fmt="png")
    assert res.image_bytes and res.image_bytes.startswith(b"\x89PNG")


def test_floor_modes_framing_and_cloud_targets(tmp_path: Path):
    eng = RenderEngine()
    # 16:9 framing + realistic PBR ocean + clouds on floor only
    spec_ocean = parse_spec({
        "preset": "continental_ocean",
        "floor": {"mode": "ocean", "aspect_ratio": "16:9", "padding": 0.08},
        "clouds": {"type": "cumulus", "target": "floor", "coverage": 0.35},
        "render": {"long_side": 256, "quality": "fast"},
    })
    r_oc = eng.render(spec_ocean, fmt="png")
    assert r_oc.width == 256
    assert abs((r_oc.width / r_oc.height) - (16.0 / 9.0)) < 0.05

    # Transparent floor produces valid RGBA PNG
    out_rgba = tmp_path / "cutout.png"
    spec_tr = parse_spec({
        "preset": "golden_sunset",
        "floor": {"mode": "transparent", "aspect_ratio": "1:1", "padding": 0.1},
        "render": {"long_side": 192, "quality": "fast"},
    })
    r_tr = eng.render(spec_tr, save_to=out_rgba)
    with Image.open(out_rgba) as im:
        assert im.mode == "RGBA"
        assert abs(im.width - im.height) <= 2


def test_studio_http_server_endpoints():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _StudioHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/") as r:
            assert r.status == 200
            assert b"TopoRender" in r.read()
        with urllib.request.urlopen(f"{base}/api/catalog") as r:
            cat = json.loads(r.read().decode("utf-8"))
            assert len(cat["presets"]) == len(PRESETS)
            assert len(cat["palettes"]) >= 10
        req = urllib.request.Request(
            f"{base}/api/preview",
            data=json.dumps({"preset": "clay_cycles", "render": {"long_side": 192, "quality": "fast"}}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as r:
            assert r.status == 200
            assert r.headers.get("Content-Type") == "image/jpeg"
            assert float(r.headers.get("X-Render-Ms")) > 0
            body = r.read()
            assert body[:2] == b"\xff\xd8"
    finally:
        srv.shutdown()
        srv.server_close()
