"""Strictly-typed configuration, presets, palettes, and featured locations."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import VERSION
from .catalog import PALETTES, PALETTE_WATER, PLACES, PRESETS, catalog_payload

APP_HOME = Path(os.environ.get("TOPORENDER_HOME") or (Path.home() / ".toporender"))

LONG_SIDE_MIN = 128
LONG_SIDE_MAX = 8192

ASPECT_RATIOS: Dict[str, Optional[float]] = {
    "free": None,
    "16:9": 16.0 / 9.0,
    "1:1": 1.0,
    "4:5": 4.0 / 5.0,
    "3:2": 3.0 / 2.0,
    "9:16": 9.0 / 16.0,
}

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_hex_rgb(color: str) -> Tuple[float, float, float]:
    """Parse '#rrggbb' to sRGB floats in [0, 1]."""
    m = _HEX_RE.match(str(color).strip())
    if not m:
        raise ValueError(f"Cor hexadecimal inválida: {color!r}")
    hx = m.group(1)
    return (
        int(hx[0:2], 16) / 255.0,
        int(hx[2:4], 16) / 255.0,
        int(hx[4:6], 16) / 255.0,
    )


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def hash_payload(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.blake2b(raw, digest_size=12).hexdigest()


# ---------------------------------------------------------------------------
# Frozen Configuration Dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DemConfig:
    source: str = "demo"               # demo | terrarium | file
    path: Optional[str] = None
    bbox: Optional[Tuple[float, float, float, float]] = None  # (west, south, east, north)
    mpp: Optional[float] = None
    scale: float = 1.0
    offset: float = 0.0
    lat: float = -22.5
    nodata: Optional[float] = None


@dataclass(frozen=True)
class TerrainConfig:
    relief: float = 0.11               # vertical relief ratio relative to map long side
    max_exaggeration: float = 35.0     # cap on physical vertical exaggeration
    detail: float = 1.15               # 1.0 = 100% native DEM crispness; >1.0 micro-enhance
    smooth_px: float = 0.0             # 0.0 = zero blurring of DEM detail!
    clamp_sea: bool = True
    coast_lift: float = 0.03           # subtle physical plinth step for coastline shadow on floor


@dataclass(frozen=True)
class FloorConfig:
    mode: str = "solid"                # solid | ocean | transparent
    color: str = "#ECEAE4"             # customizable floor/background color (solid mode)
    aspect_ratio: str = "free"         # free | 16:9 | 1:1 | 4:5 | 3:2 | 9:16
    padding: float = 0.0               # 0.0..1.20 expandable floor/ocean margin around terrain
    sea_level_m: float = 0.0           # elevation threshold (meters) for sea/water on any DEM
    ocean_deep: str = "#072038"        # deep abyssal ocean color (ocean mode)
    ocean_shallow: str = "#1C6E8C"     # coastal shelf turquoise (ocean mode)
    wave_strength: float = 0.55        # ocean swell & capillary wave relief (0..1)
    wave_scale: float = 1.0            # wave spatial frequency multiplier (0.3..3.0)
    sun_glint: float = 1.15            # GGX specular sun sparkle intensity (0..2.5)
    sky_reflect: float = 0.85          # Schlick Fresnel sky reflection intensity (0..1.8)
    coast_foam: float = 0.45           # subtle shoreline foam & shallow glow (0..1)


@dataclass(frozen=True)
class LightConfig:
    azimuth: float = 310.0             # degrees clockwise from North (where light comes FROM)
    elevation: float = 24.0            # degrees above horizon (3..88)
    cast_shadows: bool = True          # toggle ray-traced cast shadows on/off
    shadow_strength: float = 1.0       # cast shadow darkness (0.0..1.4)
    shadow_blur: float = 0.0           # extra shadow edge softening in px (0.0..12.0)
    shadow_lift: float = 0.0           # lift deep shadowed areas softly (0.0..0.60)
    sun_angle: float = 3.5             # angular diameter of sun disc (0.2..60 degrees)
    sun_intensity: float = 2.6         # direct sun strength
    sky_intensity: float = 0.58        # analytic GTAO hemisphere sky strength
    bounce_intensity: float = 0.85     # occluder-guided multi-bounce GI strength
    ambient_occlusion: float = 0.78    # micro-crevice & valley AO depth (0..1.5)
    sun_color_auto: bool = False       # Kasten-Young physical solar color by elevation
    sun_tint: str = "#FFFBF4"          # neutral-warm studio sunlight
    sky_tint: str = "#E4ECFA"          # subtle cool sky fill
    alpenglow: float = 0.0             # warm high-peak glow (0..1)
    roughness: float = 0.90            # Oren-Nayar surface roughness (0.0..1.0)
    exposure: float = 0.0              # EV stops (-2.5..+2.5)


@dataclass(frozen=True)
class StyleConfig:
    palette: str = "clay_cycles"
    overlay_path: Optional[str] = None
    overlay_opacity: float = 0.92      # 0..1 when draping a map/image over DEM
    overlay_saturation: float = 1.0
    water_enabled: bool = False        # treat elev <= 0 inside DEM as floor/ocean
    water_color: Optional[str] = None  # optional override for solid water
    water_depth: float = 0.45          # coastal bathymetric darkening (0..1)
    snow: float = 0.0                  # alpine snow coverage (0..1)
    aerial_depth: float = 0.06         # subtle Rayleigh atmospheric depth (0..1)
    tonemap: str = "agx"               # agx | aces | linear


@dataclass(frozen=True)
class CloudConfig:
    type: str = "none"                 # none | cumulus | stratus | cirrus | valley_fog | orographic
    target: str = "both"               # both | terrain | floor
    coverage: float = 0.30
    opacity: float = 0.78
    shadow: float = 0.55
    scale: float = 32.0
    height_m: float = 900.0
    wind_deg: float = 290.0
    optical_depth: float = 10.0
    seed: int = 12
    paint: Tuple[Tuple[float, float, float, float], ...] = ()  # normalized (x, y, radius, strength)


@dataclass(frozen=True)
class RenderConfig:
    long_side: int = 1024
    quality: str = "high"              # fast | high | ultra
    bit_depth: int = 8                 # 8 | 16
    dpi: int = 300
    output: str = "render.png"


@dataclass(frozen=True)
class RenderSpec:
    preset: str = "clay_cycles"
    dem: DemConfig = field(default_factory=DemConfig)
    terrain: TerrainConfig = field(default_factory=TerrainConfig)
    floor: FloorConfig = field(default_factory=FloorConfig)
    light: LightConfig = field(default_factory=LightConfig)
    style: StyleConfig = field(default_factory=StyleConfig)
    clouds: CloudConfig = field(default_factory=CloudConfig)
    render: RenderConfig = field(default_factory=RenderConfig)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _merge_section(base: Dict[str, Any], override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out = dict(base)
    if isinstance(override, dict):
        for k, v in override.items():
            if v is not None:
                out[k] = v
    return out


def parse_spec(raw: Optional[Dict[str, Any]] = None) -> RenderSpec:
    """Build a validated RenderSpec from a dictionary (preset defaults + overrides)."""
    data = dict(raw or {})
    preset_id = str(data.get("preset", "clay_cycles"))
    if preset_id not in PRESETS:
        preset_id = "clay_cycles"
    pdef = PRESETS[preset_id]

    dem = _parse_dem(data)
    terrain = _parse_terrain(data, pdef)
    floor = _parse_floor(data, pdef)
    light = _parse_light(data, pdef)
    style = _parse_style(data, pdef)
    clouds = _parse_clouds(data)
    render = _parse_render(data)

    return RenderSpec(
        preset=preset_id,
        dem=dem,
        terrain=terrain,
        floor=floor,
        light=light,
        style=style,
        clouds=clouds,
        render=render,
    )


def _parse_dem(data):
    dem_d = dict(data.get("dem") or {})
    bbox_raw = dem_d.get("bbox") or data.get("bbox")
    bbox = _parse_bbox(bbox_raw)
    dem_src = str(dem_d.get("source", "terrarium" if bbox is not None else "demo")).lower()
    if dem_src not in ("demo", "terrarium", "file"):
        raise ValueError(f"dem.source inválido: {dem_src!r}")
    dem = DemConfig(
        source=dem_src,
        path=str(dem_d["path"]) if dem_d.get("path") else None,
        bbox=bbox,
        mpp=float(dem_d["mpp"]) if dem_d.get("mpp") is not None else None,
        scale=float(dem_d.get("scale", 1.0)),
        offset=float(dem_d.get("offset", 0.0)),
        lat=clamp(dem_d.get("lat", -22.5), -85.0, 85.0),
        nodata=float(dem_d["nodata"]) if dem_d.get("nodata") is not None else None,
    )
    return dem


def _parse_terrain(data, pdef):
    t_d = _merge_section(pdef.get("terrain", {}), data.get("terrain"))
    terrain = TerrainConfig(
        relief=clamp(t_d.get("relief", 0.11), 0.01, 0.50),
        max_exaggeration=clamp(t_d.get("max_exaggeration", 35.0), 0.5, 250.0),
        detail=clamp(t_d.get("detail", 1.15), 0.0, 2.5),
        smooth_px=clamp(t_d.get("smooth_px", 0.0), 0.0, 8.0),
        clamp_sea=bool(t_d.get("clamp_sea", True)),
        coast_lift=clamp(t_d.get("coast_lift", 0.03), 0.0, 0.25),
    )
    return terrain


def _parse_floor(data, pdef):
    f_d = _merge_section(pdef.get("floor", {}), data.get("floor"))
    f_mode = str(f_d.get("mode", "solid")).lower()
    if f_mode not in ("solid", "ocean", "transparent"):
        f_mode = "solid"
    aspect = str(f_d.get("aspect_ratio", "free"))
    if aspect not in ASPECT_RATIOS:
        aspect = "free"
    f_color = str(f_d.get("color", "#ECEAE4"))
    o_deep = str(f_d.get("ocean_deep", "#072038"))
    o_shallow = str(f_d.get("ocean_shallow", "#1C6E8C"))
    parse_hex_rgb(f_color)
    parse_hex_rgb(o_deep)
    parse_hex_rgb(o_shallow)

    floor = FloorConfig(
        mode=f_mode,
        color=f_color,
        aspect_ratio=aspect,
        padding=clamp(f_d.get("padding", 0.0), 0.0, 1.20),
        sea_level_m=clamp(f_d.get("sea_level_m", 0.0), -500.0, 4000.0),
        ocean_deep=o_deep,
        ocean_shallow=o_shallow,
        wave_strength=clamp(f_d.get("wave_strength", 0.55), 0.0, 1.0),
        wave_scale=clamp(f_d.get("wave_scale", 1.0), 0.3, 3.0),
        sun_glint=clamp(f_d.get("sun_glint", 1.15), 0.0, 2.5),
        sky_reflect=clamp(f_d.get("sky_reflect", 0.85), 0.0, 1.8),
        coast_foam=clamp(f_d.get("coast_foam", 0.45), 0.0, 1.0),
    )
    return floor


def _parse_light(data, pdef):
    l_d = _merge_section(pdef.get("light", {}), data.get("light"))
    light = LightConfig(
        azimuth=float(l_d.get("azimuth", 310.0)) % 360.0,
        elevation=clamp(l_d.get("elevation", 24.0), 3.0, 88.0),
        cast_shadows=bool(l_d.get("cast_shadows", True)),
        shadow_strength=clamp(l_d.get("shadow_strength", 1.0), 0.0, 1.4),
        shadow_blur=clamp(l_d.get("shadow_blur", 0.0), 0.0, 12.0),
        shadow_lift=clamp(l_d.get("shadow_lift", 0.0), 0.0, 0.60),
        sun_angle=clamp(l_d.get("sun_angle", 3.5), 0.2, 60.0),
        sun_intensity=clamp(l_d.get("sun_intensity", 2.6), 0.0, 8.0),
        sky_intensity=clamp(l_d.get("sky_intensity", 0.58), 0.0, 3.0),
        bounce_intensity=clamp(l_d.get("bounce_intensity", 0.85), 0.0, 3.0),
        ambient_occlusion=clamp(l_d.get("ambient_occlusion", 0.78), 0.0, 1.5),
        sun_color_auto=bool(l_d.get("sun_color_auto", False)),
        sun_tint=str(l_d.get("sun_tint", "#FFFBF4")),
        sky_tint=str(l_d.get("sky_tint", "#E4ECFA")),
        alpenglow=clamp(l_d.get("alpenglow", 0.0), 0.0, 1.0),
        roughness=clamp(l_d.get("roughness", 0.90), 0.0, 1.0),
        exposure=clamp(l_d.get("exposure", 0.0), -2.5, 2.5),
    )
    parse_hex_rgb(light.sun_tint)
    parse_hex_rgb(light.sky_tint)
    return light


def _parse_style(data, pdef):
    s_d = _merge_section(pdef.get("style", {}), data.get("style"))
    palette = str(s_d.get("palette", "clay_cycles"))
    if palette not in PALETTES:
        palette = "clay_cycles"
    tonemap = str(s_d.get("tonemap", "agx")).lower()
    if tonemap not in ("agx", "aces", "linear"):
        tonemap = "agx"
    water_color = s_d.get("water_color")
    if water_color is not None:
        water_color = str(water_color)
        parse_hex_rgb(water_color)

    style = StyleConfig(
        palette=palette,
        overlay_path=str(s_d["overlay_path"]) if s_d.get("overlay_path") else None,
        overlay_opacity=clamp(s_d.get("overlay_opacity", 0.92), 0.0, 1.0),
        overlay_saturation=clamp(s_d.get("overlay_saturation", 1.0), 0.0, 2.0),
        water_enabled=bool(s_d.get("water_enabled", False)),
        water_color=water_color,
        water_depth=clamp(s_d.get("water_depth", 0.45), 0.0, 1.0),
        snow=clamp(s_d.get("snow", 0.0), 0.0, 1.0),
        aerial_depth=clamp(s_d.get("aerial_depth", 0.06), 0.0, 1.0),
        tonemap=tonemap,
    )
    return style


def _parse_clouds(data):
    c_d = dict(data.get("clouds") or {})
    ctype = str(c_d.get("type", "none")).lower()
    alias = {"nenhuma": "none", "nevoeiro_de_vale": "valley_fog", "orografica": "orographic"}
    ctype = alias.get(ctype, ctype)
    if ctype not in ("none", "cumulus", "stratus", "cirrus", "valley_fog", "orographic"):
        ctype = "none"
    ctarget = str(c_d.get("target", "both")).lower()
    if ctarget not in ("both", "terrain", "floor"):
        ctarget = "both"
    paint_raw = c_d.get("paint") or ()
    paint_clean = tuple(
        (
            clamp(p[0], 0.0, 1.0),
            clamp(p[1], 0.0, 1.0),
            clamp(p[2], 0.005, 0.5),
            clamp(p[3], -1.0, 1.0),
        )
        for p in paint_raw
        if isinstance(p, (list, tuple)) and len(p) == 4
    )
    clouds = CloudConfig(
        type=ctype,
        target=ctarget,
        coverage=clamp(c_d.get("coverage", 0.30), 0.0, 1.0),
        opacity=clamp(c_d.get("opacity", 0.78), 0.0, 1.0),
        shadow=clamp(c_d.get("shadow", 0.55), 0.0, 1.0),
        scale=clamp(c_d.get("scale", 32.0), 4.0, 160.0),
        height_m=clamp(c_d.get("height_m", 900.0), 100.0, 5000.0),
        wind_deg=float(c_d.get("wind_deg", 290.0)) % 360.0,
        optical_depth=clamp(c_d.get("optical_depth", 10.0), 2.0, 24.0),
        seed=int(clamp(c_d.get("seed", 12), 0, 999999)),
        paint=paint_clean,
    )
    return clouds


def _parse_render(data):
    r_d = dict(data.get("render") or {})
    quality = str(r_d.get("quality", "high")).lower()
    if quality not in ("fast", "high", "ultra"):
        quality = "high"
    bit_depth = 16 if int(r_d.get("bit_depth", 8)) == 16 else 8
    render = RenderConfig(
        long_side=int(clamp(r_d.get("long_side", 1024), LONG_SIDE_MIN, LONG_SIDE_MAX)),
        quality=quality,
        bit_depth=bit_depth,
        dpi=int(clamp(r_d.get("dpi", 300), 72, 1200)),
        output=str(r_d.get("output") or data.get("output") or "render.png"),
    )
    return render


def _parse_bbox(bbox_raw):
    bbox = None
    if bbox_raw is not None:
        if len(bbox_raw) != 4:
            raise ValueError("bbox deve ter 4 coordenadas [oeste, sul, leste, norte]")
        w, s, e, n = (float(x) for x in bbox_raw)
        if not (-180 <= w < e <= 180 and -85 <= s < n <= 85):
            raise ValueError(f"bbox inválido: {bbox_raw}")
        bbox = (w, s, e, n)
    return bbox
