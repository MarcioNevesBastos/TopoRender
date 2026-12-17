import io
import json
import zipfile

import pytest
from affine import Affine

from toporender import projects, storage, studio_inputs
from toporender.config import parse_spec
from toporender.spatial import SpatialReference

GRID = SpatialReference("EPSG:4326", Affine(1, 0, 0, 0, -1, 40), 40, 40)
POINT = {"type": "Point", "coordinates": [5.5, 34.5]}
AREA = {"type": "Polygon", "coordinates": [[[15, 15], [30, 15], [30, 30], [15, 30], [15, 15]]]}


@pytest.fixture
def upload(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)

    def send(*items, properties=None):
        data = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": GRID.crs}},
                "features": [{"type": "Feature", "geometry": g, "properties": properties or {}} for g in items]}
        body = json.dumps(data).encode()
        return studio_inputs.vector_input(io.BytesIO(body), "a.json", {"Content-Length": len(body)}, False)
    return send


def row(path, **fields):
    return dict(path=path, kind="point", name="Estações", source="a.json", color="#ff0000") | fields


@pytest.mark.parametrize("value", [
    None, {}, [None], [{}], [row("")], [row("a", color="url(x)")], [row("a", opacity=-1)],
    [row("a", opacity=101)], [row("a", visible=1)], [row("a", radius=True)], [row("a", width=0)],
    [row("a", kind="line")], [row("a", name=" ")], [row("a", clip=True)],
    [row("a", kind="polygon", clip=True)] * 2, [row("a")] * 65,
])
def test_invalid_layer(value):
    with pytest.raises(ValueError):
        parse_spec({"layers": value})


def test_hidden_path_and_legacy_conflict():
    raw = {"layers": [row("/etc/passwd", visible=False)]}
    with pytest.raises(ValueError):
        storage.validate_paths(parse_spec(raw))
    with pytest.raises(ValueError):
        parse_spec(raw | {"vector": {"path": "old.geojson"}})


def test_mixed_render_and_clip(upload):
    info = upload(POINT, AREA)
    assert info["counts"] == {"point": 1, "polygon": 1}
    from toporender.layer_render import compose_layers, polygon_mask
    path = info["path"]
    top = row(path, opacity=50, radius=2)
    below = row(path, color="#0000ff", radius=4)
    area = row(path, kind="polygon", width=3, color="#00ff00", clip=True)
    spec = parse_spec({"layers": [top, below, area]})
    pixels = compose_layers(spec.layers, GRID, None)
    assert tuple(pixels[5, 5]) == (128, 0, 128, 255)
    assert tuple(pixels[5, 9]) == (0, 0, 255, 255)
    assert tuple(pixels[11, 15]) == (0, 255, 0, 255)
    assert not pixels[18, 20].any()
    mask = polygon_mask(spec.clip_path, GRID)
    assert mask[18, 20] and not mask[5, 5]
    hidden = parse_spec({"layers": [top | {"visible": False}, area]})
    assert not compose_layers(hidden.layers, GRID, None)[5, 5].any()
    assert compose_layers([], None, pixels) is pixels


def test_missing_dem_and_false_polygon(upload):
    from toporender.layer_render import compose_layers, polygon_mask
    path = upload(POINT)["path"]
    spec = parse_spec({"layers": [row(path)]})
    with pytest.raises(ValueError, match="DEM"):
        compose_layers(spec.layers, None, None)
    with pytest.raises(ValueError, match="polígono"):
        polygon_mask(path, GRID)
    with pytest.raises(ValueError, match="interseção"):
        polygon_mask(upload(AREA)["path"], SpatialReference(GRID.crs, Affine.translation(90, 0), 20, 20))


def archive_bytes(manifest, entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for key, body in entries.items():
            archive.writestr(key, body)
    out.seek(0)
    return out


def test_portable_layers(upload):
    path = upload(POINT, AREA)["path"]
    layers = [row(path, visible=False), row(path, kind="polygon", clip=True),
              row(upload(POINT)["path"], name="Outra", radius=7, opacity=30)]
    project = projects.create("Mapa", {"layers": layers})
    content = projects.get_project(project["id"]).read_bytes()
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["format"] == 3
        entries = {key: archive.read(key) for key in archive.namelist() if key.startswith("assets/")}
    assert len(entries) == 2 and projects.list_recent()[0]["available"]
    result = projects.load(io.BytesIO(content), len(content), "saved.toporender")["spec"]
    restored = result["layers"]
    assert restored[0]["path"] == restored[1]["path"] != path
    assert restored[2]["path"] != restored[0]["path"]
    for actual, expected in zip(restored, layers):
        assert actual | {"path": expected["path"]} == parse_spec({"layers": [expected]}).to_dict()["layers"][0]
    check_archive_paths(manifest, entries, path)


def check_archive_paths(manifest, entries, path):
    assert not projects._recent_assets_available(manifest, set())
    for bad in ("../bad.geojson", "/etc/passwd", path):
        manifest["spec"]["layers"][0]["path"] = bad
        data = archive_bytes(manifest, entries)
        with pytest.raises(ValueError):
            projects.load(data, data.getbuffer().nbytes, "bad.toporender")


def test_legacy_layer_counts_and_portable_compression(upload):
    path = upload(POINT, properties={"label": "x" * 1024 ** 2})["path"]
    project = projects.create("Legado", {"vector": {"path": path, "enabled": True, "clip": True}})
    content = projects.get_project(project["id"]).read_bytes()
    data = projects.load(io.BytesIO(content), len(content), "old.toporender")
    assert data["vector_counts"] == {"point": 1, "polygon": 0}
    assert data["spec"]["vector"]["clip"]


def test_empty_geopackage_table(tmp_path):
    import fiona
    path = tmp_path / "empty.gpkg"
    with fiona.open(path, "w", driver="GPKG", layer="ua", crs="EPSG:4326",
                    schema={"geometry": "Point", "properties": {}}):
        pass
    data = path.read_bytes()
    result = studio_inputs.vector_input(io.BytesIO(data), path.name, {"Content-Length": len(data)}, True)
    assert result == {"layers": ["ua"], "empty": [0]}


def test_layers_export_and_clip(tmp_path, upload):
    import rasterio
    import numpy as np
    from toporender.pipeline import RenderEngine

    path = upload(POINT, AREA)["path"]
    source = tmp_path / "terrain.tif"
    with rasterio.open(source, "w", driver="GTiff", count=1, width=40, height=40, dtype="float32",
                       crs=GRID.crs, transform=GRID.transform) as dataset:
        dataset.write(np.full((40, 40), 250, dtype=np.float32), 1)
    config = {"dem": {"source": "file", "path": str(source)},
              "layers": [row(path), row(path, kind="polygon", color="#00ff00")],
              "render": {"quality": "fast", "long_side": 128}}
    engine = RenderEngine()
    output = tmp_path / "result.tif"
    engine.render_geotiff(parse_spec(config), output)
    with rasterio.open(output) as dataset:
        assert tuple(dataset.read()[:3, 5, 5]) == (255, 0, 0)
        assert tuple(dataset.read()[:3, 10, 15]) == (0, 255, 0)
    config["layers"][1].update(clip=True, visible=False)
    engine.render_geotiff(parse_spec(config), output)
    with rasterio.open(output) as dataset:
        mask = dataset.dataset_mask()
        assert mask[20, 20] and not mask[5, 5]


def test_archive_limits_and_hidden_files(upload, monkeypatch):
    from pathlib import Path
    path = upload(POINT)["path"]
    with pytest.raises(ValueError, match="Versão"):
        projects._layer_entries([], 3, set())
    wrong = Path(path).with_suffix(".txt")
    wrong.write_text("text")
    with pytest.raises(ValueError, match="permitido"):
        storage.validate_paths(parse_spec({"layers": [row(str(wrong), visible=False)]}))
    for limit in [1, Path(path).stat().st_size + 1]:
        monkeypatch.setattr(projects, "MAX_PROJECT_BYTES", limit)
        with pytest.raises(ValueError, match="excede"):
            projects.create("Excesso", {"layers": [row(path)]})


def test_georeference_required():
    from types import SimpleNamespace
    from toporender import render_scene
    grid = SimpleNamespace(spatial_ref=None)
    spec = parse_spec({"vector": {"path": "legacy", "enabled": True},
                       "cartography": {"north_arrow_enabled": True}})
    with pytest.raises(ValueError, match="DEM"):
        render_scene.clip_grid(spec, grid)
    with pytest.raises(ValueError, match="DEM"):
        render_scene.legacy_outline(spec.vector, None)
    with pytest.raises(ValueError, match="DEM"):
        render_scene.overlay(spec, grid, None)


def test_frame_width_validation():
    frame = {"zoom": 0.75, "panX": 15, "panY": 25}
    assert projects._safe_ui(frame | {"frameWidth": 768})["frameWidth"] == 768
    for width in [False, "12", -1, 0, 8193]:
        assert "frameWidth" not in projects._safe_ui(frame | {"frameWidth": width})
