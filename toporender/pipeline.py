"""Multi-stage relief rendering pipeline with thread-safe LRU stage caching."""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np
from rasterio.warp import transform

from .clouds import apply_clouds
from .cartography import composite_rgba_overlay, make_cartographic_overlay
from .config import RenderSpec, hash_payload
from .dem import DemGrid, generate_demo_dem, load_dem, load_overlay_rgb
from .lighting import (
    blur_shadows,
    compute_direct_irradiance,
    compute_normals,
    prepare_heightfield,
    solve_bounce_gi,
    solve_micro_ao,
    solve_sky_gtao,
    solve_sun_visibility,
    warmup_lighting,
)
from .memory import Cache, budgets
from .shade import (ImageEncodingOptions, ShadeTerrainInput, encode_image, save_image,
                    shade_terrain, tonemap_to_bgra, warmup_shader)
from .spatial import SpatialReference, crop_reference
from .solar import SolarPosition, solar_position
from .vectors import vector_mask, vector_outline

# Quality presets -> (sun_slices, sky_pairs, bounce_pairs, sky_div)
_QUALITY_MAP: Dict[str, Tuple[int, int, int, int]] = {
    "fast":  (1, 4, 2, 2),
    "high":  (3, 6, 4, 2),
    "ultra": (5, 10, 6, 1),
}


def resolve_solar_light(spec: RenderSpec, spatial_ref: Optional[SpatialReference]):
    """Return effective solar lighting without mutating stored manual controls."""
    if not spec.solar.enabled:
        return spec.light, None, None
    location = spec.solar.latitude, spec.solar.longitude
    if location[0] is None:
        if spatial_ref is None:
            raise ValueError("DEM sem CRS: informe latitude e longitude para calcular o Sol")
        x, y = spatial_ref.transform @ (spatial_ref.width / 2, spatial_ref.height / 2)
        longitudes, latitudes = transform(spatial_ref.crs, "EPSG:4326", [x], [y])
        location = latitudes[0], longitudes[0]
    local_time = datetime.strptime(
        f"{spec.solar.local_date} {spec.solar.local_time}", "%Y-%m-%d %H:%M"
    )
    position = solar_position(*location, local_time, spec.solar.timezone)
    light = replace(spec.light, azimuth=position.azimuth_deg, elevation=position.elevation_deg)
    if not position.is_above_horizon:
        light = replace(light, sun_intensity=0.0, cast_shadows=False)
    return light, position, location


@dataclass
class RenderResult:
    """Rendered output bytes/path, timings (ms), and terrain diagnostics."""

    image_bytes: Optional[bytes]
    output_path: Optional[Path]
    width: int
    height: int
    exaggeration: float
    timings_ms: Dict[str, float]
    cache_hits: list[str]
    total_ms: float
    georeferenced: bool = False
    elevation_range_m: Optional[Tuple[float, float]] = None
    solar_position: Optional[SolarPosition] = None
    solar_location: Optional[Tuple[float, float]] = None


class RenderEngine:
    """Stateful, reusable rendering engine with multi-stage LRU caches."""

    def __init__(self):
        self.cache = Cache(budgets()[1])
        self.checkpoint = lambda index: None

    def clear_cache(self):
        self.cache.clear()

    @staticmethod
    def warmup() -> None:
        generate_demo_dem(128)
        warmup_lighting()
        warmup_shader()
        # Warm up volumetric cloud kernels on tiny 32x32 array
        from .config import CloudConfig
        z = np.zeros((32, 32), dtype=np.float32)
        hdr = np.ones((32, 32, 3), dtype=np.float32)
        _ = apply_clouds(hdr, z, 30.0, CloudConfig(type="cumulus", paint=((0.5, 0.5, 0.1, 0.8),)), 310.0, 24.0)

    @staticmethod
    def _file_sig(path: Optional[str]) -> Optional[Tuple[str, int, int]]:
        if not path:
            return None
        p = Path(path).expanduser()
        try:
            st = p.stat()
            return (str(p.resolve()), st.st_size, st.st_mtime_ns)
        except OSError:
            return (str(p), 0, 0)

    def render(
        self,
        spec: RenderSpec,
        *,
        save_to: Optional[str | Path] = None,
        fmt: str = "png",
        fast_compress: bool = False,
        use_cache: bool = True,
    ) -> RenderResult:
        run = _Pass(self, spec, use_cache)
        run.terrain()
        run.geometry()
        run.lighting()
        run.shade()
        run.clouds()
        return run.encode(save_to, fmt, fast_compress)

    def render_geotiff(self, spec: RenderSpec, save_to: str | Path) -> RenderResult:
        """Render a GeoTIFF with the source CRS, transform and validity mask."""
        return self.render(spec, save_to=save_to, fmt="geotiff")


class _Pass:
    def __init__(self, engine, spec, use_cache):
        self.engine = engine
        self.spec = spec
        self.use_cache = use_cache
        self.timings = {}
        self.hits = []
        self.start = time.perf_counter()
        self.solar_position = None
        self.solar_location = None

    def terrain(self):
        self.engine.checkpoint(0)
        spec, use_cache = self.spec, self.use_cache
        timings, hits = self.timings, self.hits

        t0 = time.perf_counter()
        dem_key = hash_payload({
            "dem": asdict(spec.dem),
            "sig": self.engine._file_sig(spec.dem.path),
            "long_side": spec.render.long_side,
            "aspect_ratio": spec.floor.aspect_ratio,
            "padding": spec.floor.padding,
        })
        grid: Optional[DemGrid] = self.engine.cache.get(dem_key) if use_cache else None
        if grid is not None:
            hits.append("dem")
        else:
            grid = load_dem(
                spec.dem,
                spec.render.long_side,
                aspect_ratio=spec.floor.aspect_ratio,
                padding=spec.floor.padding,
            )
            if use_cache:
                self.engine.cache.put(dem_key, grid)
        vector_sig = self.engine._file_sig(spec.vector.path)
        if spec.vector.clip:
            grid = self._clip_grid(grid)
        light, self.solar_position, self.solar_location = resolve_solar_light(spec, grid.spatial_ref)
        self.spec = replace(spec, light=light)
        render_key = hash_payload({"dem": dem_key, "vector": vector_sig,
                                   "clip": spec.vector.clip})
        elevations = grid.elev[grid.valid]
        if not elevations.size:
            raise ValueError("O DEM não contém altitudes válidas")
        self.elevation_range_m = (float(np.min(elevations)), float(np.max(elevations)))
        timings["dem"] = round((time.perf_counter() - t0) * 1000.0, 2)
        self.grid, self.dem_key = grid, render_key

    def _clip_grid(self, grid):
        if grid.spatial_ref is None:
            raise ValueError("Recorte vetorial requer um DEM com CRS e transformação válidos")
        mask = vector_mask(self.spec.vector.path, grid.spatial_ref)
        if not (mask & grid.source_valid).any():
            raise ValueError("O polígono não tem interseção com o terreno")
        mask &= grid.valid
        source_valid = grid.source_valid.copy()
        source_valid &= mask
        return replace(grid, valid=mask, source_valid=source_valid)

    def geometry(self):
        self.engine.checkpoint(1)
        spec, use_cache = self.spec, self.use_cache
        timings, hits = self.timings, self.hits
        grid, dem_key = self.grid, self.dem_key
        _, sky_pairs, _, sky_div = _QUALITY_MAP[spec.render.quality]
        t0 = time.perf_counter()
        geom_key = hash_payload({
            "dem": dem_key,
            "terrain": asdict(spec.terrain),
            "sea_level_m": round(spec.floor.sea_level_m, 2),
            "sky_pairs": sky_pairs,
            "sky_div": sky_div,
        })
        geom = self.engine.cache.get(geom_key) if use_cache else None
        if geom is not None:
            hits.append("geometry")
        else:
            z_px, water, exag = prepare_heightfield(
                grid.elev, grid.valid, grid.core, grid.mpp, spec.terrain,
                sea_level_m=spec.floor.sea_level_m,
            )
            zT = np.ascontiguousarray(z_px.T)
            normals = compute_normals(z_px, grid.ax, grid.ay, detail=spec.terrain.detail)
            micro_ao = solve_micro_ao(z_px)
            sky_gtao, z_lo, nrm_lo = solve_sky_gtao(
                z_px, grid.ax, grid.ay, n_pairs=sky_pairs, scale_div=sky_div
            )
            geom = {
                "z_px": z_px,
                "zT": zT,
                "water": water,
                "exaggeration": exag,
                "normals": normals,
                "micro_ao": micro_ao,
                "sky_gtao": sky_gtao,
                "z_lo": z_lo,
                "nrm_lo": nrm_lo,
            }
            if use_cache:
                self.engine.cache.put(geom_key, geom)
        timings["geometry"] = round((time.perf_counter() - t0) * 1000.0, 2)
        self.geom, self.geom_key = geom, geom_key

    def lighting(self):
        self.engine.checkpoint(2)
        spec, use_cache = self.spec, self.use_cache
        timings, hits = self.timings, self.hits
        geom, geom_key, grid = self.geom, self.geom_key, self.grid
        r0, r1, c0, c1 = grid.core
        sun_slices, _, bounce_pairs, _ = _QUALITY_MAP[spec.render.quality]
        t0 = time.perf_counter()
        sun_key = hash_payload({
            "geom": geom_key,
            "az": round(spec.light.azimuth, 3),
            "el": round(spec.light.elevation, 3),
            "cast_shadows": bool(spec.light.cast_shadows),
            "shadow_blur": round(spec.light.shadow_blur, 2),
            "angle": round(spec.light.sun_angle, 3),
            "sun_slices": sun_slices,
            "bounce_pairs": bounce_pairs,
            "has_bounce": spec.light.bounce_intensity > 0.0,
        })
        sun_data = self.engine.cache.get(sun_key) if use_cache else None
        if sun_data is not None:
            hits.append("lighting")
        else:
            sun_vis, bounce = self._light_arrays(grid, geom, sun_slices, bounce_pairs)

            sun_data = {
                "sun_vis_core": np.ascontiguousarray(sun_vis[r0:r1, c0:c1]),
                "bounce_core": np.ascontiguousarray(bounce[r0:r1, c0:c1]),
            }
            if use_cache:
                self.engine.cache.put(sun_key, sun_data)
        timings["lighting"] = round((time.perf_counter() - t0) * 1000.0, 2)
        self.sun_data, self.sun_key = sun_data, sun_key

    def shade(self):
        self.engine.checkpoint(3)
        spec, use_cache = self.spec, self.use_cache
        shade_floor = spec.floor
        if self.solar_position and not self.solar_position.is_above_horizon:
            shade_floor = replace(shade_floor, sun_glint=0.0)
        timings, hits = self.timings, self.hits
        geom, grid = self.geom, self.grid
        sun_key, sun_data = self.sun_key, self.sun_data
        r0, r1, c0, c1 = grid.core
        core_h, core_w = grid.core_shape
        t0 = time.perf_counter()
        ov_sig = self.engine._file_sig(spec.style.overlay_path)
        hdr_key = hash_payload({
            "sun": sun_key,
            "light": asdict(spec.light),
            "style": asdict(spec.style),
            "floor": asdict(shade_floor),
            "ov_sig": ov_sig,
        })
        hdr_entry = self.engine.cache.get(hdr_key) if use_cache else None
        if hdr_entry is not None:
            base_hdr, is_sea_mask = hdr_entry
            hits.append("shade")
        else:
            ov_rgb, ov_alpha = self._overlay(ov_sig, (core_h, core_w))

            base_hdr, is_sea_mask = shade_terrain(ShadeTerrainInput(
                elev=grid.elev[r0:r1, c0:c1],
                normals=geom["normals"][r0:r1, c0:c1],
                sun_visibility=sun_data["sun_vis_core"],
                sky=geom["sky_gtao"][r0:r1, c0:c1],
                bounce=sun_data["bounce_core"],
                micro_ao=geom["micro_ao"][r0:r1, c0:c1],
                water=geom["water"][r0:r1, c0:c1],
                valid=grid.valid[r0:r1, c0:c1],
                latitude=grid.lat,
                light=spec.light,
                style=spec.style,
                floor=shade_floor,
                overlay_rgb=ov_rgb,
                overlay_alpha=ov_alpha,
            ))
            if use_cache:
                self.engine.cache.put(hdr_key, (base_hdr, is_sea_mask))
        timings["shade"] = round((time.perf_counter() - t0) * 1000.0, 2)
        self.base_hdr, self.is_sea_mask = base_hdr, is_sea_mask
        self.exag = geom["exaggeration"]
        del self.geom, self.sun_data

    def clouds(self):
        self.engine.checkpoint(4)
        spec, timings = self.spec, self.timings
        grid, base_hdr, is_sea_mask = self.grid, self.base_hdr, self.is_sea_mask
        r0, r1, c0, c1 = grid.core
        t0 = time.perf_counter()
        cloud_alpha: Optional[np.ndarray] = None
        if spec.clouds.type != "none" or spec.clouds.paint:
            cloud_config = spec.clouds
            if self.solar_position and not self.solar_position.is_above_horizon:
                cloud_config = replace(cloud_config, shadow=0.0)
            final_hdr, cloud_alpha = apply_clouds(
                base_hdr,
                grid.elev[r0:r1, c0:c1],
                grid.mpp,
                cloud_config,
                spec.light.azimuth,
                spec.light.elevation,
                land_mask=(~is_sea_mask),
            )
        else:
            final_hdr = base_hdr
        timings["clouds"] = round((time.perf_counter() - t0) * 1000.0, 2)
        self.final_hdr, self.cloud_alpha = final_hdr, cloud_alpha
        self.shape = grid.core_shape
        self.spatial_ref = crop_reference(grid.spatial_ref, r0, c0, *grid.core_shape) if grid.spatial_ref else None
        self.source_valid = np.ascontiguousarray(grid.source_valid[r0:r1, c0:c1])
        self.vector_outline = self._vector_outline(grid, r0, c0, r1, c1)
        self.cartography_overlay = self._cartography_overlay(grid, r0, c0, r1, c1)
        del self.grid, self.base_hdr

    def _vector_outline(self, grid, r0, c0, r1, c1):
        if not self.spec.vector.enabled:
            return None
        if grid.spatial_ref is None:
            raise ValueError("Contorno vetorial requer um DEM com CRS e transformação válidos")
        reference = crop_reference(grid.spatial_ref, r0, c0, r1 - r0, c1 - c0)
        vector_mask(self.spec.vector.path, reference)
        return vector_outline(self.spec.vector.path, reference)

    def _cartography_overlay(self, grid, r0, c0, r1, c1):
        config = self.spec.cartography
        if not any((config.contours_enabled, config.scale_bar_enabled, config.north_arrow_enabled,
                    config.grid_enabled)):
            return None
        if self.spatial_ref is None:
            raise ValueError("Elementos cartográficos requerem um DEM com CRS e transformação válidos")
        return make_cartographic_overlay(grid.elev[r0:r1, c0:c1], grid.valid[r0:r1, c0:c1],
                                         self.spatial_ref, config)

    def _write_geotiff(self, path, hdr, alpha, overlay):
        if self.spatial_ref is None:
            raise ValueError("GeoTIFF requer um DEM com CRS e transformação válidos")
        import rasterio
        from rasterio.enums import ColorInterp

        pixels = tonemap_to_bgra(hdr, self.spec.style.tonemap, self.spec.render.bit_depth, alpha)
        if overlay is not None:
            pixels = composite_rgba_overlay(pixels, overlay)
        rgb = np.ascontiguousarray(pixels[:, :, 2::-1])
        channels = rgb if alpha is None else np.concatenate((rgb, pixels[:, :, 3:4]), axis=2)
        profile = dict(driver="GTiff", width=self.shape[1], height=self.shape[0],
                       count=channels.shape[2], dtype=channels.dtype, crs=self.spatial_ref.crs,
                       transform=self.spatial_ref.transform, compress="deflate", photometric="RGB")
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True):
            with rasterio.open(path, "w", **profile) as dataset:
                dataset.write(np.moveaxis(channels, 2, 0))
                dataset.write_mask(self.source_valid.astype(np.uint8) * np.uint8(255))
                dataset.colorinterp = ((ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
                                       if alpha is not None else
                                       (ColorInterp.red, ColorInterp.green, ColorInterp.blue))
        return Path(path)

    def encode(self, save_to, fmt, fast_compress):
        self.engine.checkpoint(5)
        spec = self.spec
        timings, hits = self.timings, self.hits
        core_h, core_w = self.shape
        final_hdr, cloud_alpha = self.final_hdr, self.cloud_alpha
        if self.vector_outline is not None:
            final_hdr = final_hdr.copy()
            final_hdr[self.vector_outline] = (0.96, 0.28, 0.01)
        is_sea_mask = self.is_sea_mask
        t_start = self.start
        t0 = time.perf_counter()
        alpha_out: Optional[np.ndarray] = None
        if spec.floor.mode == "transparent":
            alpha_out = (~is_sea_mask).astype(np.float32)
            if cloud_alpha is not None:
                alpha_out = np.clip(alpha_out + cloud_alpha * (1.0 - alpha_out), 0.0, 1.0)

        out_path: Optional[Path] = None
        img_bytes: Optional[bytes] = None
        if save_to is not None:
            if fmt == "geotiff":
                out_path = self._write_geotiff(save_to, final_hdr, alpha_out, self.cartography_overlay)
            else:
                out_path = save_image(save_to, final_hdr, ImageEncodingOptions(
                    tonemap=spec.style.tonemap, bit_depth=spec.render.bit_depth,
                    dpi=spec.render.dpi, alpha=alpha_out, overlay_rgba=self.cartography_overlay))
        else:
            eff_fmt = "png" if alpha_out is not None else fmt
            img_bytes = encode_image(final_hdr, ImageEncodingOptions(
                tonemap=spec.style.tonemap, bit_depth=spec.render.bit_depth,
                dpi=spec.render.dpi, fmt=eff_fmt, fast_compress=fast_compress,
                alpha=alpha_out, overlay_rgba=self.cartography_overlay))
        timings["encode"] = round((time.perf_counter() - t0) * 1000.0, 2)

        total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        return RenderResult(
            image_bytes=img_bytes,
            output_path=out_path,
            width=core_w,
            height=core_h,
            exaggeration=round(float(self.exag), 2),
            timings_ms=timings,
            cache_hits=hits,
            total_ms=total_ms,
            georeferenced=self.spatial_ref is not None,
            elevation_range_m=self.elevation_range_m,
            solar_position=self.solar_position,
            solar_location=self.solar_location,
        )


    def _light_arrays(self, grid, geom, sun_slices, bounce_pairs):
        spec = self.spec
        if spec.light.cast_shadows:
            sun_vis = solve_sun_visibility(
                geom["z_px"],
                geom["zT"],
                spec.light.azimuth,
                spec.light.elevation,
                sun_angle=spec.light.sun_angle,
                ax=grid.ax,
                ay=grid.ay,
                slices=sun_slices,
            )
            if spec.light.shadow_blur > 0.05:
                sun_vis = blur_shadows(sun_vis, spec.light.shadow_blur)
        else:
            sun_vis = np.ones(geom["z_px"].shape, dtype=np.float32)
        if spec.light.bounce_intensity > 0.0:
            az_r = math.radians(spec.light.azimuth)
            el_r = math.radians(spec.light.elevation)
            lx = np.float32(math.sin(az_r) * math.cos(el_r))
            ly = np.float32(math.cos(az_r) * math.cos(el_r))
            lz = np.float32(math.sin(el_r))
            direct = compute_direct_irradiance(geom["normals"], sun_vis, lx, ly, lz)
            bounce = solve_bounce_gi(
                geom["z_lo"],
                geom["nrm_lo"],
                direct,
                geom["z_px"].shape,
                ax=grid.ax,
                ay=grid.ay,
                n_pairs=bounce_pairs,
            )
        else:
            bounce = np.zeros(geom["z_px"].shape, dtype=np.float32)
        return sun_vis, bounce

    def _overlay(self, ov_sig, shape):
        spec, use_cache = self.spec, self.use_cache
        core_h, core_w = shape
        ov_rgb = None
        ov_alpha = None
        if spec.style.overlay_path and spec.style.overlay_opacity > 0.0:
            ov_key = hash_payload({"sig": ov_sig, "hw": (core_h, core_w)})
            ov_cached = self.engine.cache.get(ov_key) if use_cache else None
            if ov_cached is None:
                ov_cached = load_overlay_rgb(spec.style.overlay_path, (core_h, core_w))
                if use_cache:
                    self.engine.cache.put(ov_key, ov_cached)
            ov_rgb, ov_alpha = ov_cached
        return ov_rgb, ov_alpha


_DEFAULT_ENGINE = RenderEngine()


def render(
    spec: RenderSpec,
    *,
    save_to: Optional[str | Path] = None,
    fmt: str = "png",
    fast_compress: bool = False,
    use_cache: bool = True,
) -> RenderResult:
    """Module-level convenience wrapper using the shared RenderEngine."""
    return _DEFAULT_ENGINE.render(
        spec,
        save_to=save_to,
        fmt=fmt,
        fast_compress=fast_compress,
        use_cache=use_cache,
    )
