"""Fused Numba PBR terrain & realistic ocean shader, Blender AgX/ACES tone mapper, and PNG exporter."""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional, Tuple

import cv2
import numba as nb
import numpy as np

from .config import FloorConfig, LightConfig, PALETTES, PALETTE_WATER, StyleConfig, parse_hex_rgb
from .cartography import composite_rgba_overlay

_LUT_SIZE = 2048
_LUT_CACHE: Dict[str, np.ndarray] = {}


@dataclass(frozen=True)
class ShadeTerrainInput:
    elev: np.ndarray
    normals: np.ndarray
    sun_visibility: np.ndarray
    sky: np.ndarray
    bounce: np.ndarray
    micro_ao: np.ndarray
    water: np.ndarray
    valid: np.ndarray
    latitude: float
    light: LightConfig
    style: StyleConfig
    floor: FloorConfig
    overlay_rgb: Optional[np.ndarray] = None
    overlay_alpha: Optional[np.ndarray] = None


@dataclass(frozen=True)
class _ShadeContext:
    arrays: tuple
    palette: tuple
    overlay: tuple
    lighting: tuple
    surface: tuple
    terrain: tuple
    sea_mask: np.ndarray


@dataclass(frozen=True)
class ImageEncodingOptions:
    tonemap: str = "agx"
    bit_depth: int = 8
    dpi: int = 300
    fmt: str = "png"
    fast_compress: bool = False
    alpha: Optional[np.ndarray] = None
    overlay_rgba: Optional[np.ndarray] = None


# ---------------------------------------------------------------------------
# Color Space & Palette LUT
# ---------------------------------------------------------------------------

def _srgb_to_linear_scalar(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear(hex_str: str) -> Tuple[float, float, float]:
    r, g, b = parse_hex_rgb(hex_str)
    return (
        _srgb_to_linear_scalar(r),
        _srgb_to_linear_scalar(g),
        _srgb_to_linear_scalar(b),
    )


def palette_lut_linear(
    palette_name: str,
    custom_stops: tuple = (),
    lower_m: float = 0.0,
    upper_m: float = 1.0,
) -> np.ndarray:
    """Return a cached linear LUT, interpolating custom stops in metre space."""
    if custom_stops:
        normalized = tuple((float(altitude), str(color)) for altitude, color in custom_stops)
        return _custom_palette_lut(normalized, float(lower_m), float(upper_m))
    if palette_name == "custom":
        raise ValueError("Paleta personalizada sem paradas de altitude")
    if palette_name in _LUT_CACHE:
        return _LUT_CACHE[palette_name]
    stops = PALETTES.get(palette_name, PALETTES["clay_cycles"])
    rgb = np.array([parse_hex_rgb(s) for s in stops], dtype=np.float64)
    xp = np.linspace(0.0, 1.0, len(stops))
    grid = np.linspace(0.0, 1.0, _LUT_SIZE)
    srgb = np.column_stack([np.interp(grid, xp, rgb[:, ch]) for ch in range(3)])
    lin = np.where(srgb <= 0.04045, srgb / 12.92, np.power((srgb + 0.055) / 1.055, 2.4))
    lut = np.ascontiguousarray(np.minimum(lin, 0.86), dtype=np.float32)
    _LUT_CACHE[palette_name] = lut
    return lut


@lru_cache(maxsize=32)
def _custom_palette_lut(parsed, lower, upper):
    _validate_palette_range(parsed, lower, upper)
    rgb = np.array([parse_hex_rgb(color) for _, color in parsed], dtype=np.float64)
    return _interpolate_custom_palette(parsed, lower, upper, rgb)


def _validate_palette_range(parsed, lower, upper):
    if not math.isfinite(lower) or not math.isfinite(upper) or lower >= upper:
        raise ValueError("A paleta exige uma faixa de altitude não vazia")
    _validate_palette_stops(parsed)
    if parsed[0][0] < lower or parsed[-1][0] > upper:
        raise ValueError(
            "Paleta fora da faixa do DEM: Faixa do DEM: "
            f"{lower:.17g} até {upper:.17g} m")


def _validate_palette_stops(parsed):
    if not 2 <= len(parsed) <= 32:
        raise ValueError("Paleta personalizada exige de 2 a 32 altitudes finitas")
    if any(not math.isfinite(altitude) for altitude, _ in parsed):
        raise ValueError("Paleta personalizada exige de 2 a 32 altitudes finitas")
    if any(parsed[index][0] >= parsed[index + 1][0] for index in range(len(parsed) - 1)):
        raise ValueError("Altitudes da paleta devem ser únicas e crescentes")


def _interpolate_custom_palette(parsed, lower, upper, rgb):
    altitude_grid = np.linspace(lower, upper, _LUT_SIZE)
    elevations = np.array([altitude for altitude, _ in parsed])
    srgb = np.column_stack([np.interp(altitude_grid, elevations, rgb[:, ch]) for ch in range(3)])
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    lut = np.ascontiguousarray(np.minimum(linear, 0.86), dtype=np.float32)
    return lut


def _sea_mask(water_core, valid_core, style, floor):
    use_sea = bool(style.water_enabled or floor.mode == "ocean")
    sea = (~valid_core) | (water_core if use_sea else np.zeros_like(valid_core, dtype=bool))
    return sea, ~sea


def _terrain_percentiles(elevation, land_mask):
    step = max(1, max(elevation.shape) // 512)
    sample = elevation[::step, ::step]
    land = land_mask[::step, ::step]
    values = sample[land] if land.any() else sample.ravel()
    low, high = np.percentile(values, [2.0, 98.0])
    return float(low), float(high), 1.0 / max(float(high - low), 1.0)


def _palette_values(style, elevation, valid, range_values):
    low, high, inverse = range_values
    if style.palette != "custom":
        return palette_lut_linear(style.palette), low, inverse
    values = elevation[valid]
    if not values.size:
        raise ValueError("A paleta personalizada requer altitudes válidas no DEM")
    low, high = float(np.min(values)), float(np.max(values))
    lut = palette_lut_linear(style.palette, style.custom_palette, low, high)
    return lut, low, 1.0 / (high - low)


def _floor_mode(floor):
    return 1 if floor.mode == "ocean" else (2 if floor.mode == "transparent" else 0)


def _coast_distance(sea_mask, shape, floor_mode_int):
    if floor_mode_int == 1 and sea_mask.any():
        return cv2.distanceTransform(sea_mask.astype(np.uint8), cv2.DIST_L2, 3)
    return np.zeros(shape, dtype=np.float32)


def _overlay_inputs(style, overlay_rgb, overlay_alpha):
    enabled = overlay_rgb is not None and overlay_alpha is not None and style.overlay_opacity > 0.0
    rgb = overlay_rgb if enabled else np.empty((1, 1, 3), dtype=np.float32)
    alpha = overlay_alpha if enabled else np.empty((1, 1), dtype=np.float32)
    return enabled, rgb, alpha


def auto_sun_tint_linear(el_deg: float) -> Tuple[float, float, float]:
    """Kasten-Young physical solar atmospheric transmittance tint in linear RGB."""
    h = max(2.0, float(el_deg))
    airmass = 1.0 / (math.sin(math.radians(h)) + 0.50572 * (h + 6.07995) ** -1.6364)
    tr = math.exp(-0.085 * airmass)
    tg = math.exp(-0.145 * airmass)
    tb = math.exp(-0.390 * airmass)
    mx = max(tr, tg, tb, 1e-6)
    return (tr / mx, tg / mx, tb / mx)


# ---------------------------------------------------------------------------
# Physically-Based Ocean Wave Micro-Normals (Numba inline)
# ---------------------------------------------------------------------------

@nb.njit(fastmath=True, inline="always")
def _wave_hash(ix: int, iy: int, seed: int) -> np.float32:
    n = np.int64(ix) * np.int64(374761393) + np.int64(iy) * np.int64(668265263) + np.int64(seed) * np.int64(1442695041)
    n = (n ^ (n >> 13)) * np.int64(1274126177)
    n = n ^ (n >> 16)
    return np.float32((n & np.int64(0x7FFFFFFF)) * (1.0 / 2147483647.0))


@nb.njit(fastmath=True, inline="always")
def _wave_noise_deriv(x: np.float32, y: np.float32, seed: int):
    ix = int(math.floor(x))
    iy = int(math.floor(y))
    fx = x - np.float32(ix)
    fy = y - np.float32(iy)
    u = fx * fx * (np.float32(3.0) - np.float32(2.0) * fx)
    v = fy * fy * (np.float32(3.0) - np.float32(2.0) * fy)
    du = np.float32(6.0) * fx * (np.float32(1.0) - fx)
    dv = np.float32(6.0) * fy * (np.float32(1.0) - fy)
    a = _wave_hash(ix, iy, seed)
    b = _wave_hash(ix + 1, iy, seed)
    c = _wave_hash(ix, iy + 1, seed)
    d = _wave_hash(ix + 1, iy + 1, seed)
    k1 = b - a
    k2 = c - a
    k3 = a - b - c + d
    return (k1 + k3 * v) * du, (k2 + k3 * u) * dv


@nb.njit(fastmath=True, inline="always")
def _ocean_wave_normal(xn: np.float32, yn: np.float32, wave_scale: np.float32, strength: np.float32):
    """6-octave satellite-grade ocean swell + fine shimmering capillary ripples."""
    gx = np.float32(0.0)
    gy = np.float32(0.0)
    # Fine multi-scale ocean texture (avoids oversized continental stripes!)
    amp = strength * np.float32(0.095)
    px = xn * np.float32(58.0) * wave_scale
    py = yn * np.float32(58.0) * wave_scale
    for oct_i in range(6):
        sx = np.float32(1.45) if oct_i < 2 else np.float32(1.12)
        dx, dy = _wave_noise_deriv(px * sx, py, 91 + oct_i * 19)
        gx += dx * sx * amp
        gy += dy * amp
        amp *= np.float32(0.66)
        nx = (np.float32(0.82) * px - np.float32(0.57) * py) * np.float32(1.92) + np.float32(3.7)
        ny = (np.float32(0.57) * px + np.float32(0.82) * py) * np.float32(1.92) + np.float32(1.9)
        px, py = nx, ny
    inv = np.float32(1.0) / np.sqrt(gx * gx + gy * gy + np.float32(1.0))
    return -gx * inv, gy * inv, inv


# ---------------------------------------------------------------------------
# Fused Single-Pass Numba PBR Terrain + Ocean + Floor Compositor (Linear HDR)
# ---------------------------------------------------------------------------

@nb.njit(parallel=True, cache=True, fastmath=True)
def _shade_linear_pbr_nb(
    elev: np.ndarray,
    normals: np.ndarray,
    sun_vis: np.ndarray,
    sky_gtao: np.ndarray,
    bounce_gi: np.ndarray,
    micro_ao: np.ndarray,
    is_sea_mask: np.ndarray,
    valid: np.ndarray,
    coast_dist: np.ndarray,
    lut: np.ndarray,
    overlay_srgb: np.ndarray,
    overlay_alpha: np.ndarray,
    has_overlay: bool,
    ov_opacity: np.float32,
    ov_sat: np.float32,
    p2: np.float32,
    inv_span: np.float32,
    lx: np.float32,
    ly: np.float32,
    lz: np.float32,
    sun_r: np.float32,
    sun_g: np.float32,
    sun_b: np.float32,
    sky_r: np.float32,
    sky_g: np.float32,
    sky_b: np.float32,
    bnc_i: np.float32,
    ao_strength: np.float32,
    shadow_strength: np.float32,
    shadow_lift: np.float32,
    alpenglow: np.float32,
    roughness: np.float32,
    exposure_mul: np.float32,
    floor_mode: int,          # 0 = solid, 1 = ocean PBR, 2 = transparent
    fl_r: np.float32,
    fl_g: np.float32,
    fl_b: np.float32,
    oc_deep_r: np.float32,
    oc_deep_g: np.float32,
    oc_deep_b: np.float32,
    oc_shal_r: np.float32,
    oc_shal_g: np.float32,
    oc_shal_b: np.float32,
    wave_str: np.float32,
    wave_scale: np.float32,
    sun_glint: np.float32,
    sky_reflect: np.float32,
    coast_foam: np.float32,
    snow_amount: np.float32,
    snowline_m: np.float32,
    aerial_depth: np.float32,
    atmo_r: np.float32,
    atmo_g: np.float32,
    atmo_b: np.float32,
) -> np.ndarray:
    """Single-pass fused PBR shader producing linear HDR RGB float32 (H, W, 3)."""
    h, w = elev.shape
    out = np.empty((h, w, 3), np.float32)

    zero = np.float32(0.0)
    one = np.float32(1.0)
    lut_max = np.float32(lut.shape[0] - 1)
    lut_last = lut.shape[0] - 2
    inv_max_dim = np.float32(1.0 / max(h, w))

    # Oren-Nayar rough diffuse constants (exact for orthographic V = (0, 0, 1))
    r2 = roughness * roughness
    on_A = one - np.float32(0.5) * r2 / (r2 + np.float32(0.33))
    on_B = np.float32(0.45) * r2 / (r2 + np.float32(0.09))

    # Halfway vector H = normalize(L + V) for orthographic V = (0, 0, 1) (ocean GGX specular!)
    hx = lx
    hy = ly
    hz = lz + one
    h_inv = one / np.sqrt(hx * hx + hy * hy + hz * hz)
    hx *= h_inv
    hy *= h_inv
    hz *= h_inv

    # Flat-plane normalization so exposure=0 always targets luminous AgX studio midtones
    flat_sun = max(lz, np.float32(0.18))
    norm_ref = (np.float32(0.2126) * (sun_r * flat_sun + sky_r)
                + np.float32(0.7152) * (sun_g * flat_sun + sky_g)
                + np.float32(0.0722) * (sun_b * flat_sun + sky_b))
    inv_ref = exposure_mul / max(norm_ref, np.float32(0.25))

    # Normalize sun color for crisp specular glint tint
    s_mx = max(sun_r, max(sun_g, max(sun_b, np.float32(1e-4))))
    st_r = sun_r / s_mx
    st_g = sun_g / s_mx
    st_b = sun_b / s_mx

    k_mx = max(sky_r, max(sky_g, max(sky_b, np.float32(1e-4))))
    kt_r = sky_r / k_mx
    kt_g = sky_g / k_mx
    kt_b = sky_b / k_mx

    # Shelf decay scales naturally with image size
    shelf_decay = np.float32(1.0 / max(min(h, w) * 0.055, 14.0))

    for i in nb.prange(h):
        yn = np.float32(i) * inv_max_dim
        for j in range(w):
            # Is this pixel part of the Floor / Ocean plane (nodata, padding, or sea <= 0)?
            if is_sea_mask[i, j]:
                # Apply user shadow strength & lift consistently on floor/ocean too!
                raw_sv = sun_vis[i, j]
                sv = one - (one - raw_sv) * shadow_strength
                if sv < zero:
                    sv = zero
                elif sv > one:
                    sv = one
                if shadow_lift > zero:
                    sv = sv + (one - sv) * shadow_lift
                gtao = sky_gtao[i, j]

                if floor_mode == 1:
                    # === PHYSICALLY-BASED REALISTIC OCEAN (Waves + Fresnel + GGX Sun Glint + Bathymetry) ===
                    xn = np.float32(j) * inv_max_dim
                    d_coast = coast_dist[i, j]
                    # Dampen wave amplitude gently right at the shoreline
                    w_eff = wave_str * min(one, np.float32(0.35) + d_coast * np.float32(0.08))
                    wnx, wny, wnz = _ocean_wave_normal(xn, yn, wave_scale, w_eff)

                    # Coastal shelf bathymetry: shallow turquoise -> deep abyssal sapphire
                    shelf = np.exp(-d_coast * shelf_decay)
                    # Subtle large-scale bathymetry variation offshore
                    br = oc_deep_r * (one - shelf) + oc_shal_r * shelf
                    bg = oc_deep_g * (one - shelf) + oc_shal_g * shelf
                    bb = oc_deep_b * (one - shelf) + oc_shal_b * shelf

                    # Subsurface water diffuse irradiance (continent cast shadows fall on the water!)
                    ndotl_w = max(zero, wnx * lx + wny * ly + wnz * lz)
                    # Deep water scatters strongly from sky + angled sunlight
                    diff_r = (sun_r * ndotl_w * sv * np.float32(0.92) + sky_r * gtao * np.float32(1.15)) * inv_ref
                    diff_g = (sun_g * ndotl_w * sv * np.float32(0.95) + sky_g * gtao * np.float32(1.15)) * inv_ref
                    diff_b = (sun_b * ndotl_w * sv * np.float32(0.98) + sky_b * gtao * np.float32(1.20)) * inv_ref

                    col_r = br * diff_r
                    col_g = bg * diff_g
                    col_b = bb * diff_b

                    # Schlick Fresnel sky reflection (V = (0,0,1) -> N.V = wnz)
                    ndotv = max(wnz, np.float32(0.05))
                    omv = one - ndotv
                    fres = np.float32(0.03) + np.float32(0.97) * (omv * omv * omv * omv * omv)
                    # Wave-tilted sky reflection picks up bright sky sheen on wave slopes!
                    slope_sheen = (np.float32(0.06) + np.float32(0.55) * fres + np.float32(0.14) * max(zero, wnx * lx + wny * ly)) * sky_reflect * gtao
                    col_r = col_r * (one - min(np.float32(0.55), slope_sheen)) + kt_r * slope_sheen * np.float32(0.68)
                    col_g = col_g * (one - min(np.float32(0.55), slope_sheen)) + kt_g * slope_sheen * np.float32(0.76)
                    col_b = col_b * (one - min(np.float32(0.55), slope_sheen)) + kt_b * slope_sheen * np.float32(0.92)

                    # Subtle large-scale sun-glint sheen gradient across the ocean + GGX microfacet sparkle!
                    if sun_glint > zero and sv > np.float32(0.01):
                        ndoth = max(zero, wnx * hx + wny * hy + wnz * hz)
                        # Sharp micro-ripple sun sparkle + silky broad water sheen
                        a1 = np.float32(0.055)
                        a1_2 = a1 * a1
                        denom1 = ndoth * ndoth * (a1_2 - one) + one
                        ggx_sharp = a1_2 / (np.float32(3.14159) * denom1 * denom1 + np.float32(1e-5))

                        a2 = np.float32(0.24)
                        a2_2 = a2 * a2
                        denom2 = ndoth * ndoth * (a2_2 - one) + one
                        ggx_broad = a2_2 / (np.float32(3.14159) * denom2 * denom2 + np.float32(1e-5))

                        # Gentle directional solar reflection sheen across the sea toward sun azimuth
                        sun_side = np.float32(0.65) + np.float32(0.55) * max(zero, (xn - np.float32(0.5)) * lx - (yn - np.float32(0.5)) * ly + np.float32(0.5))
                        spec = (ggx_sharp * np.float32(0.075) + ggx_broad * np.float32(0.24)) * sun_glint * sv * sun_side
                        col_r += st_r * spec
                        col_g += st_g * spec
                        col_b += st_b * spec

                    # Subtle shoreline foam & bright shallow water rim right along the coast
                    if coast_foam > zero and d_coast < np.float32(5.5):
                        foam = np.exp(-d_coast * np.float32(0.75)) * coast_foam * np.float32(0.42) * (np.float32(0.55) + np.float32(0.45) * sv)
                        col_r = col_r * (one - foam) + np.float32(0.86) * foam
                        col_g = col_g * (one - foam) + np.float32(0.92) * foam
                        col_b = col_b * (one - foam) + np.float32(0.95) * foam

                    out[i, j, 0] = max(col_r, zero)
                    out[i, j, 1] = max(col_g, zero)
                    out[i, j, 2] = max(col_b, zero)
                else:
                    # === SOLID STUDIO FLOOR (User-chosen color receiving real cast shadows & AO!) ===
                    # Subtle vignette-free studio lighting on flat plane N=(0,0,1)
                    direct_f = lz * sv
                    ao_f = max(np.float32(0.15), gtao)
                    ir_r = (sun_r * direct_f + sky_r * ao_f) * inv_ref
                    ir_g = (sun_g * direct_f + sky_g * ao_f) * inv_ref
                    ir_b = (sun_b * direct_f + sky_b * ao_f) * inv_ref
                    out[i, j, 0] = max(fl_r * ir_r, zero)
                    out[i, j, 1] = max(fl_g * ir_g, zero)
                    out[i, j, 2] = max(fl_b * ir_b, zero)
                continue

            # === LANDMASS / TERRAIN PBR SHADING ===
            e = elev[i, j]
            nx = normals[i, j, 0]
            ny = normals[i, j, 1]
            nz = normals[i, j, 2]

            # 1) Albedo from elevation LUT
            t = (e - p2) * inv_span
            if t < zero:
                t = zero
            elif t > one:
                t = one
            fx_lut = t * lut_max
            xi = int(fx_lut)
            if xi > lut_last:
                xi = lut_last
            f_lut = fx_lut - np.float32(xi)
            g_lut = one - f_lut
            ar = lut[xi, 0] * g_lut + lut[xi + 1, 0] * f_lut
            ag = lut[xi, 1] * g_lut + lut[xi + 1, 1] * f_lut
            ab = lut[xi, 2] * g_lut + lut[xi + 1, 2] * f_lut

            # 2) Optional draped map/image overlay (Reference Image 1 style!)
            if has_overlay:
                oa = overlay_alpha[i, j] * ov_opacity
                if oa > np.float32(1e-4):
                    sr = overlay_srgb[i, j, 0]
                    sg = overlay_srgb[i, j, 1]
                    sb = overlay_srgb[i, j, 2]
                    lr = sr / np.float32(12.92) if sr <= np.float32(0.04045) else ((sr + np.float32(0.055)) / np.float32(1.055)) ** np.float32(2.4)
                    lg = sg / np.float32(12.92) if sg <= np.float32(0.04045) else ((sg + np.float32(0.055)) / np.float32(1.055)) ** np.float32(2.4)
                    lb = sb / np.float32(12.92) if sb <= np.float32(0.04045) else ((sb + np.float32(0.055)) / np.float32(1.055)) ** np.float32(2.4)
                    if ov_sat != one:
                        lm = np.float32(0.2126) * lr + np.float32(0.7152) * lg + np.float32(0.0722) * lb
                        lr = max(zero, lm + (lr - lm) * ov_sat)
                        lg = max(zero, lm + (lg - lm) * ov_sat)
                        lb = max(zero, lm + (lb - lm) * ov_sat)
                    lr = min(lr, np.float32(0.86))
                    lg = min(lg, np.float32(0.86))
                    lb = min(lb, np.float32(0.86))
                    ioa = one - oa
                    ar = ar * ioa + lr * oa
                    ag = ag * ioa + lg * oa
                    ab = ab * ioa + lb * oa

            # 3) Alpine snow (altitude + slope shedding + aspect)
            if snow_amount > zero:
                slope_keep = (nz - np.float32(0.62)) * np.float32(3.8)
                if slope_keep < zero:
                    slope_keep = zero
                elif slope_keep > one:
                    slope_keep = one
                aspect_bias = (nx * lx + ny * ly) * np.float32(110.0)
                s_h = (e - (snowline_m + aspect_bias)) * np.float32(1.0 / 320.0)
                if s_h < zero:
                    s_h = zero
                elif s_h > one:
                    s_h = one
                sw = s_h * s_h * slope_keep * snow_amount
                if sw > zero:
                    isw = one - sw
                    ar = ar * isw + np.float32(0.84) * sw
                    ag = ag * isw + np.float32(0.87) * sw
                    ab = ab * isw + np.float32(0.91) * sw

            # 4) Direct Sun with Exact Oren-Nayar Rough Diffuse BRDF + User Shadow Controls
            raw_sv = sun_vis[i, j]
            eff_sv = one - (one - raw_sv) * shadow_strength
            if eff_sv < zero:
                eff_sv = zero
            elif eff_sv > one:
                eff_sv = one
            if shadow_lift > zero:
                eff_sv = eff_sv + (one - eff_sv) * shadow_lift

            ndotl = nx * lx + ny * ly + nz * lz
            if ndotl > zero:
                ndotv = max(nz, np.float32(1e-4))
                s_on = lz - ndotl * ndotv
                if s_on > zero:
                    on_fac = on_A + on_B * (s_on / max(ndotl, ndotv))
                else:
                    on_fac = on_A
                direct = ndotl * on_fac * eff_sv
            else:
                direct = zero

            # 5) Analytic GTAO Sky + Full-Res Micro-Crevice AO + Multi-Bounce GI
            gtao = sky_gtao[i, j]
            mao = micro_ao[i, j]
            ao_comb = gtao * (one - ao_strength * np.float32(0.55) * (one - mao))
            if ao_strength > np.float32(0.75):
                extra = (ao_strength - np.float32(0.75)) * np.float32(0.85)
                ao_comb = ao_comb ** (one + extra)
            if shadow_lift > zero:
                ao_comb = ao_comb + (one - ao_comb) * shadow_lift * np.float32(0.65)
            if ao_comb < np.float32(0.02):
                ao_comb = np.float32(0.02)

            albedo_lum = np.float32(0.2126) * ar + np.float32(0.7152) * ag + np.float32(0.0722) * ab
            occ_frac = one - min(ao_comb, one)
            ao_multi = ao_comb / max(one - albedo_lum * np.float32(0.52) * occ_frac, np.float32(0.25))
            bnc = bounce_gi[i, j] * bnc_i * albedo_lum

            ir_r = (sun_r * (direct + bnc) + sky_r * ao_multi) * inv_ref
            ir_g = (sun_g * (direct + bnc) + sky_g * ao_multi) * inv_ref
            ir_b = (sun_b * (direct + bnc) + sky_b * ao_multi) * inv_ref

            # 6) Warm Sunset / Twilight Alpenglow on highest sunlit ridges
            if alpenglow > zero and direct > np.float32(0.05) and t > np.float32(0.55):
                hi_w = (t - np.float32(0.55)) * np.float32(2.222)
                if hi_w > one:
                    hi_w = one
                ag_w = hi_w * hi_w * min(one, direct * np.float32(2.2)) * alpenglow
                ir_r *= one + ag_w * np.float32(0.55)
                ir_g *= one + ag_w * np.float32(0.14)
                ir_b *= one - ag_w * np.float32(0.18)

            fr_r = ar * ir_r
            fr_g = ag * ir_g
            fr_b = ab * ir_b

            # 7) Subtle Rayleigh Aerial Perspective in deep valleys
            if aerial_depth > zero:
                val = one - t
                atm = (one - np.exp(-np.float32(2.2) * val)) * np.float32(1.1246)
                w_atm = aerial_depth * np.float32(0.32) * atm
                iw = one - w_atm
                fr_r = fr_r * iw + atmo_r * w_atm
                fr_g = fr_g * iw + atmo_g * w_atm
                fr_b = fr_b * iw + atmo_b * w_atm

            out[i, j, 0] = max(fr_r, zero)
            out[i, j, 1] = max(fr_g, zero)
            out[i, j, 2] = max(fr_b, zero)

    return out


# ---------------------------------------------------------------------------
# Blender 4.x AgX & ACES Filmic Tone Mapping + Direct sRGB Quantization
# ---------------------------------------------------------------------------

@nb.njit(fastmath=True, inline="always")
def _agx_tonemap_rgb(r: np.float32, g: np.float32, b: np.float32):
    """Authentic Blender 4.x AgX Filmic Tone Mapping (inset -> log2 sigmoid -> outset)."""
    x0 = np.float32(0.84247906) * r + np.float32(0.07843360) * g + np.float32(0.07922375) * b
    x1 = np.float32(0.04232824) * r + np.float32(0.87846864) * g + np.float32(0.07916613) * b
    x2 = np.float32(0.04237565) * r + np.float32(0.07843360) * g + np.float32(0.87914297) * b

    min_ev = np.float32(-12.47393)
    inv_range = np.float32(1.0 / 16.5)

    v0 = min(np.float32(1.0), max(np.float32(0.0), (np.log2(max(x0, np.float32(1e-6))) - min_ev) * inv_range))
    v1 = min(np.float32(1.0), max(np.float32(0.0), (np.log2(max(x1, np.float32(1e-6))) - min_ev) * inv_range))
    v2 = min(np.float32(1.0), max(np.float32(0.0), (np.log2(max(x2, np.float32(1e-6))) - min_ev) * inv_range))

    p0 = v0 * v0; p0_4 = p0 * p0
    y0 = (np.float32(15.5) * p0_4 * p0 - np.float32(40.14) * p0_4 * v0
          + np.float32(31.96) * p0_4 - np.float32(6.868) * p0 * v0
          + np.float32(0.4298) * p0 + np.float32(0.1191) * v0 - np.float32(0.00232))

    p1 = v1 * v1; p1_4 = p1 * p1
    y1 = (np.float32(15.5) * p1_4 * p1 - np.float32(40.14) * p1_4 * v1
          + np.float32(31.96) * p1_4 - np.float32(6.868) * p1 * v1
          + np.float32(0.4298) * p1 + np.float32(0.1191) * v1 - np.float32(0.00232))

    p2 = v2 * v2; p2_4 = p2 * p2
    y2 = (np.float32(15.5) * p2_4 * p2 - np.float32(40.14) * p2_4 * v2
          + np.float32(31.96) * p2_4 - np.float32(6.868) * p2 * v2
          + np.float32(0.4298) * p2 + np.float32(0.1191) * v2 - np.float32(0.00232))

    o0 = np.float32(1.19687900) * y0 - np.float32(0.09802088) * y1 - np.float32(0.09902974) * y2
    o1 = -np.float32(0.05289685) * y0 + np.float32(1.15190313) * y1 - np.float32(0.09896118) * y2
    o2 = -np.float32(0.05297163) * y0 - np.float32(0.09804345) * y1 + np.float32(1.15107367) * y2

    o0 = min(np.float32(1.0), max(np.float32(0.0), o0)) ** np.float32(1.04)
    o1 = min(np.float32(1.0), max(np.float32(0.0), o1)) ** np.float32(1.04)
    o2 = min(np.float32(1.0), max(np.float32(0.0), o2)) ** np.float32(1.04)
    return o0, o1, o2


@nb.njit(fastmath=True, inline="always")
def _lin_to_srgb(v: np.float32) -> np.float32:
    if v <= np.float32(0.0):
        return np.float32(0.0)
    if v >= np.float32(1.0):
        return np.float32(1.0)
    if v <= np.float32(0.0031308):
        return np.float32(12.92) * v
    return np.float32(1.055) * (v ** np.float32(1.0 / 2.4)) - np.float32(0.055)


@nb.njit(parallel=True, cache=True, fastmath=True)
def _tonemap_to_uint8_bgra(hdr: np.ndarray, alpha: np.ndarray, has_alpha: bool, mode: int) -> np.ndarray:
    h, w, _ = hdr.shape
    ch = 4 if has_alpha else 3
    out = np.empty((h, w, ch), np.uint8)
    s255 = np.float32(255.0)
    half = np.float32(0.5)
    for i in nb.prange(h):
        for j in range(w):
            r = hdr[i, j, 0]
            g = hdr[i, j, 1]
            b = hdr[i, j, 2]
            if mode == 0:
                sr, sg, sb = _agx_tonemap_rgb(r, g, b)
            elif mode == 1:
                ar = (r * (np.float32(2.51) * r + np.float32(0.03))) / (r * (np.float32(2.43) * r + np.float32(0.59)) + np.float32(0.14))
                ag = (g * (np.float32(2.51) * g + np.float32(0.03))) / (g * (np.float32(2.43) * g + np.float32(0.59)) + np.float32(0.14))
                ab = (b * (np.float32(2.51) * b + np.float32(0.03))) / (b * (np.float32(2.43) * b + np.float32(0.59)) + np.float32(0.14))
                sr, sg, sb = _lin_to_srgb(ar), _lin_to_srgb(ag), _lin_to_srgb(ab)
            else:
                sr = _lin_to_srgb(r / (np.float32(1.0) + np.float32(0.22) * r) * np.float32(1.12))
                sg = _lin_to_srgb(g / (np.float32(1.0) + np.float32(0.22) * g) * np.float32(1.12))
                sb = _lin_to_srgb(b / (np.float32(1.0) + np.float32(0.22) * b) * np.float32(1.12))
            out[i, j, 2] = int(sr * s255 + half)
            out[i, j, 1] = int(sg * s255 + half)
            out[i, j, 0] = int(sb * s255 + half)
            if has_alpha:
                av = int(min(np.float32(1.0), max(np.float32(0.0), alpha[i, j])) * s255 + half)
                out[i, j, 3] = av
    return out


@nb.njit(parallel=True, cache=True, fastmath=True)
def _tonemap_to_uint16_bgra(hdr: np.ndarray, alpha: np.ndarray, has_alpha: bool, mode: int) -> np.ndarray:
    h, w, _ = hdr.shape
    ch = 4 if has_alpha else 3
    out = np.empty((h, w, ch), np.uint16)
    s65535 = np.float32(65535.0)
    half = np.float32(0.5)
    for i in nb.prange(h):
        for j in range(w):
            r = hdr[i, j, 0]
            g = hdr[i, j, 1]
            b = hdr[i, j, 2]
            if mode == 0:
                sr, sg, sb = _agx_tonemap_rgb(r, g, b)
            elif mode == 1:
                ar = (r * (np.float32(2.51) * r + np.float32(0.03))) / (r * (np.float32(2.43) * r + np.float32(0.59)) + np.float32(0.14))
                ag = (g * (np.float32(2.51) * g + np.float32(0.03))) / (g * (np.float32(2.43) * g + np.float32(0.59)) + np.float32(0.14))
                ab = (b * (np.float32(2.51) * b + np.float32(0.03))) / (b * (np.float32(2.43) * b + np.float32(0.59)) + np.float32(0.14))
                sr, sg, sb = _lin_to_srgb(ar), _lin_to_srgb(ag), _lin_to_srgb(ab)
            else:
                sr = _lin_to_srgb(r / (np.float32(1.0) + np.float32(0.22) * r) * np.float32(1.12))
                sg = _lin_to_srgb(g / (np.float32(1.0) + np.float32(0.22) * g) * np.float32(1.12))
                sb = _lin_to_srgb(b / (np.float32(1.0) + np.float32(0.22) * b) * np.float32(1.12))
            out[i, j, 2] = int(sr * s65535 + half)
            out[i, j, 1] = int(sg * s65535 + half)
            out[i, j, 0] = int(sb * s65535 + half)
            if has_alpha:
                av = int(min(np.float32(1.0), max(np.float32(0.0), alpha[i, j])) * s65535 + half)
                out[i, j, 3] = av
    return out


# ---------------------------------------------------------------------------
# Public Composition & Export Functions
# ---------------------------------------------------------------------------

def shade_terrain(inputs: ShadeTerrainInput) -> Tuple[np.ndarray, np.ndarray]:
    """Compute linear HDR RGB and the corresponding sea/floor mask."""
    context = _prepare_shade_context(inputs)
    hdr = _shade_linear_pbr_nb(*_kernel_arguments(context))
    return hdr, context.sea_mask


def _prepare_shade_context(inputs):
    sea_mask, land_mask = _sea_mask(inputs.water, inputs.valid, inputs.style, inputs.floor)
    low, high, inverse = _terrain_percentiles(inputs.elev, land_mask)
    lut, low, inverse = _palette_values(inputs.style, inputs.elev, inputs.valid, (low, high, inverse))
    floor_mode = _floor_mode(inputs.floor)
    coast = _coast_distance(sea_mask, inputs.elev.shape, floor_mode)
    return _ShadeContext(
        arrays=_terrain_arrays(inputs, sea_mask, coast),
        palette=(lut, np.float32(low), np.float32(inverse)),
        overlay=_overlay_parameters(inputs),
        lighting=_lighting_parameters(inputs.light),
        surface=_surface_parameters(inputs.floor, floor_mode),
        terrain=_terrain_parameters(inputs, low, high),
        sea_mask=sea_mask,
    )


def _terrain_arrays(inputs, sea_mask, coast):
    return (
        np.ascontiguousarray(inputs.elev, np.float32),
        np.ascontiguousarray(inputs.normals, np.float32),
        np.ascontiguousarray(inputs.sun_visibility, np.float32),
        np.ascontiguousarray(inputs.sky, np.float32),
        np.ascontiguousarray(inputs.bounce, np.float32),
        np.ascontiguousarray(inputs.micro_ao, np.float32),
        np.ascontiguousarray(sea_mask, bool),
        np.ascontiguousarray(inputs.valid, bool),
        np.ascontiguousarray(coast, np.float32),
    )


def _overlay_parameters(inputs):
    enabled, rgb, alpha = _overlay_inputs(inputs.style, inputs.overlay_rgb, inputs.overlay_alpha)
    return (rgb, alpha, enabled, np.float32(inputs.style.overlay_opacity),
            np.float32(inputs.style.overlay_saturation))


def _lighting_parameters(light):
    azimuth, elevation = math.radians(light.azimuth), math.radians(light.elevation)
    lx, ly, lz = math.sin(azimuth) * math.cos(elevation), math.cos(azimuth) * math.cos(elevation), math.sin(elevation)
    sr, sg, sb = auto_sun_tint_linear(light.elevation) if light.sun_color_auto else hex_to_linear(light.sun_tint)
    sun = (sr * light.sun_intensity, sg * light.sun_intensity, sb * light.sun_intensity)
    sky = tuple(value * light.sky_intensity for value in hex_to_linear(light.sky_tint))
    exposure = (2.0 ** light.exposure) * 1.48
    values = (lx, ly, lz, *sun, *sky, light.bounce_intensity, light.ambient_occlusion,
              light.shadow_strength, light.shadow_lift, light.alpenglow, light.roughness, exposure)
    return tuple(np.float32(value) for value in values)


def _surface_parameters(floor, floor_mode):
    colors = tuple(hex_to_linear(color) for color in (floor.color, floor.ocean_deep, floor.ocean_shallow))
    values = (floor_mode, *colors[0], *colors[1], *colors[2], floor.wave_strength,
              floor.wave_scale, floor.sun_glint, floor.sky_reflect, floor.coast_foam)
    return (values[0], *(np.float32(value) for value in values[1:]))


def _terrain_parameters(inputs, low, high):
    style, light = inputs.style, inputs.light
    latitude = abs(float(inputs.latitude))
    snowline_lat = float(np.interp(latitude, [0, 20, 35, 45, 55, 90], [4900, 5200, 3500, 2200, 1100, 700]))
    snowline = min(snowline_lat, low + (high - low) * (0.92 - 0.38 * style.snow))
    low_sun = max(0.0, min(1.0, 1.0 - (light.elevation - 5.0) / 30.0))
    atmosphere = (0.28 + 0.24 * low_sun, 0.38 + 0.06 * low_sun, 0.54 - 0.08 * low_sun)
    return (np.float32(style.snow), np.float32(snowline), np.float32(style.aerial_depth),
            *(np.float32(value) for value in atmosphere))


def _kernel_arguments(context):
    lut, low, inverse = context.palette
    rgb, alpha, enabled, opacity, saturation = context.overlay
    surface = (opacity, saturation, low, inverse)
    return (context.arrays + (lut, rgb, alpha, enabled) + surface + context.lighting
            + context.surface + context.terrain)


def _inject_png_dpi(png_bytes: bytes, dpi: int) -> bytes:
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n") or dpi <= 0:
        return png_bytes
    ppm = int(round(dpi / 0.0254))
    payload = struct.pack(">IIB", ppm, ppm, 1)
    crc = zlib.crc32(b"pHYs" + payload) & 0xFFFFFFFF
    chunk = struct.pack(">I", len(payload)) + b"pHYs" + payload + struct.pack(">I", crc)
    return png_bytes[:33] + chunk + png_bytes[33:]


def encode_image(hdr_rgb: np.ndarray, options: ImageEncodingOptions = ImageEncodingOptions()) -> bytes:
    """Tone-map HDR linear RGB(A) and encode to lossless PNG (8/16-bit) or preview JPEG."""
    tonemap, bit_depth, dpi, fmt = options.tonemap, options.bit_depth, options.dpi, options.fmt
    fast_compress, alpha, overlay_rgba = options.fast_compress, options.alpha, options.overlay_rgba
    has_alpha = alpha is not None

    if fmt == "jpg" and not has_alpha:
        bgr8 = tonemap_to_bgra(hdr_rgb, tonemap, 8, alpha)
        if overlay_rgba is not None:
            bgr8 = composite_rgba_overlay(bgr8, overlay_rgba)
        ok, buf = cv2.imencode(".jpg", bgr8, [cv2.IMWRITE_JPEG_QUALITY, 94])
        if not ok:
            raise RuntimeError("Falha ao codificar JPEG")
        return buf.tobytes()

    level = 1 if fast_compress else 3
    pixels = tonemap_to_bgra(hdr_rgb, tonemap, bit_depth, alpha)
    if overlay_rgba is not None:
        pixels = composite_rgba_overlay(pixels, overlay_rgba)
    ok, buf = cv2.imencode(".png", pixels, [cv2.IMWRITE_PNG_COMPRESSION, level])
    if not ok:
        raise RuntimeError("Falha ao codificar PNG")
    return _inject_png_dpi(buf.tobytes(), dpi)


def tonemap_to_bgra(
    hdr_rgb: np.ndarray,
    tonemap: str = "agx",
    bit_depth: int = 8,
    alpha: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Return tone-mapped BGRA/BGR pixels shared by PNG and GeoTIFF outputs."""
    mode = 0 if tonemap == "agx" else (1 if tonemap == "aces" else 2)
    has_alpha = alpha is not None
    a_arr = np.ascontiguousarray(alpha, np.float32) if has_alpha else np.empty((1, 1), np.float32)
    if bit_depth == 16:
        return _tonemap_to_uint16_bgra(hdr_rgb, a_arr, has_alpha, mode)
    return _tonemap_to_uint8_bgra(hdr_rgb, a_arr, has_alpha, mode)


def save_image(path: str | Path, hdr_rgb: np.ndarray, options: ImageEncodingOptions) -> Path:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = encode_image(hdr_rgb, options)
    tmp = dest.with_name(f"{dest.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dest


def warmup_shader() -> None:
    z = np.zeros((16, 16), dtype=np.float32)
    n = np.zeros((16, 16, 3), dtype=np.float32)
    n[:, :, 2] = 1.0
    v = np.ones((16, 16), dtype=bool)
    w = np.zeros((16, 16), dtype=bool)
    inputs = ShadeTerrainInput(z, n, z, z, z, z, w, v, -22.5,
                               LightConfig(), StyleConfig(), FloorConfig(mode="ocean"))
    hdr, _ = shade_terrain(inputs)
    _ = encode_image(hdr, ImageEncodingOptions(fmt="jpg"))
    _ = encode_image(hdr, ImageEncodingOptions(alpha=np.ones((16, 16), np.float32), fast_compress=True))
