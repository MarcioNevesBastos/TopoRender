import io

import numpy as np
import rasterio
import pytest
from affine import Affine
from PIL import Image

from toporender import dem
from toporender.config import DemConfig, parse_spec
from toporender.pipeline import RenderEngine


def test_reference_crop_resize_and_padding():
    reference_type = getattr(dem, "SpatialReference", None)
    assert reference_type is not None
    from toporender.spatial import crop_reference, pad_reference, resize_reference

    transform = Affine(2.0, 0.25, 100.0, 0.5, -3.0, 200.0)
    reference = reference_type("EPSG:32610", transform, 20, 10)
    cropped = crop_reference(reference, 2, 3, 4, 5)
    resized = resize_reference(cropped, 10, 8)
    padded = pad_reference(reference, 2, 3, 26, 14)

    assert (cropped.width, cropped.height) == (5, 4)
    assert cropped.transform @ (0.5, 0.5) == transform @ (3.5, 2.5)
    assert resized.transform @ (1.0, 1.0) == cropped.transform @ (0.5, 0.5)
    assert padded.transform @ (3.5, 2.5) == transform @ (0.5, 0.5)
    assert padded.transform @ (26, 14) == transform @ (23, 12)


def test_spatial_reference_operations_reject_invalid_grids():
    from toporender.spatial import SpatialReference, crop_reference, pad_reference, resize_reference

    reference = SpatialReference("EPSG:32610", Affine(2, 0, 100, 0, -2, 200), 20, 10)
    with pytest.raises(ValueError, match="Transformação espacial inválida"):
        SpatialReference("EPSG:32610", Affine(float("nan"), 0, 0, 0, -1, 0), 1, 1)
    with pytest.raises(ValueError, match="Dimensões ou transformação"):
        SpatialReference("EPSG:32610", Affine(1, 0, 0, 0, 0, 0), 1, 1)
    with pytest.raises(ValueError, match="Janela espacial inválida"):
        crop_reference(reference, -1, 0, 1, 1)
    with pytest.raises(ValueError, match="fora do raster"):
        crop_reference(reference, 9, 0, 2, 1)
    with pytest.raises(ValueError, match="Dimensões espaciais inválidas"):
        resize_reference(reference, 0, 10)
    with pytest.raises(ValueError, match="Dimensões de preenchimento"):
        pad_reference(reference, 0, 0, 19, 10)


def test_load_geotiff_preserves_crs_affine_and_nodata(tmp_path):
    path = tmp_path / "rotated.tif"
    original_transform = Affine(30.0, 4.0, 500000.0, 3.0, -30.0, 4100000.0)
    elevations = np.full((32, 32), 120.0, dtype=np.float32)
    elevations[14:16, 14:16] = -9999.0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=32,
        height=32,
        count=1,
        dtype="float32",
        crs="EPSG:32610",
        transform=original_transform,
        nodata=-9999.0,
    ) as dataset:
        dataset.write(elevations, 1)

    grid = dem.load_file_dem(DemConfig(source="file", path=str(path)), 32)
    row0, _, col0, _ = grid.core

    assert grid.spatial_ref.crs == "EPSG:32610"
    assert grid.spatial_ref.width == grid.elev.shape[1]
    assert grid.spatial_ref.height == grid.elev.shape[0]
    assert grid.spatial_ref.transform @ (col0 + 0.5, row0 + 0.5) == original_transform @ (0.5, 0.5)
    assert grid.valid[row0 + 14, col0 + 14]
    assert not grid.source_valid[row0 + 14, col0 + 14]


def test_render_geotiff_reopens_with_crs_transform_and_mask(tmp_path):
    path = tmp_path / "render-source.tif"
    output = tmp_path / "rendered.tif"
    original_transform = Affine(30.0, 4.0, 500000.0, 3.0, -30.0, 4100000.0)
    elevations = np.arange(32 * 32, dtype=np.float32).reshape(32, 32)
    elevations[14:16, 14:16] = -9999.0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=32,
        height=32,
        count=1,
        dtype="float32",
        crs="EPSG:32610",
        transform=original_transform,
        nodata=-9999.0,
    ) as dataset:
        dataset.write(elevations, 1)

    spec = parse_spec({"dem": {"source": "file", "path": str(path)},
                       "render": {"long_side": 32, "quality": "fast"}})
    engine = RenderEngine()
    render_geotiff = getattr(engine, "render_geotiff", None)
    assert callable(render_geotiff)
    result = render_geotiff(spec, output)
    png_result = engine.render(spec)

    with rasterio.open(output) as dataset:
        assert dataset.width == result.width == 32
        assert dataset.height == result.height == 32
        assert dataset.crs.to_string() == "EPSG:32610"
        assert dataset.transform == original_transform
        assert dataset.transform @ (0.5, 0.5) == original_transform @ (0.5, 0.5)
        mask = dataset.dataset_mask() > 0
        assert not mask[14:16, 14:16].any()
        assert mask.sum() == 32 * 32 - 4
        actual = np.moveaxis(dataset.read([1, 2, 3]), 0, -1)

    with Image.open(io.BytesIO(png_result.image_bytes)) as image:
        expected = np.asarray(image.convert("RGB"))
    np.testing.assert_array_equal(actual, expected)
