"""Scene lighting, georeferenced overlays and map output."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
from rasterio.warp import transform

from .cartography import composite_rgba_overlay, make_cartographic_overlay
from .clouds import apply_clouds
from .layer_render import clip_grid, compose_layers, legacy_outline
from .solar import SolarPosition, solar_position
from .spatial import crop_reference


def resolve_solar_light(spec, spatial_ref):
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


def overlay(spec, grid, reference):
    config = spec.cartography
    base = None
    if any((config.contours_enabled, config.scale_bar_enabled, config.north_arrow_enabled,
            config.grid_enabled)):
        if reference is None:
            raise ValueError("Elementos cartográficos requerem um DEM com CRS e transformação válidos")
        r0, r1, c0, c1 = grid.core
        base = make_cartographic_overlay(grid.elev[r0:r1, c0:c1], grid.valid[r0:r1, c0:c1],
                                         reference, config)
    return compose_layers(spec.layers, reference, base)


def write_geotiff(path, pixels, reference, valid, overlay):
    if reference is None:
        raise ValueError("GeoTIFF requer um DEM com CRS e transformação válidos")
    import rasterio
    from rasterio.enums import ColorInterp

    has_alpha = pixels.shape[2] == 4
    if overlay is not None:
        pixels = composite_rgba_overlay(pixels, overlay)
    rgb = np.ascontiguousarray(pixels[:, :, 2::-1])
    channels = rgb if not has_alpha else np.concatenate((rgb, pixels[:, :, 3:4]), axis=2)
    profile = dict(driver="GTiff", width=pixels.shape[1], height=pixels.shape[0],
                   count=channels.shape[2], dtype=channels.dtype, crs=reference.crs,
                   transform=reference.transform, compress="deflate", photometric="RGB")
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True):
        with rasterio.open(path, "w", **profile) as dataset:
            dataset.write(np.moveaxis(channels, 2, 0))
            dataset.write_mask(valid.astype(np.uint8) * np.uint8(255))
            dataset.colorinterp = ((ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
                                   if has_alpha else
                                   (ColorInterp.red, ColorInterp.green, ColorInterp.blue))
    return Path(path)
