"""Draw vector symbology on the final grid, independently from DEM clipping."""
from dataclasses import replace

import cv2
import numpy as np
from rasterio.features import geometry_mask, rasterize
from shapely.geometry import mapping

from .vectors import _projected_geometries, _split_geometries, vector_mask, vector_outline


def polygon_mask(path, reference):
    _, polygons = _split_geometries(_projected_geometries(path, reference))
    if not polygons:
        raise ValueError("A camada de recorte precisa conter polígonos")
    mask = geometry_mask([mapping(item) for item in polygons],
                         out_shape=(reference.height, reference.width),
                         transform=reference.transform, invert=True)
    if not mask.any():
        raise ValueError("O polígono não tem interseção com o terreno")
    return mask


def _mark(shapes, reference, size):
    pixels = rasterize(shapes, out_shape=(reference.height, reference.width),
                       transform=reference.transform, all_touched=True, dtype="uint8")
    if size > 1:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        cv2.dilate(pixels, kernel, dst=pixels)
    return pixels.view(np.bool_)


def _symbols(layer, reference):
    points, polygons = _split_geometries(_projected_geometries(layer.path, reference))
    mask = None
    if points and layer.kind != "polygon":
        mask = _mark(points, reference, 2 * layer.radius + 1)
    if polygons and layer.kind != "point":
        edges = _mark((mapping(g.boundary) for g in polygons), reference, layer.width)
        return edges if mask is None else mask | edges
    return mask


def _blend(pixels, color, alpha):
    # Source-over on straight RGBA, including partially transparent overlaps.
    retained = pixels[:, 3:4].astype(np.float32) * ((1 - alpha) / 255)
    total = retained + alpha
    pixels[:, :3] = np.rint((color * alpha + pixels[:, :3] * retained) / total)
    pixels[:, 3:4] = np.rint(total * 255)
    return pixels


def _paint(canvas, mask, layer):
    color = np.frombuffer(bytes.fromhex(layer.color[1:]), np.uint8).astype(np.float32)
    if layer.opacity == 100:
        canvas[mask] = (*color, 255)
        return
    for start in range(0, len(canvas), 128):
        block = canvas[start:start + 128]
        selection = mask[start:start + 128]
        block[selection] = _blend(block[selection], color, layer.opacity / 100)


def compose_layers(layers, reference, base):
    visible = [layer for layer in layers if layer.visible and layer.opacity]
    if not visible:
        return base
    if reference is None:
        raise ValueError("As camadas requerem um DEM com CRS e transformação válidos")
    canvas = base if base is not None else np.zeros((reference.height, reference.width, 4), np.uint8)
    for layer in reversed(visible):
        mask = _symbols(layer, reference)
        if mask is not None:
            _paint(canvas, mask, layer)
    return canvas


def clip_grid(spec, grid):
    if grid.spatial_ref is None:
        raise ValueError("Recorte vetorial requer um DEM com CRS e transformação válidos")
    mask_fn = polygon_mask if spec.layers else vector_mask
    mask = mask_fn(spec.clip_path, grid.spatial_ref)
    if not (mask & grid.source_valid).any():
        raise ValueError("O polígono não tem interseção com o terreno")
    mask &= grid.valid
    source_valid = grid.source_valid.copy()
    source_valid &= mask
    return replace(grid, valid=mask, source_valid=source_valid)


def legacy_outline(vector, reference):
    if not vector.enabled:
        return None
    if reference is None:
        raise ValueError("Contorno vetorial requer um DEM com CRS e transformação válidos")
    vector_mask(vector.path, reference)
    return vector_outline(vector.path, reference)
