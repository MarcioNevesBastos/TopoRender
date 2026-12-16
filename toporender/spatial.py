"""Spatial metadata helpers for rasters kept on a pixel grid."""

from __future__ import annotations

import math
from dataclasses import dataclass

from affine import Affine
from rasterio.crs import CRS


@dataclass(frozen=True)
class SpatialReference:
    """CRS and affine transform describing the outer bounds of a raster grid."""

    crs: str
    transform: Affine
    width: int
    height: int

    def __post_init__(self) -> None:
        normalized = CRS.from_user_input(self.crs).to_string()
        coefficients = tuple(self.transform)[:6]
        if not all(math.isfinite(value) for value in coefficients):
            raise ValueError("Transformação espacial inválida")
        determinant = self.transform.a * self.transform.e - self.transform.b * self.transform.d
        if self.width < 1 or self.height < 1 or abs(determinant) < 1e-15:
            raise ValueError("Dimensões ou transformação espacial inválidas")
        object.__setattr__(self, "crs", normalized)


def crop_reference(
    reference: SpatialReference,
    row_off: int,
    col_off: int,
    height: int,
    width: int,
) -> SpatialReference:
    """Return the reference for a window cropped from the source raster."""
    if min(row_off, col_off) < 0 or min(height, width) < 1:
        raise ValueError("Janela espacial inválida")
    if row_off + height > reference.height or col_off + width > reference.width:
        raise ValueError("Janela espacial fora do raster")
    transform = reference.transform @ Affine.translation(col_off, row_off)
    return SpatialReference(reference.crs, transform, width, height)


def resize_reference(reference: SpatialReference, width: int, height: int) -> SpatialReference:
    """Resize a raster grid while keeping the same outer geographic bounds."""
    if width < 1 or height < 1:
        raise ValueError("Dimensões espaciais inválidas")
    transform = reference.transform @ Affine.scale(reference.width / width, reference.height / height)
    return SpatialReference(reference.crs, transform, width, height)


def pad_reference(
    reference: SpatialReference,
    top: int,
    left: int,
    width: int,
    height: int,
) -> SpatialReference:
    """Expand a raster grid, translating the origin for top and left padding."""
    if min(top, left) < 0 or width < left + reference.width or height < top + reference.height:
        raise ValueError("Dimensões de preenchimento espacial inválidas")
    transform = reference.transform @ Affine.translation(-left, -top)
    return SpatialReference(reference.crs, transform, width, height)
