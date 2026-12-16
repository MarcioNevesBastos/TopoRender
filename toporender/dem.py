"""Unified DEM loader: high-detail eroded demo terrain, GeoTIFF/PNG, and AWS Terrarium tiles."""

from __future__ import annotations

import logging
import math
import os
import random
from itertools import islice
from statistics import median
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
import numba as nb
import requests
from affine import Affine
from PIL import Image
from requests.adapters import HTTPAdapter

from . import VERSION
from .config import APP_HOME, ASPECT_RATIOS, LONG_SIDE_MAX, LONG_SIDE_MIN, DemConfig
from .spatial import SpatialReference, crop_reference, pad_reference, resize_reference

logger = logging.getLogger("toporender")

TILE_SIZE = 256
MAX_ZOOM = 15
MAX_TILES = 1024
EARTH_MPP_Z0 = 156543.03392
TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
MARGIN_FRAC = 0.06
WEB_MERCATOR_HALF_EXTENT = 20037508.342789244

_SESSION_LOCK = threading.Lock()
_SESSION: Optional[requests.Session] = None


@dataclass(frozen=True)
class DemGrid:
    """Loaded elevation grid in meters (with shadow margin around core)."""

    elev: np.ndarray                 # float32 (H_full, W_full) in meters
    valid: np.ndarray                # bool (H_full, W_full)
    core: Tuple[int, int, int, int]  # (row0, row1, col0, col1)
    mpp: float                       # meters per pixel (X)
    ax: float = 1.0                  # pixel X aspect factor
    ay: float = 1.0                  # pixel Y aspect factor
    lat: float = -22.5               # center latitude (degrees)
    source: str = "demo"
    spatial_ref: Optional[SpatialReference] = None
    source_valid: Optional[np.ndarray] = None

    def __post_init__(self) -> None:
        if self.source_valid is None:
            object.__setattr__(self, "source_valid", self.valid)

    @property
    def core_shape(self) -> Tuple[int, int]:
        r0, r1, c0, c1 = self.core
        return (r1 - r0, c1 - c0)


@dataclass(frozen=True)
class TileEstimate:
    zoom: int
    tile_count: int
    estimated_bytes: Optional[int]
    downloadable: bool


@dataclass(frozen=True)
class _TilePlan:
    zoom: int
    pixels: Tuple[float, float, float, float]
    expanded: Tuple[float, float, float, float]
    tiles: Tuple[int, int, int, int]
    size: Tuple[int, int]
    scale: Tuple[float, float]

    @property
    def tile_count(self) -> int:
        tx0, ty0, tx1, ty1 = self.tiles
        return (tx1 - tx0 + 1) * (ty1 - ty0 + 1)


# ---------------------------------------------------------------------------
# Fast Numba Procedural Eroded Alpine Demo DEM (Zero-blur dendritic detail!)
# ---------------------------------------------------------------------------

@nb.njit(fastmath=True, inline="always")
def _hash2(ix: int, iy: int, seed: int) -> np.float32:
    n = np.int64(ix) * np.int64(374761393) + np.int64(iy) * np.int64(668265263) + np.int64(seed) * np.int64(1442695041)
    n = (n ^ (n >> 13)) * np.int64(1274126177)
    n = n ^ (n >> 16)
    return np.float32((n & np.int64(0x7FFFFFFF)) * (1.0 / 2147483647.0))


@nb.njit(fastmath=True, inline="always")
def _grad_noise_and_deriv(x: np.float32, y: np.float32, seed: int):
    """Smooth quintic value noise + exact analytical derivatives (for erosion modulation!)."""
    ix = int(math.floor(x))
    iy = int(math.floor(y))
    fx = x - np.float32(ix)
    fy = y - np.float32(iy)

    # Quintic fade: u = 6t^5 - 15t^4 + 10t^3, du = 30t^4 - 60t^3 + 30t^2
    u = fx * fx * fx * (fx * (fx * np.float32(6.0) - np.float32(15.0)) + np.float32(10.0))
    v = fy * fy * fy * (fy * (fy * np.float32(6.0) - np.float32(15.0)) + np.float32(10.0))
    du = np.float32(30.0) * fx * fx * (fx - np.float32(1.0)) * (fx - np.float32(1.0))
    dv = np.float32(30.0) * fy * fy * (fy - np.float32(1.0)) * (fy - np.float32(1.0))

    a = _hash2(ix, iy, seed)
    b = _hash2(ix + 1, iy, seed)
    c = _hash2(ix, iy + 1, seed)
    d = _hash2(ix + 1, iy + 1, seed)

    k0 = a
    k1 = b - a
    k2 = c - a
    k3 = a - b - c + d

    val = k0 + k1 * u + k2 * v + k3 * u * v
    dx = (k1 + k3 * v) * du
    dy = (k2 + k3 * u) * dv
    return val, dx, dy


@nb.njit(parallel=True, cache=True, fastmath=True)
def _generate_eroded_alpine_nb(h: int, w: int, seed: int) -> np.ndarray:
    """Synthesize a hyper-detailed dendritic eroded mountain range DEM.

    Uses Inigo Quilez derivative-damped ridged multifractal (fBm erosion trick):
    steep slopes spawn sharp dendritic secondary ridges and fine gullies while
    valley floors flatten naturally into realistic alluvial basins — mimicking
    real LiDAR/SRTM terrain at every zoom level up to 8192 px!
    """
    out = np.empty((h, w), np.float32)
    inv_s = np.float32(1.0 / max(h, w))
    # Rotate each octave by golden-ish orthogonal matrix to eliminate grid axes
    m00 = np.float32(0.80)
    m01 = np.float32(-0.60)
    m10 = np.float32(0.60)
    m11 = np.float32(0.80)

    for i in nb.prange(h):
        yn = np.float32(i) * inv_s
        for j in range(w):
            xn = np.float32(j) * inv_s

            # Domain warp for natural tectonic folding
            wx, _, _ = _grad_noise_and_deriv(xn * np.float32(3.2) + np.float32(4.1),
                                             yn * np.float32(3.2) + np.float32(1.7), seed + 1)
            wy, _, _ = _grad_noise_and_deriv(xn * np.float32(3.2) + np.float32(9.3),
                                             yn * np.float32(3.2) + np.float32(6.2), seed + 2)
            px = xn * np.float32(3.6) + (wx - np.float32(0.5)) * np.float32(0.75)
            py = yn * np.float32(3.6) + (wy - np.float32(0.5)) * np.float32(0.75)

            # Macro tectonic massif envelope (NW-SE cordillera + wide alluvial plain & valley)
            d_spine = xn - np.float32(0.42) + np.float32(0.14) * np.sin(yn * np.float32(4.6))
            spine = np.exp(-(d_spine * d_spine) / np.float32(0.085))
            massif_se = np.exp(-(((xn - np.float32(0.72)) ** 2) / np.float32(0.09)
                                 + ((yn - np.float32(0.68)) ** 2) / np.float32(0.11)))
            massif_ne = np.exp(-(((xn - np.float32(0.82)) ** 2) / np.float32(0.045)
                                 + ((yn - np.float32(0.22)) ** 2) / np.float32(0.055)))
            macro = np.float32(0.16) + np.float32(0.95) * spine + np.float32(0.72) * massif_se + np.float32(0.48) * massif_ne

            # 10-octave smooth-ridged multifractal (natural alpine peaks & dendritic spurs, zero knife-edge artifacts)
            elev_r = np.float32(0.0)
            elev_f = np.float32(0.0)
            amp = np.float32(1.0)
            weight = np.float32(1.0)
            dx_acc = np.float32(0.0)
            dy_acc = np.float32(0.0)
            qx = px
            qy = py
            eps_r = np.float32(0.035)
            for oct_i in range(10):
                n, gx, gy = _grad_noise_and_deriv(qx, qy, seed + 10 + oct_i * 7)
                # Smooth C-infinity ridge fold: 1 - sqrt((2n - 1)^2 + eps)
                s_val = np.float32(2.0) * n - np.float32(1.0)
                sq = np.sqrt(s_val * s_val + eps_r)
                r = np.float32(1.0) - sq
                if r < np.float32(0.0):
                    r = np.float32(0.0)
                # Analytic derivative of smooth ridge
                dr_dn = np.float32(-2.0) * s_val / sq
                rgx = dr_dn * gx
                rgy = dr_dn * gy
                r2 = r * r
                dx_acc += rgx * amp
                dy_acc += rgy * amp
                # Erosion-like gradient damping: steep slopes carve fine dendritic gullies
                grad_damp = np.float32(1.0) / (np.float32(1.0) + np.float32(0.55) * (dx_acc * dx_acc + dy_acc * dy_acc))
                elev_r += r2 * weight * amp * grad_damp
                elev_f += n * amp * grad_damp
                weight = min(np.float32(1.0), max(np.float32(0.22), r * np.float32(1.35)))
                amp *= np.float32(0.52)
                nx_q = (m00 * qx + m01 * qy) * np.float32(2.04) + np.float32(1.37)
                ny_q = (m10 * qx + m11 * qy) * np.float32(2.04) + np.float32(2.91)
                qx, qy = nx_q, ny_q

            # Combine ridged mountain crests with broad alluvial valleys (like real SRTM/LiDAR!)
            raw_h = (elev_r * np.float32(0.76) + elev_f * np.float32(0.24)) * macro * np.float32(2400.0)
            # Smooth alluvial plains at low elevation (flat valley floors + sharp mountain foothills!)
            basin = np.float32(460.0)
            if raw_h < basin:
                t = raw_h / basin
                h_m = basin * (np.float32(0.10) * t + np.float32(0.90) * t * t * t)
            else:
                h_m = raw_h

            # Coastal bay in SW corner
            bay = np.exp(-(((xn - np.float32(0.08)) ** 2) / np.float32(0.028)
                           + ((yn - np.float32(0.88)) ** 2) / np.float32(0.036))) * np.float32(920.0)
            h_m = h_m - bay - np.float32(85.0)
            if h_m < np.float32(-200.0):
                h_m = np.float32(-200.0)
            out[i, j] = h_m
    return out


def generate_demo_dem(long_side: int, seed: int = 42) -> DemGrid:
    """Generate high-detail eroded alpine Demo DEM directly at target resolution."""
    w = int(long_side)
    h = int(round(long_side * 0.85))
    margin = max(8, int(round(MARGIN_FRAC * max(h, w))))
    full_h = h + 2 * margin
    full_w = w + 2 * margin
    elev = _generate_eroded_alpine_nb(full_h, full_w, seed)
    valid = np.ones((full_h, full_w), dtype=bool)
    mpp = 45000.0 / float(max(h, w))  # ~45 km wide mountain range
    return DemGrid(
        elev=elev,
        valid=valid,
        core=(margin, margin + h, margin, margin + w),
        mpp=mpp,
        ax=1.0,
        ay=1.0,
        lat=-22.5,
        source="demo",
    )


# ---------------------------------------------------------------------------
# Online AWS Terrarium Elevation Tiles
# ---------------------------------------------------------------------------

def _lonlat_to_pixel(lon: float, lat: float, z: int) -> Tuple[float, float]:
    lat = max(-85.0, min(85.0, lat))
    n = TILE_SIZE * (2 ** z)
    px = (lon + 180.0) / 360.0 * n
    py = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return px, py


def _meters_per_pixel(lat: float, z: int) -> float:
    return EARTH_MPP_Z0 * math.cos(math.radians(lat)) / (2 ** z)


def _validate_tile_request(bbox, long_side: int) -> Tuple[float, float, float, float]:
    _validate_tile_resolution(long_side)
    if not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
        raise ValueError("Área ou resolução inválida para Terrarium")
    west, south, east, north = _tile_bbox_values(bbox)
    if not (-180 <= west < east <= 180 and -85 <= south < north <= 85):
        raise ValueError("Área inválida: use oeste < leste e sul < norte dentro de ±85°")
    return west, south, east, north


def _validate_tile_resolution(long_side):
    if isinstance(long_side, bool) or not isinstance(long_side, int):
        raise ValueError("Resolução inválida para estimar tiles")
    if not LONG_SIDE_MIN <= long_side <= LONG_SIDE_MAX:
        raise ValueError("Área ou resolução inválida para Terrarium")


def _tile_bbox_values(bbox):
    try:
        values = tuple(float(value) for value in bbox)
    except (TypeError, ValueError) as exc:
        raise ValueError("Coordenadas inválidas para Terrarium") from exc
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Coordenadas inválidas para Terrarium")
    return values


def _terrarium_tile_plan(bbox, long_side: int) -> _TilePlan:
    west, south, east, north = _validate_tile_request(bbox, long_side)
    zoom = MAX_ZOOM
    for candidate in range(MAX_ZOOM + 1):
        x0, y0 = _lonlat_to_pixel(west, north, candidate)
        x1, y1 = _lonlat_to_pixel(east, south, candidate)
        if max(x1 - x0, y1 - y0) >= long_side:
            zoom = candidate
            break
    x0, y0 = _lonlat_to_pixel(west, north, zoom)
    x1, y1 = _lonlat_to_pixel(east, south, zoom)
    dx, dy = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
    width, height = ((long_side, max(16, int(round(long_side * dy / dx)))) if dx >= dy
                     else (max(16, int(round(long_side * dx / dy))), long_side))
    sx, sy = width / dx, height / dy
    margin = int(math.ceil(MARGIN_FRAC * max(width, height)))
    limit = float(TILE_SIZE * (2 ** zoom))
    xs0, xs1 = max(0.0, x0 - margin / sx), min(limit, x1 + margin / sx)
    ys0, ys1 = max(0.0, y0 - margin / sy), min(limit, y1 + margin / sy)
    tx0, tx1 = int(xs0 // TILE_SIZE), int((xs1 - 1e-9) // TILE_SIZE)
    ty0, ty1 = int(ys0 // TILE_SIZE), int((ys1 - 1e-9) // TILE_SIZE)
    return _TilePlan(zoom, (x0, y0, x1, y1), (xs0, ys0, xs1, ys1),
                     (tx0, ty0, tx1, ty1), (width, height), (sx, sy))


def _cached_tile_samples(zoom: Optional[int]) -> list[int]:
    root = APP_HOME / "tiles"
    if root.is_symlink() or not root.is_dir():
        return []
    search = (root / str(zoom)).glob("*/*.png") if zoom is not None else root.glob("*/*/*.png")
    limit = 128 if zoom is not None else 512
    sizes = []
    for path in islice(search, limit):
        if path.is_symlink() or not path.is_file() or not _valid_tile(path):
            continue
        sizes.append(path.stat().st_size)
    return sizes


def estimate_terrarium_tiles(
    bbox: Tuple[float, float, float, float],
    long_side: int,
) -> TileEstimate:
    """Estimate the loader's tile count and storage from bounded cache samples."""
    plan = _terrarium_tile_plan(bbox, long_side)
    samples = _cached_tile_samples(plan.zoom) or _cached_tile_samples(None)
    estimated = int(math.ceil(median(samples) * plan.tile_count)) if samples else None
    return TileEstimate(plan.zoom, plan.tile_count, estimated, plan.tile_count <= MAX_TILES)


def _terrarium_relief_rgb(elevation: np.ndarray) -> np.ndarray:
    ramp = np.clip((elevation + np.float32(120.0)) / np.float32(5200.0), 0.0, 1.0)
    stops = np.array([0.0, 0.18, 0.42, 0.68, 0.88, 1.0], dtype=np.float32)
    colors = np.array([[34, 72, 55], [78, 112, 72], [143, 145, 100],
                       [172, 157, 123], [214, 203, 179], [244, 241, 232]], dtype=np.float32)
    base = np.stack([np.interp(ramp, stops, colors[:, channel]) for channel in range(3)], axis=2)
    dy, dx = np.gradient(elevation)
    norm = np.sqrt(dx * dx + dy * dy + np.float32(120.0 ** 2))
    illumination = np.clip((-(dx + dy) * np.float32(0.45) + np.float32(120.0)) / norm, -1.0, 1.0)
    shade = np.clip(np.float32(0.68) + np.float32(0.32) * illumination, 0.42, 1.0)
    return np.ascontiguousarray(np.clip(base * shade[:, :, None], 0, 255), dtype=np.uint8)


def terrarium_preview_tile(z: int, x: int, y: int) -> bytes:
    """Return a bounded, shaded RGB PNG for one Terrarium cache tile."""
    if min(z, x, y) < 0 or z > MAX_ZOOM or max(x, y) >= 2 ** z:
        raise ValueError("Coordenada de tile fora dos limites")
    from io import BytesIO

    path = _download_tile(z, x, y)
    preview = Image.fromarray(_terrarium_relief_rgb(_decode_terrarium(path)))
    encoded = BytesIO()
    preview.save(encoded, format="PNG", optimize=True)
    return encoded.getvalue()


def _get_session() -> requests.Session:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            s = requests.Session()
            adapter = HTTPAdapter(pool_maxsize=12)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            s.headers.update({"User-Agent": f"TopoRender/{VERSION}"})
            _SESSION = s
        return _SESSION


def _valid_tile(path: Path) -> bool:
    try:
        with Image.open(path, formats=["PNG"]) as image:
            if image.size != (TILE_SIZE, TILE_SIZE):
                return False
            image.load()
            return True
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


def _save_tile(dest, content):
    tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(content)
        if not _valid_tile(tmp):
            raise ValueError("Tile inválido")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _download_tile(z: int, x: int, y: int) -> Path:
    dest = APP_HOME / "tiles" / str(z) / str(x) / f"{y}.png"
    if _valid_tile(dest):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = TERRARIUM_URL.format(z=z, x=x, y=y)
    session = _get_session()
    last_err: Optional[Exception] = None
    for attempt in range(4):
        try:
            resp = session.get(url, timeout=18.0)
            resp.raise_for_status()
            _save_tile(dest, resp.content)
            return dest
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep((0.4 * (2 ** attempt)) * random.uniform(0.8, 1.2))
    raise RuntimeError(f"Falha ao baixar tile ({z}/{x}/{y}): {last_err}")


def _decode_terrarium(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        arr = np.asarray(im.convert("RGB"), dtype=np.float32)
    return (arr[:, :, 0] * np.float32(256.0) + arr[:, :, 1] + arr[:, :, 2] * np.float32(1.0 / 256.0)
            - np.float32(32768.0))


def load_terrarium_dem(bbox: Tuple[float, float, float, float], long_side: int) -> DemGrid:
    """Download/load cached Terrarium tiles for bbox and build crisp DemGrid."""
    plan = _terrarium_tile_plan(bbox, long_side)
    if plan.tile_count > MAX_TILES:
        raise ValueError("Área excede o limite de tiles; reduza a área ou a resolução")
    chosen_z = plan.zoom
    x0, y0, x1, y1 = plan.pixels
    xs0, ys0, xs1, ys1 = plan.expanded
    tx0, ty0, tx1, ty1 = plan.tiles
    W, H = plan.size
    sx, sy = plan.scale
    tiles = [(chosen_z, tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]
    with ThreadPoolExecutor(max_workers=10) as pool:
        paths = list(pool.map(lambda t: _download_tile(*t), tiles))

    ntx, nty = tx1 - tx0 + 1, ty1 - ty0 + 1
    mosaic = np.empty((nty * TILE_SIZE, ntx * TILE_SIZE), dtype=np.float32)
    for (z_, tx, ty), p in zip(tiles, paths):
        r0, c0 = (ty - ty0) * TILE_SIZE, (tx - tx0) * TILE_SIZE
        mosaic[r0:r0 + TILE_SIZE, c0:c0 + TILE_SIZE] = _decode_terrarium(p)

    ml = int(round((x0 - xs0) * sx))
    mr = int(round((xs1 - x1) * sx))
    mt = int(round((y0 - ys0) * sy))
    mb = int(round((ys1 - y1) * sy))
    full_w = W + ml + mr
    full_h = H + mt + mb

    ox, oy = tx0 * TILE_SIZE, ty0 * TILE_SIZE
    box = (xs0 - ox, ys0 - oy, xs1 - ox, ys1 - oy)
    resample = Image.LANCZOS if sx <= 1.0 else Image.BICUBIC
    elev = np.asarray(
        Image.fromarray(mosaic, mode="F").resize((full_w, full_h), resample, box=box),
        dtype=np.float32,
    )
    lat_c = 0.5 * (float(bbox[1]) + float(bbox[3]))
    mpp = _meters_per_pixel(lat_c, chosen_z) / sx
    world_resolution = (2.0 * WEB_MERCATOR_HALF_EXTENT) / (TILE_SIZE * 2 ** chosen_z)
    transform = Affine(world_resolution * (xs1 - xs0) / full_w, 0.0,
                       -WEB_MERCATOR_HALF_EXTENT + xs0 * world_resolution,
                       0.0, -world_resolution * (ys1 - ys0) / full_h,
                       WEB_MERCATOR_HALF_EXTENT - ys0 * world_resolution)
    return DemGrid(
        elev=np.ascontiguousarray(elev, dtype=np.float32),
        valid=np.ones((full_h, full_w), dtype=bool),
        core=(mt, mt + H, ml, ml + W),
        mpp=float(mpp),
        ax=1.0,
        ay=1.0,
        lat=lat_c,
        source="terrarium",
        spatial_ref=SpatialReference("EPSG:3857", transform, full_w, full_h),
    )


# ---------------------------------------------------------------------------
# Local File Loader (GeoTIFF / PNG Heightmaps — Full Native Resolution!)
# ---------------------------------------------------------------------------

def _fit_dims(h: int, w: int, long_side: int) -> Tuple[int, int]:
    """Scale down if native > long_side; preserve native resolution if smaller."""
    cur = max(h, w)
    if cur <= long_side:
        return h, w
    s = float(long_side) / float(cur)
    return max(16, int(round(h * s))), max(16, int(round(w * s)))


def _repair_internal_nodata_holes(elev: np.ndarray, valid: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Eliminate internal nodata bug holes inside landmasses via smooth inpainting.

    Any `~valid` region that does NOT touch the outer image boundary (e.g. missing
    SRTM tiles or inland voids inside a continent) is smoothly interpolated from
    its surrounding valid terrain and marked valid — so DEM nodata bugs NEVER
    appear inside the map! Outer ocean/background borders remain `valid=False`.
    """
    if valid.all() or not valid.any():
        return elev, valid

    inv = (~valid).astype(np.uint8)
    n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    if n_lbl <= 1:
        return elev, valid

    border_lbls = (
        set(np.unique(labels[0, :]).tolist())
        | set(np.unique(labels[-1, :]).tolist())
        | set(np.unique(labels[:, 0]).tolist())
        | set(np.unique(labels[:, -1]).tolist())
    )
    hole_mask = np.zeros(valid.shape, dtype=np.uint8)
    has_holes = False
    for lbl in range(1, n_lbl):
        if lbl not in border_lbls:
            hole_mask[labels == lbl] = 255
            has_holes = True

    if not has_holes:
        return elev, valid

    # Fast float32 Telea inpainting fills every internal DEM void seamlessly
    repaired = cv2.inpaint(elev.astype(np.float32), hole_mask, 5, cv2.INPAINT_TELEA)
    new_valid = valid | (hole_mask > 0)
    return np.ascontiguousarray(repaired, np.float32), np.ascontiguousarray(new_valid, bool)


_FrameState = Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[SpatialReference]]


def _crop_frame(state: _FrameState, window: Tuple[int, int, int, int]) -> _FrameState:
    elev, valid, source_valid, reference = state
    y0, x0, height, width = window
    slices = np.s_[y0:y0 + height, x0:x0 + width]
    cropped_ref = crop_reference(reference, y0, x0, height, width) if reference else None
    return tuple(np.ascontiguousarray(item[slices]) for item in (elev, valid, source_valid)) + (cropped_ref,)


def _trim_outer_nodata(state: _FrameState) -> _FrameState:
    """Crop away arbitrary empty outer nodata borders baked into the source GeoTIFF."""
    elev, valid, _, _ = state
    if valid.all() or not valid.any():
        return state
    ys, xs = np.where(valid)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    if (y1 - y0) >= 8 and (x1 - x0) >= 8:
        return _crop_frame(state, (y0, x0, y1 - y0, x1 - x0))
    return state


def _pad_frame(state: _FrameState, edges: Tuple[int, int, int, int]) -> _FrameState:
    elev, valid, source_valid, reference = state
    top, left, bottom, right = edges
    pads = ((top, bottom), (left, right))
    h, w = elev.shape
    new_ref = pad_reference(reference, top, left, w + left + right, h + top + bottom) if reference else None
    return (
        np.ascontiguousarray(np.pad(elev, pads, constant_values=np.float32(0.0)), np.float32),
        np.ascontiguousarray(np.pad(valid, pads, constant_values=False), bool),
        np.ascontiguousarray(np.pad(source_valid, pads, constant_values=False), bool),
        new_ref,
    )


def _resize_frame(state: _FrameState, width: int, height: int) -> _FrameState:
    elev, valid, source_valid, reference = state
    valid_f = valid.astype(np.float32)
    num = cv2.resize(elev * valid_f, (width, height), interpolation=cv2.INTER_AREA)
    den = cv2.resize(valid_f, (width, height), interpolation=cv2.INTER_AREA)
    source_ratio = cv2.resize(source_valid.astype(np.float32), (width, height), interpolation=cv2.INTER_AREA)
    new_valid = den >= np.float32(0.5)
    new_source = source_ratio >= np.float32(1.0 - 1e-6)
    new_elev = np.where(new_valid, num / np.maximum(den, np.float32(1e-4)), np.float32(0.0))
    new_ref = resize_reference(reference, width, height) if reference else None
    return (np.ascontiguousarray(new_elev, np.float32), np.ascontiguousarray(new_valid),
            np.ascontiguousarray(new_source), new_ref)


def _apply_framing(
    state: _FrameState,
    long_side: int,
    aspect_ratio: str = "free",
    padding: float = 0.0,
) -> Tuple[_FrameState, float]:
    """Center the terrain on a user-sized floor/ocean matching aspect_ratio & padding (0..120%)."""
    elev, _, _, _ = state
    h, w = elev.shape
    target_ar = ASPECT_RATIOS.get(aspect_ratio)
    pad_frac = max(0.0, min(1.20, float(padding)))

    # 1) Add user-controlled ocean/floor expansion around the trimmed DEM
    if pad_frac > 1e-4:
        pm = max(1, int(round(max(h, w) * pad_frac * 0.5)))
        state = _pad_frame(state, (pm, pm, pm, pm))
        elev = state[0]
        h, w = elev.shape

    # 2) Pad width or height symmetrically with floor (valid=False, elev=0) to match exact aspect ratio
    if target_ar is not None:
        cur_ar = w / float(h)
        if cur_ar < target_ar - 1e-3:
            new_w = int(round(h * target_ar))
            extra = max(0, new_w - w)
            pl = extra // 2
            pr = extra - pl
            state = _pad_frame(state, (0, pl, 0, pr))
        elif cur_ar > target_ar + 1e-3:
            new_h = int(round(w / target_ar))
            extra = max(0, new_h - h)
            pt = extra // 2
            pb = extra - pt
            state = _pad_frame(state, (pt, 0, pb, 0))
        h, w = state[0].shape

    # 3) Rescale cleanly so final canvas matches long_side without floor bleeding into land
    cur_long = max(h, w)
    scale = 1.0
    if cur_long > long_side:
        scale = float(long_side) / float(cur_long)
        nh = max(16, int(round(h * scale)))
        nw = max(16, int(round(w * scale)))
        state = _resize_frame(state, nw, nh)

    return state, scale


def _pad_shadow_margin(state: _FrameState) -> Tuple[_FrameState, Tuple[int, int, int, int]]:
    elev, valid, source_valid, reference = state
    h, w = elev.shape
    m = max(6, int(round(MARGIN_FRAC * max(h, w))))
    e_pad = np.ascontiguousarray(np.pad(elev, ((m, m), (m, m)), mode="edge"), dtype=np.float32)
    v_pad = np.ascontiguousarray(np.pad(valid, ((m, m), (m, m)), mode="edge"), dtype=bool)
    s_pad = np.ascontiguousarray(np.pad(source_valid, ((m, m), (m, m)), constant_values=False), dtype=bool)
    ref_pad = pad_reference(reference, m, m, w + 2 * m, h + 2 * m) if reference else None
    return (e_pad, v_pad, s_pad, ref_pad), (m, m + h, m, m + w)


def load_file_dem(
    cfg: DemConfig,
    long_side: int,
    aspect_ratio: str = "free",
    padding: float = 0.0,
) -> DemGrid:
    """Load and frame a local GeoTIFF or PNG heightmap."""
    if not cfg.path:
        raise ValueError("dem.path é obrigatório quando dem.source='file'")
    path = Path(cfg.path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Arquivo DEM não encontrado: {path}")
    reader = _read_geotiff if path.suffix.lower() in (".tif", ".tiff") else _read_png_dem
    return _finish_file_dem(reader(path, cfg, long_side), path, long_side, aspect_ratio, padding)


def _read_geotiff(path, cfg, long_side):
    import rasterio

    with rasterio.open(path) as src:
        height, width = _fit_dims(src.height, src.width, long_side)
        raw, valid = _read_geotiff_band(src, cfg, height, width)
        scale = cfg.scale if cfg.scale != 1.0 else (float(src.scales[0]) if src.scales and src.scales[0] else 1.0)
        offset = cfg.offset if cfg.offset != 0.0 else (float(src.offsets[0]) if src.offsets and src.offsets[0] else 0.0)
        elev = np.where(valid, raw * np.float32(scale) + np.float32(offset), np.float32(0.0)).astype(np.float32)
        reference, mpp, ay, lat = _geotiff_metadata(src, cfg, width, height)
    return elev, valid, valid.copy(), reference, mpp, 1.0, ay, lat


def _read_geotiff_band(src, cfg, height, width):
    import rasterio
    from rasterio.enums import Resampling

    resampling = Resampling.bilinear if (height < src.height or width < src.width) else Resampling.nearest
    if src.count >= 3:
        bands = src.read((1, 2, 3), out_shape=(3, height, width),
                         resampling=resampling, masked=True)
        masks = np.ma.getmaskarray(bands)
        rgb = np.ma.filled(bands, 0.0).astype(np.float32)
        raw = (
            np.float32(0.299) * rgb[0]
            + np.float32(0.587) * rgb[1]
            + np.float32(0.114) * rgb[2]
        )
        valid = ~masks.any(axis=0)
        if cfg.nodata is not None and math.isfinite(cfg.nodata):
            valid &= ~np.isclose(raw, np.float32(cfg.nodata), rtol=0.0, atol=1e-4)
        valid &= np.isfinite(raw)
        return raw, valid

    masked = src.read(1, out_shape=(height, width), resampling=resampling, masked=True)
    valid = ~np.ma.getmaskarray(masked)
    raw = np.ma.filled(masked, 0.0).astype(np.float32)
    if cfg.nodata is not None and math.isfinite(cfg.nodata):
        valid &= ~np.isclose(raw, np.float32(cfg.nodata), rtol=0.0, atol=1e-4)
    valid &= np.isfinite(raw)
    return raw, valid


def _geotiff_metadata(src, cfg, width, height):
    rx = math.hypot(float(src.transform.a), float(src.transform.d)) * (src.width / float(width))
    ry = math.hypot(float(src.transform.b), float(src.transform.e)) * (src.height / float(height))
    reference = _geotiff_reference(src, width, height)
    lat, mpp_x, mpp_y = _geotiff_resolution(src, cfg, rx, ry)
    mpp = float(cfg.mpp) if cfg.mpp is not None else mpp_x
    return reference, mpp, float(mpp_y / max(mpp_x, 1e-6)), lat


def _geotiff_reference(src, width, height):
    if not src.crs or src.transform == Affine.identity():
        return None
    try:
        original = SpatialReference(src.crs.to_string(), src.transform, src.width, src.height)
        return resize_reference(original, width, height)
    except ValueError:
        return None


def _geotiff_resolution(src, cfg, rx, ry):
    lat = cfg.lat
    if src.crs and src.crs.is_geographic:
        lat = 0.5 * (src.bounds.bottom + src.bounds.top)
        cos_lat = max(math.cos(math.radians(lat)), 0.1)
        return lat, rx * 111320.0 * cos_lat, ry * 111320.0
    return lat, max(rx, 1e-3), max(ry, 1e-3)


def _read_png_dem(path, cfg, long_side):
    with Image.open(path) as image:
        raw = np.asarray(image, dtype=np.float32)
    if raw.ndim == 3:
        raw = raw[:, :, 0]
    height, width = _fit_dims(raw.shape[0], raw.shape[1], long_side)
    if (height, width) != raw.shape:
        raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
    valid = np.isfinite(raw)
    if cfg.nodata is not None:
        valid &= ~np.isclose(raw, np.float32(cfg.nodata), rtol=0.0, atol=1e-4)
    elev = np.where(valid, raw * np.float32(cfg.scale) + np.float32(cfg.offset), np.float32(0.0)).astype(np.float32)
    mpp = float(cfg.mpp) if cfg.mpp is not None else 30.0
    return elev, valid, valid.copy(), None, mpp, 1.0, 1.0, cfg.lat


def _finish_file_dem(loaded, path, long_side, aspect_ratio, padding):
    elev, valid, source_valid, reference, mpp, ax, ay, lat = loaded
    elev, valid = _repair_internal_nodata_holes(elev, valid)
    state = _trim_outer_nodata((elev, valid, source_valid, reference))
    state, frame_scale = _apply_framing(state, long_side, aspect_ratio, padding)
    state, core = _pad_shadow_margin(state)
    elev, valid, source_valid, reference = state
    return DemGrid(elev=elev, valid=valid, core=core, mpp=mpp / max(frame_scale, 1e-6),
                   ax=ax, ay=ay, lat=lat, source=f"file:{path.name}",
                   spatial_ref=reference, source_valid=source_valid)


def load_dem(
    cfg: DemConfig,
    long_side: int,
    aspect_ratio: str = "free",
    padding: float = 0.0,
) -> DemGrid:
    """Unified entry point to load Demo, Terrarium, or Local File DEM with optional framing."""
    if cfg.source == "demo":
        base = generate_demo_dem(long_side)
        if aspect_ratio == "free" and padding <= 1e-4:
            return base
        r0, r1, c0, c1 = base.core
        state = (base.elev[r0:r1, c0:c1], base.valid[r0:r1, c0:c1], base.source_valid[r0:r1, c0:c1], None)
        state, sc = _apply_framing(state, long_side, aspect_ratio, padding)
        state, core = _pad_shadow_margin(state)
        ep, vp, source_valid, spatial_ref = state
        return DemGrid(ep, vp, core, base.mpp / max(sc, 1e-6), base.ax, base.ay, base.lat,
                       base.source, spatial_ref, source_valid)
    if cfg.source == "terrarium":
        if cfg.bbox is None:
            raise ValueError("bbox é obrigatório para fonte Terrarium")
        base = load_terrarium_dem(cfg.bbox, long_side)
        if aspect_ratio == "free" and padding <= 1e-4:
            return base
        r0, r1, c0, c1 = base.core
        reference = crop_reference(base.spatial_ref, r0, c0, r1 - r0, c1 - c0) if base.spatial_ref else None
        state = (base.elev[r0:r1, c0:c1], base.valid[r0:r1, c0:c1], base.source_valid[r0:r1, c0:c1], reference)
        state, sc = _apply_framing(state, long_side, aspect_ratio, padding)
        state, core = _pad_shadow_margin(state)
        ep, vp, source_valid, spatial_ref = state
        return DemGrid(ep, vp, core, base.mpp / max(sc, 1e-6), base.ax, base.ay, base.lat,
                       base.source, spatial_ref, source_valid)
    return load_file_dem(cfg, long_side, aspect_ratio=aspect_ratio, padding=padding)


def load_overlay_rgb(path: str, target_hw: Tuple[int, int]) -> Tuple[np.ndarray, np.ndarray]:
    """Load and resize an aligned map/image overlay to (H, W, 3) sRGB float32 + (H, W) alpha."""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Imagem overlay não encontrada: {p}")
    th, tw = int(target_hw[0]), int(target_hw[1])
    with Image.open(p) as im:
        rgba = im.convert("RGBA")
        if rgba.size != (tw, th):
            rgba = rgba.resize((tw, th), Image.LANCZOS)
        arr = np.asarray(rgba, dtype=np.float32) / np.float32(255.0)
    return np.ascontiguousarray(arr[:, :, :3]), np.ascontiguousarray(arr[:, :, 3])
