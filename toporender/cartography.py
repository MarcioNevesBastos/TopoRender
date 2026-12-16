"""Terrain-space cartographic overlays for the final raster grid."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from rasterio.crs import CRS
from rasterio.warp import transform

from .config import CartographyConfig, parse_hex_rgb
from .spatial import SpatialReference

_MAX_CONTOURS = 128
_MAX_GRID_LINES = 256
_WGS84_A = 6378137.0
_WGS84_E2 = 0.00669437999014


@dataclass(frozen=True)
class _GridGeometry:
    target: CRS
    columns: tuple
    rows: tuple
    bounds: tuple


@dataclass(frozen=True)
class _LineStyle:
    color: tuple
    width: int


@dataclass(frozen=True)
class _LabelContext:
    font: ImageFont.ImageFont
    color: tuple
    horizontal: bool
    shape: tuple
    margin: int


def make_cartographic_overlay(
    elevation: np.ndarray,
    valid: np.ndarray,
    reference: SpatialReference,
    config: CartographyConfig,
) -> np.ndarray:
    """Create an RGBA cartographic layer aligned with the referenced DEM."""
    elevation = np.asarray(elevation, dtype=np.float32)
    valid = np.asarray(valid, dtype=bool) & np.isfinite(elevation)
    if elevation.ndim != 2 or valid.shape != elevation.shape:
        raise ValueError("Matriz cartográfica inválida")
    if (reference.height, reference.width) != elevation.shape:
        raise ValueError("A referência espacial não corresponde ao terreno")
    overlay = np.zeros((*elevation.shape, 4), dtype=np.uint8)
    if config.contours_enabled:
        _draw_contours(overlay, elevation, valid, config)
    if config.grid_enabled:
        _draw_grid(overlay, reference, config)
    if config.scale_bar_enabled:
        _draw_scale_bar(overlay, reference, config.scale_anchor, _rgba(config.line_color), config.labels_enabled)
    if config.north_arrow_enabled:
        _draw_north_arrow(overlay, reference, config.north_anchor, _rgba(config.line_color))
    return overlay


def _rgba(color: str) -> tuple[int, int, int, int]:
    rgb = tuple(round(channel * 255) for channel in parse_hex_rgb(color))
    return (*rgb, 255)


def _draw_contours(overlay, elevation, valid, config):
    samples = elevation[valid]
    if samples.size < 2:
        return
    low, high = float(samples.min()), float(samples.max())
    first = math.floor(low / config.contour_interval_m) + 1
    last = math.ceil(high / config.contour_interval_m) - 1
    if last - first + 1 > _MAX_CONTOURS:
        raise ValueError("O intervalo gera curvas de nível demais")
    _validate_contour_spacing(elevation, valid, config.contour_interval_m, config.line_width)
    thickness = max(1, round(config.line_width))
    for index in range(first, last + 1):
        binary = np.ascontiguousarray((elevation >= index * config.contour_interval_m) & valid, dtype=np.uint8)
        contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(overlay, contours, -1, _rgba(config.line_color), thickness, cv2.LINE_AA)
    overlay[~valid] = 0


def _grid_extent(reference, target_crs):
    transform_ref = reference.transform
    corners = [transform_ref @ point for point in (
        (0, 0), (reference.width, 0), (reference.width, reference.height), (0, reference.height))]
    x_values, y_values = transform(reference.crs, target_crs,
                                   [point[0] for point in corners], [point[1] for point in corners])
    return min(x_values), min(y_values), max(x_values), max(y_values)


def _grid_values(low, high, interval):
    first = math.ceil(low / interval)
    last = math.floor(high / interval)
    count = last - first + 1
    if count < 0:
        return ()
    if count > _MAX_GRID_LINES:
        raise ValueError("O intervalo gera linhas de grade demais")
    return tuple(index * interval for index in range(first, last + 1))


def _validate_contour_spacing(elevation, valid, interval, line_width):
    steps = []
    for axis in (0, 1):
        before = [slice(None), slice(None)]
        after = [slice(None), slice(None)]
        before[axis], after[axis] = slice(None, -1), slice(1, None)
        pairs = valid[tuple(before)] & valid[tuple(after)]
        delta = np.abs(elevation[tuple(before)] - elevation[tuple(after)])
        steps.append(float(delta[pairs].max(initial=0.0)))
    steepest_step = max(steps)
    minimum_pixels = max(4, round(line_width) * 2 + 2)
    if steepest_step and interval / steepest_step < minimum_pixels:
        raise ValueError("As curvas ficariam próximas demais; aumente o intervalo")


def _validate_grid_spacing(reference, target, interval, line_width):
    center = (reference.width / 2, reference.height / 2)
    world = [reference.transform @ point for point in
             (center, (center[0] + 1, center[1]), (center[0], center[1] + 1))]
    xs, ys = transform(reference.crs, target, [point[0] for point in world],
                       [point[1] for point in world])
    resolutions = [math.hypot(xs[index] - xs[0], ys[index] - ys[0]) for index in (1, 2)]
    pixels = interval / max(resolutions)
    if pixels < max(4, round(line_width) * 2 + 2):
        raise ValueError("A grade ficaria próxima demais; aumente o intervalo")


def _draw_grid(overlay, reference, config):
    target = CRS.from_user_input(config.grid_crs)
    xmin, ymin, xmax, ymax = _grid_extent(reference, target)
    columns = _grid_values(xmin, xmax, config.grid_interval)
    rows = _grid_values(ymin, ymax, config.grid_interval)
    _validate_grid_spacing(reference, target, config.grid_interval, config.line_width)
    style = _LineStyle(_rgba(config.line_color), max(1, round(config.line_width)))
    for value in columns:
        points = [(value, y) for y in np.linspace(ymin, ymax, 65)]
        _draw_world_line(overlay, reference, target, points, style)
    for value in rows:
        points = [(x, value) for x in np.linspace(xmin, xmax, 65)]
        _draw_world_line(overlay, reference, target, points, style)
    if config.labels_enabled:
        grid = _GridGeometry(target, columns, rows, (xmin, ymin, xmax, ymax))
        _draw_grid_labels(overlay, reference, config, grid)


def _draw_world_line(overlay, reference, source_crs, points, style):
    xs, ys = transform(source_crs, reference.crs,
                       [point[0] for point in points], [point[1] for point in points])
    inverse = ~reference.transform
    pixels = [tuple(round(value) for value in inverse @ point) for point in zip(xs, ys)]
    cv2.polylines(overlay, [np.asarray(pixels, np.int32)], False,
                  style.color, style.width, cv2.LINE_AA)


def _draw_grid_labels(overlay, reference, config, grid):
    target, columns, rows, bounds = grid.target, grid.columns, grid.rows, grid.bounds
    xmin, ymin, xmax, ymax = bounds
    x_values = [*columns, *([xmin] * len(rows))]
    y_values = [*([ymax] * len(columns)), *rows]
    xs, ys = transform(target, reference.crs, x_values, y_values)
    inverse = ~reference.transform
    margin = max(2, round(min(overlay.shape[:2]) * 0.02))
    image = Image.fromarray(overlay, "RGBA")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    column_points = [inverse @ (x, y) for x, y in zip(xs[:len(columns)], ys[:len(columns)])]
    row_points = [inverse @ (x, y) for x, y in zip(xs[len(columns):], ys[len(columns):])]
    color = _rgba(config.line_color)
    horizontal = _LabelContext(font, color, True, overlay.shape, margin)
    vertical = _LabelContext(font, color, False, overlay.shape, margin)
    _draw_spaced_labels(draw, column_points, columns, horizontal)
    _draw_spaced_labels(draw, row_points, rows, vertical)
    overlay[:] = np.asarray(image)


def _draw_spaced_labels(draw, points, values, context):
    font, color, horizontal = context.font, context.color, context.horizontal
    shape, margin = context.shape, context.margin
    last_end = float("-inf")
    for (col, row), value in zip(points, values):
        label = f"{value:g}"
        bounds = draw.textbbox((0, 0), label, font=font, stroke_width=1)
        extent = bounds[2] - bounds[0] if horizontal else bounds[3] - bounds[1]
        position = col if horizontal else row
        if position - last_end < 4:
            continue
        x_min, x_max = margin - bounds[0], shape[1] - margin - bounds[2]
        y_min, y_max = margin - bounds[1], shape[0] - margin - bounds[3]
        if x_min > x_max or y_min > y_max:
            continue
        x = int(np.clip(round(col) + margin, x_min, x_max))
        y = int(np.clip(round(row) + margin, y_min, y_max))
        draw.text((x, y), label, fill=color, font=font, stroke_width=1,
                  stroke_fill=(0, 0, 0, 220))
        last_end = position + extent


def _metres_per_pixel(reference):
    source = CRS.from_user_input(reference.crs)
    center = (reference.width / 2, reference.height / 2)
    x0, y0 = reference.transform @ center
    x1, y1 = reference.transform @ (center[0] + 1, center[1])
    if source.is_geographic:
        longitudes, latitudes = transform(source, "EPSG:4326", [x0, x1], [y0, y1])
        latitude = math.radians((latitudes[0] + latitudes[1]) / 2)
        prime_vertical = _WGS84_A / math.sqrt(1 - _WGS84_E2 * math.sin(latitude) ** 2)
        meridional = _meridional_radius(latitude)
        east = math.radians(longitudes[1] - longitudes[0]) * prime_vertical * math.cos(latitude)
        north = math.radians(latitudes[1] - latitudes[0]) * meridional
        return math.hypot(east, north)
    _, factor = source.linear_units_factor
    return math.hypot(x1 - x0, y1 - y0) * factor


def _nice_distance(target):
    exponent = math.floor(math.log10(max(target, 1e-9)))
    scale = 10 ** exponent
    for multiplier in (5, 2, 1):
        candidate = multiplier * scale
        if candidate <= target:
            return candidate
    return scale / 10


def _anchor(reference, anchor, margin):
    right = anchor.endswith("right")
    bottom = anchor.startswith("bottom")
    x = reference.width - margin if right else margin
    y = reference.height - margin if bottom else margin
    return x, y


def _draw_scale_bar(overlay, reference, anchor, color, labels_enabled=False):
    height, width = overlay.shape[:2]
    metres_per_pixel = _metres_per_pixel(reference)
    distance = _nice_distance(metres_per_pixel * width * 0.22)
    bar_width = max(1, round(distance / metres_per_pixel))
    margin = max(5, round(min(width, height) * 0.06))
    x, y = _anchor(reference, anchor, margin)
    if anchor.endswith("right"):
        x -= bar_width
    if anchor.startswith("top"):
        y += 20
    else:
        y -= 4
        if labels_enabled:
            y -= 48
    image = Image.fromarray(overlay, "RGBA")
    draw = ImageDraw.Draw(image)
    label = _distance_label(distance)
    box = draw.textbbox((0, 0), label, font=ImageFont.load_default())
    label_width = box[2] - box[0]
    draw.rectangle((x - 4, y - 17, x + max(bar_width, label_width) + 4, y + 5), fill=(0, 0, 0, 150))
    draw.line((x, y, x + bar_width, y), fill=color, width=max(2, round(reference.width / 300)))
    draw.line((x, y - 3, x, y + 3), fill=color, width=1)
    draw.line((x + bar_width, y - 3, x + bar_width, y + 3), fill=color, width=1)
    draw.text((x, y - 14), label, fill=color, font=ImageFont.load_default(),
              stroke_width=1, stroke_fill=(0, 0, 0, 255))
    overlay[:] = np.asarray(image)


def _distance_label(distance):
    if distance >= 1000:
        return f"{distance / 1000:g} km"
    return f"{distance:g} m"


def _north_vector(reference, col, row):
    x, y = reference.transform @ (col, row)
    source = CRS.from_user_input(reference.crs)
    lon, lat = transform(source, "EPSG:4326", [x], [y])
    latitude = math.radians(lat[0])
    north_lat = lat[0] + math.degrees(1000 / _meridional_radius(latitude))
    north_lon = lon[0]
    nx, ny = transform("EPSG:4326", source, [north_lon], [north_lat])
    end_col, end_row = (~reference.transform) @ (nx[0], ny[0])
    dx, dy = end_col - col, end_row - row
    length = math.hypot(dx, dy)
    if length == 0 or not math.isfinite(length):
        raise ValueError("Não foi possível determinar a direção norte")
    return dx / length, dy / length


def _meridional_radius(latitude):
    eccentricity = 1 - _WGS84_E2 * math.sin(latitude) ** 2
    return _WGS84_A * (1 - _WGS84_E2) / eccentricity ** 1.5


def _draw_north_arrow(overlay, reference, anchor, color):
    height, width = overlay.shape[:2]
    length = max(8, round(min(width, height) * 0.2))
    margin = max(5, round(min(width, height) * 0.06))
    x, y = _anchor(reference, anchor, margin + length)
    dx, dy = _north_vector(reference, x, y)
    tip = (round(x + dx * length), round(y + dy * length))
    cv2.arrowedLine(overlay, (x, y), tip, color, max(1, round(reference.width / 500)),
                    cv2.LINE_AA, tipLength=0.32)
    image = Image.fromarray(overlay, "RGBA")
    ImageDraw.Draw(image).text((tip[0] - 3, tip[1] - 12), "N", fill=color,
                               font=ImageFont.load_default(), stroke_width=1,
                               stroke_fill=(0, 0, 0, 220))
    overlay[:] = np.asarray(image)


def composite_rgba_overlay(pixels: np.ndarray, overlay: np.ndarray) -> np.ndarray:
    """Alpha-composite an RGBA layer over tone-mapped BGR/BGRA pixels."""
    if overlay.shape[:2] != pixels.shape[:2] or overlay.ndim != 3 or overlay.shape[2] != 4:
        raise ValueError("A sobreposição cartográfica não corresponde à imagem")
    result = pixels.copy()
    maximum = np.iinfo(result.dtype).max
    opacity = overlay[:, :, 3:4].astype(np.float32) / 255.0
    base_alpha = result[:, :, 3:4].astype(np.float32) / maximum if result.shape[2] == 4 else 1.0
    output_alpha = opacity + base_alpha * (1.0 - opacity)
    color_bgr = overlay[:, :, 2::-1].astype(np.float32) * (maximum / 255.0)
    base_rgb = result[:, :, :3].astype(np.float32)
    numerator = color_bgr * opacity + base_rgb * base_alpha * (1.0 - opacity)
    colors = np.divide(numerator, output_alpha, out=np.zeros_like(numerator), where=output_alpha > 0)
    result[:, :, :3] = np.rint(colors.clip(0, maximum)).astype(result.dtype)
    if result.shape[2] == 4:
        result[:, :, 3:4] = np.rint((output_alpha * maximum).clip(0, maximum)).astype(result.dtype)
    return result
