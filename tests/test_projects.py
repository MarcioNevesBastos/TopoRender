import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from toporender import projects, storage
from toporender.vectors import import_vector


def image_bytes():
    data = io.BytesIO()
    Image.new("RGB", (24, 18), "navy").save(data, "PNG")
    return data.getvalue()


def thumbnail_bytes():
    data = io.BytesIO()
    Image.new("RGB", (24, 18), "white").save(data, "JPEG")
    return data.getvalue()


@pytest.fixture
def project_home(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    return tmp_path


def scene_with_asset(name):
    return {"dem": {"source": "file", "path": name},
            "style": {"overlay_path": name},
            "light": {"azimuth": 222},
            "solar": {"enabled": True, "latitude": -23.5, "longitude": -46.6,
                      "local_date": "2024-06-21", "local_time": "12:30",
                      "timezone": "America/Sao_Paulo"},
            "floor": {"mode": "ocean", "wave_scale": 1.5},
            "clouds": {"type": "cirrus", "seed": 44},
            "render": {"long_side": 768, "quality": "fast"}}


def upload_asset(data):
    return storage.upload(io.BytesIO(data), "terrain.png", len(data))["path"]


def test_project_round_trip_assets_thumbnail_and_recent(project_home):
    path = upload_asset(image_bytes())
    spec = scene_with_asset(path)
    result = projects.create("Mapa / Serra", spec, thumbnail_bytes(), {"exportRes": 4096})
    assert result["filename"] == "Mapa _ Serra.toporender"
    project_file = projects.get_project(result["id"])
    with zipfile.ZipFile(project_file) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["format"] == 2
        assert set(archive.namelist()) == {"manifest.json", "assets/terrain.png", "assets/overlay.png", "thumbnail.jpg"}
    opened = projects.load(io.BytesIO(project_file.read_bytes()), project_file.stat().st_size, result["filename"])
    assert opened["name"] == "Mapa _ Serra"
    assert opened["spec"]["light"]["azimuth"] == 222
    assert opened["spec"]["solar"] == spec["solar"]
    assert opened["spec"]["floor"]["wave_scale"] == 1.5
    assert opened["spec"]["clouds"]["seed"] == 44
    assert opened["ui"] == {"previewRes": 1024, "exportRes": 4096, "exportBits": 8}
    assert opened["thumbnail"]
    assert opened["spec"]["dem"]["path"] != path
    assert len(projects.list_recent()) == 1
    assert projects.list_recent()[0]["name"] == "Mapa _ Serra"
    assert projects.get_project(result["id"]).read_bytes() == project_file.read_bytes()
    with pytest.raises(ValueError):
        projects.get_project("../secret")


def test_project_invalid_specs_and_resources_do_not_import(project_home):
    with pytest.raises(ValueError, match="Studio"):
        projects.create("sem arquivo", scene_with_asset("/etc/passwd"))
    with pytest.raises(ValueError, match="Studio"):
        projects.create("vetor externo", {"vector": {"path": "/etc/passwd"}})
    with pytest.raises(ValueError, match="Miniatura"):
        projects.create("grande", {"render": {"long_side": 128}}, b"x" * (512 * 1024 + 1))
    with pytest.raises(ValueError, match="incompleto"):
        projects.load(io.BytesIO(b"short"), 20, "bad.toporender")
    with pytest.raises(ValueError, match="1 GiB"):
        projects.load(io.BytesIO(b"x"), projects.MAX_PROJECT_BYTES + 1, "bad.toporender")
    assert not (project_home / "uploads").exists()


def test_project_rejects_versions_paths_and_extra_entries(project_home):
    def package(manifest, files=()):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            for name, content in files:
                archive.writestr(name, content)
        return buffer.getvalue()

    unsupported = package({"format": 9, "spec": {}})
    with pytest.raises(ValueError, match="não suportada"):
        projects.load(io.BytesIO(unsupported), len(unsupported), "wrong.toporender")
    missing = package({"format": 1, "spec": {"dem": {"source": "file", "path": "assets/terrain.png"}}})
    with pytest.raises(ValueError, match="ausente"):
        projects.load(io.BytesIO(missing), len(missing), "missing.toporender")
    unsafe = package({"format": 1, "spec": {}}, [("../escape", b"bad")])
    with pytest.raises(ValueError, match="inseguro"):
        projects.load(io.BytesIO(unsafe), len(unsafe), "extra.toporender")
    extra = package({"format": 1, "spec": {}}, [("other.png", b"bad")])
    with pytest.raises(ValueError, match="inesperados"):
        projects.load(io.BytesIO(extra), len(extra), "extra.toporender")
    with pytest.raises(ValueError, match="inválido"):
        projects.load(io.BytesIO(b"not a zip archive"), len(b"not a zip archive"), "bad.toporender")
    assert not (project_home / "uploads").exists()


def test_project_v1_still_loads(project_home):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"format": 1,
            "spec": {"dem": {"source": "file", "path": "assets/terrain.png"},
                     "render": {"long_side": 768, "quality": "fast"}}}))
        archive.writestr("assets/terrain.png", image_bytes())

    opened = projects.load(io.BytesIO(buffer.getvalue()), len(buffer.getvalue()), "old.toporender")

    assert opened["spec"]["vector"] == {"path": None, "enabled": False, "clip": False}
    assert Path(opened["spec"]["dem"]["path"]).is_file()


def test_project_v2_round_trips_vector_and_rejects_unsafe_asset(project_home):
    body = json.dumps({"type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        "features": [{"type": "Feature", "properties": {}, "geometry": {
            "type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}}]}).encode()
    vector = import_vector(io.BytesIO(body), len(body), "district.geojson")
    saved = projects.create("Limite", {"vector": {"path": vector.path, "enabled": True, "clip": True},
                                        "render": {"long_side": 768, "quality": "fast"}})
    path = projects.get_project(saved["id"])
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["format"] == 2
        assert manifest["spec"]["vector"]["path"] == "assets/vector.geojson"
        assert "assets/vector.geojson" in archive.namelist()
    opened = projects.load(io.BytesIO(path.read_bytes()), path.stat().st_size, saved["filename"])
    assert opened["spec"]["vector"]["enabled"] is True
    assert opened["spec"]["vector"]["clip"] is True
    assert opened["spec"]["vector"]["path"] != vector.path

    unsafe = io.BytesIO()
    manifest["spec"]["vector"]["path"] = "assets/../../outside.geojson"
    before = set((project_home / "uploads").iterdir())
    with zipfile.ZipFile(unsafe, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("assets/vector.geojson", body)
    with pytest.raises(ValueError):
        projects.load(io.BytesIO(unsafe.getvalue()), len(unsafe.getvalue()), "unsafe.toporender")
    assert set((project_home / "uploads").iterdir()) == before

    manifest["spec"]["vector"]["path"] = "assets/vector.geojson"
    broken = io.BytesIO()
    with zipfile.ZipFile(broken, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("assets/vector.geojson", b"not GeoJSON")
    with pytest.raises(ValueError):
        projects.load(io.BytesIO(broken.getvalue()), len(broken.getvalue()), "broken.toporender")
    assert set((project_home / "uploads").iterdir()) == before


def test_project_rejects_vector_over_size_limit(project_home, monkeypatch):
    from toporender import vectors

    uploads = project_home / "uploads"
    uploads.mkdir()
    vector = uploads / "area.geojson"
    vector.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 1)

    with pytest.raises(ValueError, match="100 MiB"):
        projects.create("vetor grande", {"vector": {"path": str(vector)}})


def test_project_archive_enforces_vector_size_limit(monkeypatch):
    from toporender import vectors

    entry = zipfile.ZipInfo("assets/vector.geojson")
    entry.file_size = 2
    entry.compress_size = 2
    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 1)

    with pytest.raises(ValueError, match="100 MiB"):
        projects._validate_archive_entry(entry)


def test_project_v2_recent_asset_availability_requires_vector():
    manifest = {"format": 2, "spec": {"vector": {"path": "assets/vector.geojson"}}}

    assert not projects._recent_assets_available(manifest, {"manifest.json"})


def test_project_round_trips_cartography_settings(project_home):
    settings = {"contours_enabled": True, "contour_interval_m": 25,
                "scale_bar_enabled": True, "scale_anchor": "top-left",
                "north_arrow_enabled": True, "north_anchor": "bottom-right",
                "grid_enabled": True, "grid_interval": 250,
                "grid_crs": "EPSG:32610", "labels_enabled": True,
                "line_color": "#12AB34", "line_width": 2.5}
    saved = projects.create("Cartografia", {"cartography": settings})
    path = projects.get_project(saved["id"])
    opened = projects.load(io.BytesIO(path.read_bytes()), path.stat().st_size, saved["filename"])

    assert opened["spec"]["cartography"] == settings


def test_project_round_trips_custom_altitude_palette(project_home):
    stops = [[-200.0, "#31572c"], [1500.0, "#f4a261"], [3614.0, "#fff3b0"]]
    saved = projects.create("Paleta altitude", {
        "style": {"palette": "custom", "custom_palette": stops},
        "render": {"long_side": 768, "quality": "fast"},
    })
    path = projects.get_project(saved["id"])
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["spec"]["style"]["custom_palette"] == stops
    opened = projects.load(io.BytesIO(path.read_bytes()), path.stat().st_size, saved["filename"])
    assert opened["spec"]["style"]["palette"] == "custom"
    assert opened["spec"]["style"]["custom_palette"] == tuple(tuple(stop) for stop in stops)


def test_project_load_cleanup_when_second_asset_is_invalid(project_home):
    first = upload_asset(image_bytes())
    spec = scene_with_asset(first)
    result = projects.create("cleanup", spec)
    archive_path = projects.get_project(result["id"])
    buffer = io.BytesIO()
    with zipfile.ZipFile(archive_path) as old, zipfile.ZipFile(buffer, "w") as new:
        for name in old.namelist():
            new.writestr(name, b"bad image" if name == "assets/overlay.png" else old.read(name))
    before = set((project_home / "uploads").iterdir())
    with pytest.raises(ValueError, match="inválida"):
        projects.load(io.BytesIO(buffer.getvalue()), len(buffer.getvalue()), "cleanup.toporender")
    after = set((project_home / "uploads").iterdir())
    assert after == before


def test_project_round_trip_preserves_overlay_paths_frame_and_recent_thumbnail(project_home):
    terrain = upload_asset(image_bytes())
    overlay = upload_asset(image_bytes())
    spec = {"dem": {"source": "file", "path": terrain},
            "style": {"overlay_path": overlay},
            "render": {"long_side": 768, "quality": "fast"}}
    result = projects.create("Mapa", spec, thumbnail_bytes(),
                             {"previewRes": 768, "zoom": 2.5, "panX": 120, "panY": -80})
    recent = projects.list_recent()[0]
    assert recent["available"] is True
    assert recent["thumbnail"]
    archive_path = projects.get_project(result["id"])
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["spec"]["style"]["overlay_path"] == "assets/overlay.png"
        assert manifest["ui"]["zoom"] == 2.5
    opened = projects.load(io.BytesIO(archive_path.read_bytes()), archive_path.stat().st_size,
                           result["filename"])
    assert opened["spec"]["style"]["overlay_path"] != overlay
    assert opened["ui"]["zoom"] == 2.5
    assert opened["ui"]["panX"] == 120


def test_project_recent_marks_corrupt_archive_unavailable(project_home):
    result = projects.create("Projeto", {"render": {"long_side": 768, "quality": "fast"}})
    path = projects.get_project(result["id"])
    path.write_bytes(b"corrompido")
    recent = projects.list_recent()[0]
    assert recent["available"] is False

    missing = projects.create("Sem recurso", {"render": {"long_side": 768, "quality": "fast"}})
    missing_path = projects.get_project(missing["id"])
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"format": 1, "name": "Sem recurso",
            "spec": {"dem": {"path": "assets/terrain.png"}}}))
    missing_path.write_bytes(package.getvalue())
    assert next(item for item in projects.list_recent() if item["id"] == missing["id"])["available"] is False


def test_project_archive_limits_and_ui_sanitization(project_home):
    with pytest.raises(ValueError, match="Tamanho"):
        projects.load(io.BytesIO(b""), 0, "empty.toporender")
    assert projects._safe_ui(None) == {"previewRes": 1024, "exportRes": 4096, "exportBits": 8}
    unsafe_ui = projects._safe_ui({"previewRes": 99, "exportRes": 99999, "exportBits": 32,
                                   "zoom": 1000, "panX": 0, "panY": 0})
    assert unsafe_ui == {"previewRes": 1024, "exportRes": 4096, "exportBits": 8}

    compressed = io.BytesIO()
    with zipfile.ZipFile(compressed, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps({"format": 1, "spec": {}}))
        archive.writestr("assets/terrain.png", b"0" * (2 * 1024 * 1024))
    with pytest.raises(ValueError, match="compressão"):
        projects.load(io.BytesIO(compressed.getvalue()), len(compressed.getvalue()), "bomb.toporender")


def test_project_root_symlink_and_recent_limit(project_home):
    outside = project_home / "outside"
    outside.mkdir()
    (project_home / "projects").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="Pasta de projetos"):
        projects.list_recent()
    (project_home / "projects").unlink()
    for index in range(projects.MAX_PROJECTS + 1):
        projects.create(f"Projeto {index}", {"render": {"long_side": 768, "quality": "fast"}})
    assert len(list((project_home / "projects").glob("*.toporender"))) == projects.MAX_PROJECTS


def test_project_reopen_preserves_vector_palette_cartography_and_geotiff(project_home):
    import rasterio
    from rasterio.transform import from_origin

    from toporender.config import parse_spec
    from toporender.pipeline import RenderEngine

    uploads = project_home / "uploads"
    uploads.mkdir()
    dem_path = uploads / "terrain.tif"
    elevation = np.repeat(np.linspace(0, 3100, 32, dtype=np.float32)[:, None], 32, axis=1)
    with rasterio.open(dem_path, "w", driver="GTiff", width=32, height=32, count=1,
                       dtype="float32", crs="EPSG:4326",
                       transform=from_origin(10, 20.032, 0.001, 0.001)) as dataset:
        dataset.write(elevation, 1)
    vector_data = {"type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        "features": [{"type": "Feature", "properties": {}, "geometry": {
            "type": "Polygon", "coordinates": [[[10.005, 20.005], [10.027, 20.005],
                [10.027, 20.027], [10.005, 20.027], [10.005, 20.005]]]}}]}
    vector_body = json.dumps(vector_data).encode()
    vector = import_vector(io.BytesIO(vector_body), len(vector_body), "boundary.geojson")
    spec = {"dem": {"source": "file", "path": str(dem_path)},
        "vector": {"path": vector.path, "enabled": True, "clip": True},
        "style": {"palette": "custom", "custom_palette": [[500, "#153E35"], [2600, "#F4C95D"]]},
        "cartography": {"contours_enabled": True, "contour_interval_m": 1000,
            "scale_bar_enabled": True, "north_arrow_enabled": True, "grid_enabled": True,
            "grid_interval": 0.01, "grid_crs": "EPSG:4326", "labels_enabled": True},
        "solar": {"enabled": True, "latitude": 20.016, "longitude": 10.016,
            "local_date": "2024-06-21", "local_time": "10:00", "timezone": "Etc/UTC"},
        "render": {"long_side": 32, "quality": "fast"}}
    saved = projects.create("Cartografia integrada", spec)
    project_file = projects.get_project(saved["id"])
    opened = projects.load(io.BytesIO(project_file.read_bytes()), project_file.stat().st_size,
                          saved["filename"])
    restored = parse_spec(opened["spec"])
    assert restored.to_dict()["vector"]["clip"] is True
    assert restored.to_dict()["style"]["palette"] == "custom"
    assert restored.to_dict()["cartography"]["grid_enabled"] is True
    assert restored.to_dict()["solar"]["enabled"] is True

    engine, output = RenderEngine(), project_home / "export.tif"
    preview = engine.render(restored, fmt="png")
    engine.render_geotiff(restored, output)
    with Image.open(io.BytesIO(preview.image_bytes)) as image:
        preview_rgb = np.asarray(image.convert("RGB"))
    with rasterio.open(output) as dataset:
        export_rgb = np.moveaxis(dataset.read((1, 2, 3)), 0, 2)
        assert dataset.crs.to_string() == "EPSG:4326"
        assert dataset.dataset_mask().any() and not dataset.dataset_mask().all()
    assert np.array_equal(preview_rgb, export_rgb)
