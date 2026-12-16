import numpy as np
import pytest
from affine import Affine

from toporender.cartography import CartographyConfig, make_cartographic_overlay
from toporender.spatial import SpatialReference


def test_contours_follow_known_elevation_levels():
    elevation = np.repeat(np.arange(0, 200, 10, dtype=np.float32)[:, None], 40, axis=1)
    valid = np.ones(elevation.shape, dtype=bool)
    reference = SpatialReference("EPSG:32610", Affine(10, 0, 500000, 0, -10, 400000), 40, 20)

    overlay = make_cartographic_overlay(elevation, valid, reference, CartographyConfig(
        contours_enabled=True, contour_interval_m=50, line_color="#FFFFFF", line_width=1))

    rows = np.flatnonzero(overlay[:, :, 3].any(axis=1))
    assert overlay.shape == (20, 40, 4)
    assert all(np.min(np.abs(rows - expected)) <= 1 for expected in (5, 10, 15))
    assert np.all(overlay[~valid, 3] == 0)


def test_cartographic_overlay_grid_north_and_scale_use_reference():
    elevation = np.zeros((40, 40), dtype=np.float32)
    valid = np.ones(elevation.shape, dtype=bool)
    reference = SpatialReference("EPSG:32610", Affine(10, 0, 500000, 0, -10, 400000), 40, 40)
    config = CartographyConfig(
        scale_bar_enabled=True, scale_anchor="bottom-left",
        north_arrow_enabled=True, north_anchor="top-right",
        grid_enabled=True, grid_interval=100, grid_crs="EPSG:32610",
        labels_enabled=False, line_color="#00FF00", line_width=1,
    )

    overlay = make_cartographic_overlay(elevation, valid, reference, config)
    grid = make_cartographic_overlay(elevation, valid, reference, CartographyConfig(
        grid_enabled=True, grid_interval=100, grid_crs="EPSG:32610",
        line_color="#00FF00", line_width=1))

    assert overlay.shape == (40, 40, 4)
    assert grid[10, 10, 3] > 200
    assert grid[20, 20, 3] > 200
    assert grid[15, 15, 3] == 0
    north = make_cartographic_overlay(elevation, valid, reference, CartographyConfig(
        north_arrow_enabled=True, north_anchor="top-right", line_color="#00FF00", line_width=1))
    north_pixels = (north[:, :, 1] > 200) & (north[:, :, 0] < 5) & (north[:, :, 2] < 5)
    assert north_pixels[4:10, 25:30].any()
    assert not north_pixels[18:22, 25:30].any()

    scale = make_cartographic_overlay(elevation, valid, reference, CartographyConfig(
        scale_bar_enabled=True, scale_anchor="bottom-left", line_color="#00FF00", line_width=1))
    scale_pixels = (scale[:, :, 1] > 200) & (scale[:, :, 0] < 5) & (scale[:, :, 2] < 5)
    longest = max(_longest_run(row) for row in scale_pixels)
    assert longest == 6  # 50 m at 10 m per pixel


def _longest_run(values):
    edges = np.diff(np.pad(values.astype(np.int8), (1, 1)))
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    return max(ends - starts, default=0)


def test_cartography_rejects_grid_mismatch_and_excessive_density():
    from toporender.cartography import composite_rgba_overlay

    elevation = np.zeros((40, 40), dtype=np.float32)
    valid = np.ones(elevation.shape, dtype=bool)
    reference = SpatialReference("EPSG:32610", Affine(10, 0, 500000, 0, -10, 400000), 40, 40)
    with pytest.raises(ValueError, match="referência"):
        make_cartographic_overlay(elevation, valid, SpatialReference(
            "EPSG:32610", Affine.identity(), 20, 20), CartographyConfig())
    with pytest.raises(ValueError, match="grade demais"):
        make_cartographic_overlay(elevation, valid, reference, CartographyConfig(
            grid_enabled=True, grid_interval=0.1, grid_crs="EPSG:32610"))
    coarse_reference = SpatialReference("EPSG:32610", Affine(30, 0, 500000, 0, -30, 400000), 40, 40)
    with pytest.raises(ValueError, match="grade ficaria próxima"):
        make_cartographic_overlay(elevation, valid, coarse_reference, CartographyConfig(
            grid_enabled=True, grid_interval=100, grid_crs="EPSG:32610"))
    contour_elevation = np.repeat(np.arange(40, dtype=np.float32)[:, None], 40, axis=1)
    with pytest.raises(ValueError, match="curvas de nível demais"):
        make_cartographic_overlay(contour_elevation, valid, reference, CartographyConfig(
            contours_enabled=True, contour_interval_m=0.1))

    pixels = np.zeros((2, 2, 4), dtype=np.uint16)
    rgba = np.zeros((2, 2, 4), dtype=np.uint8)
    rgba[0, 0] = (255, 0, 0, 128)
    result = composite_rgba_overlay(pixels, rgba)
    assert result[0, 0, 0] == 0 and result[0, 0, 2] == 65535
    assert result[0, 0, 3] == 128 * 257
    with pytest.raises(ValueError, match="não corresponde"):
        composite_rgba_overlay(pixels, np.zeros((1, 1, 4), dtype=np.uint8))


def test_geographic_reference_supports_grid_scale_and_true_north():
    elevation = np.zeros((24, 32), dtype=np.float32)
    reference = SpatialReference("EPSG:4326", Affine(0.01, 0, -123, 0, -0.01, 40), 32, 24)
    overlay = make_cartographic_overlay(elevation, np.ones(elevation.shape, dtype=bool), reference,
        CartographyConfig(scale_bar_enabled=True, north_arrow_enabled=True, grid_enabled=True,
                          grid_interval=0.1, grid_crs="EPSG:4326", labels_enabled=True))
    assert overlay[:, :, 3].any()


def test_grid_label_text_stays_inside_image_bounds():
    from PIL import Image, ImageDraw, ImageFont

    from toporender.cartography import _LabelContext, _draw_spaced_labels

    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    horizontal = _LabelContext(font, (255, 255, 255, 255), True, (64, 64), 4)
    vertical = _LabelContext(font, (255, 255, 255, 255), False, (64, 64), 4)
    _draw_spaced_labels(draw, [(63, 0)], [-104.98], horizontal)
    _draw_spaced_labels(draw, [(0, 63)], [39.99], vertical)

    rows, columns = np.nonzero(np.asarray(image)[:, :, 3])
    assert rows.min() >= 4 and rows.max() < 60
    assert columns.min() >= 4 and columns.max() < 60


def test_labeled_scale_bar_does_not_cover_bottom_coordinate_labels():
    from PIL import Image, ImageDraw, ImageFont

    from toporender.cartography import _LabelContext, _draw_scale_bar, _draw_spaced_labels

    reference = SpatialReference("EPSG:32610", Affine(10, 0, 500000, 0, -10, 400000), 256, 256)
    labels = Image.new("RGBA", (256, 256))
    context = _LabelContext(ImageFont.load_default(), (255, 255, 255, 255), True, (256, 256), 5)
    _draw_spaced_labels(ImageDraw.Draw(labels), [(10, 205)], [-105.06], context)
    scale = np.zeros((256, 256, 4), dtype=np.uint8)
    _draw_scale_bar(scale, reference, "bottom-left", (255, 255, 255, 255), labels_enabled=True)

    label_mask = np.asarray(labels)[:, :, 3] > 0
    scale_mask = scale[:, :, 3] > 0
    assert label_mask.any() and scale_mask.any()
    assert not np.any(label_mask & scale_mask)
