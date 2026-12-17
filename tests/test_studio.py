import io
import threading
from http.server import ThreadingHTTPServer

import numpy as np
import pytest
import requests
from PIL import Image

from toporender import server, storage, dem
from toporender.config import parse_spec
from toporender.pipeline import RenderEngine
from toporender.memory import Cache, budgets
from toporender.jobs import Queue, Job, Cancelled

SCENE = {"render": {"long_side": 192, "quality": "fast"}}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    monkeypatch.setattr(server, "OUTPUTS_DIR", tmp_path / "outputs")
    with ThreadingHTTPServer(("127.0.0.1", 0), server._StudioHandler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}/api/"
        finally:
            http.shutdown()
            thread.join()


def png(size=16):
    data = io.BytesIO()
    Image.new("RGB", (size, size), "green").save(data, "PNG")
    return data.getvalue()


def test_reference():
    reference = bytes.fromhex("c3bcbbb9bdb2c1bbc5bcb9b2b7bbc1b9c0bdbbb6bbbfbab6c0bebabdbfbfb9bec0c0bab7b4c0c3c2bebfb7b9c2c4c0bababcbdb2a9b5acaac0b9aaa5b6b4a5a0")
    result = RenderEngine().render(parse_spec(SCENE))
    with Image.open(io.BytesIO(result.image_bytes)) as image:
        actual = image.convert("L").resize((8, 8)).tobytes()
    def matches(data):
        return max(abs(a - b) for a, b in zip(data, reference, strict=True)) <= 3
    assert matches(actual)
    assert not matches(bytes([reference[0] - 4]) + reference[1:])


def test_benchmark(capsys):
    import json
    from toporender.cli import main
    assert main(["bench", "--json", "--size", "192", "--quality", "fast"]) == 0
    runs = json.loads(capsys.readouterr().out)["runs"]
    assert not runs["cold"]["hits"]
    assert runs["warm"]["hits"] == ["dem", "geometry", "lighting", "shade"]
    assert runs["export"]["peak_mib"] > 0


def test_studio_files(api, tmp_path, monkeypatch):
    for name, content in [("x.jpg", png()), ("x.exe", png()), ("x.png", png()[:20]), ("x.png", b"")]:
        assert requests.post(api+"upload", data=content, headers={"X-Filename": name}).status_code == 400
    with pytest.raises(ValueError):
        storage.upload(io.BytesIO(png()), "incomplete.png", 999)
    monkeypatch.setattr(storage, "MAX_PIXELS", 300)
    assert requests.post(api+"upload", data=png(20), headers={"X-Filename": "x.png"}).status_code == 400
    assert not list((tmp_path/"uploads").iterdir())
    upload = requests.post(api+"upload", data=png(), headers={"X-Filename": "../x.png"}).json()
    assert upload["width"] == 16
    path = storage.Path(upload["path"])
    link = path.with_name("link.png")
    outside = tmp_path / "outside.png"
    outside.write_bytes(png())
    link.symlink_to(outside)
    for bad in (outside, link, tmp_path/"missing.png"):
        data = {"dem": {"source": "file", "path": str(bad)}}
        assert requests.post(api+"preview", json=data).status_code == 400
    assert requests.post(api+"render", json={"style": {"overlay_path": str(link)}}).status_code == 400
    preview = requests.post(api+"preview", json=dict(SCENE, style={"overlay_path": str(path)}))
    assert preview.ok
    assert float(preview.headers["X-Elevation-Min-M"]) < float(preview.headers["X-Elevation-Max-M"])


def test_solar_preview_reports_position_and_night_lighting(api):
    spec = {**SCENE, "solar": {
        "enabled": True, "latitude": 69.65, "longitude": 18.96,
        "local_date": "2024-12-21", "local_time": "12:00", "timezone": "Europe/Oslo",
    }}
    response = requests.post(api + "preview", json=spec)
    assert response.ok
    assert response.headers["X-Solar-Above-Horizon"] == "false"
    assert float(response.headers["X-Solar-Elevation"]) < 0
    assert response.headers["X-Solar-Azimuth"]
    assert response.headers["X-Solar-Latitude"] == "69.650000"
    assert response.headers["X-Solar-Longitude"] == "18.960000"
    assert requests.post(api + "preview", json={**SCENE, "solar": {
        "enabled": True, "local_date": "2024-12-21", "local_time": "12:00",
    }}).status_code == 400


def test_geotiff(tmp_path, monkeypatch):
    import rasterio
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    path = tmp_path/"input.tif"
    with rasterio.open(path, "w", driver="GTiff", count=1, dtype="float32", width=16, height=16,
                       transform=rasterio.transform.from_origin(10, 20, 1, 1)) as out:
        out.write(np.ones((16, 16), dtype="float32"), 1)
    raw = path.read_bytes()
    assert storage.upload(io.BytesIO(raw), "x.tif", len(raw))["width"] == 16
    assert storage.upload(io.BytesIO(raw), "x.tiff", len(raw), storage.DEM_FORMATS)["width"] == 16


def test_dem_and_overlay_upload_formats(api):
    png = io.BytesIO()
    Image.new("RGBA", (8, 8), "blue").save(png, "PNG")
    png_data = png.getvalue()

    for name in ("terrain.tif", "terrain.tiff", "terrain.png"):
        content = png_data
        if name.endswith((".tif", ".tiff")):
            tif = io.BytesIO()
            Image.new("I;16", (8, 8), 1000).save(tif, "TIFF")
            content = tif.getvalue()
        response = requests.post(api + "dem/upload", data=content,
                                 headers={"X-Filename": name})
        assert response.status_code == 200, response.text

    assert requests.post(api + "dem/upload", data=png_data,
                         headers={"X-Filename": "terrain.jpg"}).status_code == 400

    jpg = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(jpg, "JPEG")
    for name in ("overlay.png", "overlay.jpg", "overlay.jpeg", "overlay.webp",
                 "overlay.tif", "overlay.tiff"):
        content = jpg.getvalue()
        if name.endswith(".png"):
            content = png_data
        elif name.endswith(".webp"):
            webp = io.BytesIO()
            Image.new("RGB", (8, 8), "red").save(webp, "WEBP")
            content = webp.getvalue()
        elif name.endswith((".tif", ".tiff")):
            tif = io.BytesIO()
            Image.new("RGB", (8, 8), "red").save(tif, "TIFF")
            content = tif.getvalue()
        response = requests.post(api + "overlay/upload", data=content,
                                 headers={"X-Filename": name})
        assert response.status_code == 200, response.text


def test_multiband_tiff_is_rendered_as_dem(tmp_path):
    import rasterio

    for band_count in (3, 4):
        path = tmp_path / f"rgb_{band_count}.tiff"
        with rasterio.open(path, "w", driver="GTiff", count=band_count,
                           dtype="uint8", width=16, height=16) as out:
            for band in range(1, band_count + 1):
                values = np.full((16, 16), 40 * band, dtype="uint8")
                out.write(values, band)

        spec = parse_spec({
            "dem": {"source": "file", "path": str(path)},
            "render": {"long_side": 16, "quality": "fast"},
        })
        result = RenderEngine().render(spec, fmt="png", use_cache=False)
        assert result.image_bytes.startswith(b"\x89PNG")


def test_cartographic_overlay_matches_preview_and_geotiff(tmp_path):
    import rasterio
    from affine import Affine

    source, output = tmp_path / "cartographic-source.tif", tmp_path / "cartographic-output.tif"
    elevation = np.repeat((np.arange(24, dtype=np.float32) * 100)[:, None], 24, axis=1)
    elevation[10, 10] = -9999
    transform = Affine(10, 0, 500000, 0, -10, 400000)
    with rasterio.open(source, "w", driver="GTiff", width=24, height=24, count=1,
                       dtype="float32", crs="EPSG:32610", transform=transform,
                       nodata=-9999) as dataset:
        dataset.write(elevation, 1)
    spec = parse_spec({
        "dem": {"source": "file", "path": str(source)},
        "cartography": {"contours_enabled": True, "contour_interval_m": 1200,
                        "scale_bar_enabled": True, "north_arrow_enabled": True,
                        "grid_enabled": True, "grid_interval": 60,
                        "grid_crs": "EPSG:32610", "labels_enabled": True,
                        "line_color": "#00FF00"},
        "render": {"long_side": 24, "quality": "fast"},
    })
    engine = RenderEngine()
    preview = engine.render(spec, fmt="png")
    engine.render_geotiff(spec, output)

    with Image.open(io.BytesIO(preview.image_bytes)) as rendered:
        preview_rgb = np.asarray(rendered.convert("RGB"))
    with rasterio.open(output) as dataset:
        exported_rgb = np.moveaxis(dataset.read((1, 2, 3)), 0, 2)
        assert dataset.crs.to_string() == "EPSG:32610"
        assert not dataset.dataset_mask()[10, 10]
    assert np.array_equal(preview_rgb, exported_rgb)
    assert ((preview_rgb[:, :, 1] > preview_rgb[:, :, 0] + 100) &
            (preview_rgb[:, :, 1] > preview_rgb[:, :, 2] + 100)).any()


def test_geotiff_export_api_requires_reference_and_serves_raster(api, tmp_path):
    import rasterio
    from affine import Affine

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    source = uploads / "source.tif"
    transform = Affine(30, 4, 500000, 3, -30, 4100000)
    values = np.full((32, 32), 100, dtype=np.float32)
    values[14:16, 14:16] = -9999
    with rasterio.open(source, "w", driver="GTiff", count=1, dtype="float32", width=32, height=32,
                       crs="EPSG:32610", transform=transform, nodata=-9999) as dataset:
        dataset.write(values, 1)

    spec = {"dem": {"source": "file", "path": str(source)},
            "render": {"long_side": 32, "quality": "fast"}, "output_format": "geotiff"}
    preview = requests.post(api + "preview", json=spec)
    assert preview.headers["X-Georeferenced"] == "true"
    result = requests.post(api + "render", json=spec)
    assert result.status_code == 200
    metadata = result.json()
    assert metadata["format"] == "geotiff"
    download = requests.get(api[:-5] + metadata["url"])
    assert download.headers["Content-Type"] == "image/tiff"
    with rasterio.MemoryFile(download.content) as memory_file, memory_file.open() as dataset:
        assert dataset.crs.to_string() == "EPSG:32610"
        assert dataset.transform == transform
        assert not (dataset.dataset_mask()[14:16, 14:16] > 0).any()
    image = uploads / "unreferenced.png"
    image.write_bytes(png(32))
    invalid = dict(spec, dem={"source": "file", "path": str(image)})
    assert requests.post(api + "render", json=invalid).status_code == 400
    invalid["output_format"] = "unknown"
    assert requests.post(api + "render", json=invalid).status_code == 400


def test_vector_upload_and_clip_are_applied_to_geotiff(api, tmp_path):
    import json
    import rasterio
    from affine import Affine

    source = tmp_path / "source.tif"
    with rasterio.open(source, "w", driver="GTiff", count=1, dtype="float32", width=16, height=16,
                       crs="EPSG:4326", transform=Affine(1, 0, 0, 0, -1, 16)) as dataset:
        dataset.write(np.full((16, 16), 100, dtype=np.float32), 1)
    dem_asset = requests.post(api + "upload", data=source.read_bytes(),
                              headers={"X-Filename": "source.tif"}).json()
    polygon = {"type": "Polygon", "coordinates": [[[4, 4], [12, 4], [12, 12],
                                                       [4, 12], [4, 4]],
                                                      [[6, 6], [6, 10], [10, 10], [10, 6], [6, 6]]]}
    payload = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
               "features": [{"type": "Feature", "properties": {}, "geometry": polygon}]}
    imported = requests.post(api + "vector/upload", data=json.dumps(payload),
                             headers={"X-Filename": "district.geojson"})
    assert imported.status_code == 200
    assert imported.json()["feature_count"] == 1
    terrain = {"dem": {"source": "file", "path": dem_asset["path"]},
               "render": {"long_side": 16, "quality": "fast"}}
    base_preview = requests.post(api + "preview", json=terrain)
    outline_preview = requests.post(api + "preview", json={**terrain,
        "vector": {"path": imported.json()["path"], "enabled": True}})
    assert base_preview.status_code == outline_preview.status_code == 200
    assert base_preview.content != outline_preview.content

    result = requests.post(api + "render", json={
        "dem": {"source": "file", "path": dem_asset["path"]},
        "vector": {"path": imported.json()["path"], "enabled": True, "clip": True},
        "render": {"long_side": 16, "quality": "fast"},
        "output_format": "geotiff",
    })
    assert result.status_code == 200
    response = requests.get(api[:-5] + result.json()["url"])
    with rasterio.MemoryFile(response.content) as memory_file, memory_file.open() as dataset:
        mask = dataset.dataset_mask()
        assert mask.any()
        assert not mask.all()
        assert not mask[1, 1]
        assert mask[5, 5]
        assert not mask[7:9, 7:9].any()

    failed = requests.post(api + "vector/upload", data=b"not geojson",
                           headers={"X-Filename": "bad.geojson"})
    assert failed.status_code == 400

    outside = {"type": "Polygon", "coordinates": [[[20, 4], [24, 4], [24, 8],
                                                       [20, 8], [20, 4]]]}
    payload["features"][0]["geometry"] = outside
    no_intersection = requests.post(api + "vector/upload", data=json.dumps(payload),
                                    headers={"X-Filename": "outside.geojson"}).json()
    rejected = requests.post(api + "preview", json={
        "dem": {"source": "file", "path": dem_asset["path"]},
        "vector": {"path": no_intersection["path"], "clip": True},
        "render": {"long_side": 16, "quality": "fast"},
    })
    assert rejected.status_code == 400
    assert "interseção" in rejected.json()["error"]


def test_export_budget_and_cache(api, tmp_path, monkeypatch):
    monkeypatch.setenv("TOPORENDER_RAM_MB", "640")
    monkeypatch.setenv("TOPORENDER_CACHE_MB", "32")
    assert requests.post(api+"render", json={"render": {"long_side": 4096}}).status_code == 400
    result = requests.post(api+"render", json=SCENE).json()
    output = api[:-5]+result["url"]
    assert requests.get(output).content.startswith(b"\x89PNG")
    (tmp_path/"tiles").mkdir()
    (tmp_path/"tiles"/"x.png").write_bytes(png())
    assert requests.get(api+"storage").json()["tiles"] > 0
    assert requests.post(api+"tiles/clear").status_code == 400
    assert requests.post(api+"tiles/clear", headers={"X-Confirm": "tiles"}).json()["tiles"] == 0
    assert requests.get(output).ok
    assert requests.get(api+"jobs/unknown").json() == {}
    assert requests.post(api+"cancel/unknown").ok
    assert requests.post(api+"render", json=SCENE, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403


def test_byte_limit(monkeypatch):
    cache = Cache(20)
    cache.put("a", np.zeros(12, dtype="uint8"))
    cache.put("b", np.zeros(10, dtype="uint8"))
    assert cache.used == 10 and cache.get("a") is None
    cache.put("b", np.zeros(100))
    assert cache.used == 0
    cache.clear()
    monkeypatch.setenv("TOPORENDER_CACHE_MB", "-1")
    with pytest.raises(ValueError):
        budgets()


def test_queue():
    q = Queue()
    order = []
    def worker(job):
        try:
            with q.slot(job):
                order.append(job.key)
        except Cancelled:
            order.append("cancelled")
    with q.slot(Job("active", False, None)) as active:
        for name in ("old", "new", "export"):
            threading.Thread(target=worker, args=(Job(name, name != "export", "A"),)).start()
            with q.condition:
                assert q.condition.wait_for(lambda: name in q.jobs, 3)
        q.cancel("active")
        with pytest.raises(Cancelled):
            active.checkpoint(2)
        with pytest.raises(ValueError):
            with q.slot(active):
                pass
    with q.condition:
        assert q.condition.wait_for(lambda: not q.jobs, 3)
    assert [x for x in order if x != "cancelled"] == ["export", "new"]
    assert order.count("cancelled") == 1


def test_tiles(tmp_path, monkeypatch):
    monkeypatch.setattr(dem, "APP_HOME", tmp_path)
    monkeypatch.setattr(dem.time, "sleep", lambda _: None)
    resp = requests.Response()
    resp.status_code = 200
    resp._content = b"invalid"
    monkeypatch.setattr(dem._get_session(), "get", lambda *a, **kw: resp)
    with pytest.raises(RuntimeError):
        dem._download_tile(1, 0, 0)
    assert not list(tmp_path.rglob("*.tmp"))
    resp._content = png(dem.TILE_SIZE)
    path = dem._download_tile(1, 0, 0)
    path.write_bytes(png(10))
    assert dem._download_tile(1, 0, 0).read_bytes() == resp.content
    resp.status_code = 503
    assert dem._download_tile(1, 0, 0) == path


def test_estimate_terrarium_tiles_for_known_bbox(tmp_path, monkeypatch):
    monkeypatch.setattr(dem, "APP_HOME", tmp_path)
    estimate_tiles = getattr(dem, "estimate_terrarium_tiles", None)
    assert callable(estimate_tiles)

    result = estimate_tiles((0.0, 0.0, 1.0, 1.0), 128)

    assert result.zoom == 8
    assert result.tile_count == 4
    assert result.downloadable is True
    assert result.estimated_bytes is None


def test_estimate_terrarium_rejects_invalid_bbox_and_excessive_area():
    estimate_tiles = getattr(dem, "estimate_terrarium_tiles", None)
    assert callable(estimate_tiles)
    for bbox in (
        (1.0, 0.0, 0.0, 1.0),
        (0.0, -86.0, 1.0, 0.0),
        None,
        ("invalid", 0.0, 1.0, 1.0),
        (float("nan"), 0.0, 1.0, 1.0),
    ):
        with pytest.raises(ValueError):
            estimate_tiles(bbox, 128)
    for resolution in (True, 128.0):
        with pytest.raises(ValueError):
            estimate_tiles((0.0, 0.0, 1.0, 1.0), resolution)

    oversized = estimate_tiles((-100.0, -60.0, 100.0, 60.0), 8192)
    assert oversized.tile_count > dem.MAX_TILES
    assert oversized.downloadable is False


def test_estimate_terrarium_storage_uses_zoom_samples_then_cache_median(tmp_path, monkeypatch):
    from PIL import Image

    cache = tmp_path / "tiles"
    zoom_tile = cache / "8" / "128" / "127.png"
    fallback_tile = cache / "7" / "64" / "63.png"
    zoom_tile.parent.mkdir(parents=True)
    fallback_tile.parent.mkdir(parents=True)
    Image.new("RGB", (dem.TILE_SIZE, dem.TILE_SIZE), "green").save(zoom_tile)
    monkeypatch.setattr(dem, "APP_HOME", tmp_path)

    zoom_estimate = dem.estimate_terrarium_tiles((0.0, 0.0, 1.0, 1.0), 128)
    assert zoom_estimate.estimated_bytes == zoom_tile.stat().st_size * 4

    zoom_tile.unlink()
    Image.new("RGB", (dem.TILE_SIZE, dem.TILE_SIZE), "blue").save(fallback_tile)
    fallback_estimate = dem.estimate_terrarium_tiles((0.0, 0.0, 1.0, 1.0), 128)
    assert fallback_estimate.estimated_bytes == fallback_tile.stat().st_size * 4


def test_load_terrarium_reuses_tile_plan_and_preserves_spatial_reference(tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(dem, "APP_HOME", tmp_path)
    bbox = (0.0, 0.0, 1.0, 1.0)
    plan = dem._terrarium_tile_plan(bbox, 128)
    tx0, ty0, tx1, ty1 = plan.tiles
    for tile_y in range(ty0, ty1 + 1):
        for tile_x in range(tx0, tx1 + 1):
            path = tmp_path / "tiles" / str(plan.zoom) / str(tile_x) / f"{tile_y}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (dem.TILE_SIZE, dem.TILE_SIZE), "green").save(path)

    grid = dem.load_terrarium_dem(bbox, 128)
    assert grid.spatial_ref.crs == "EPSG:3857"
    assert grid.spatial_ref.width == grid.elev.shape[1]
    assert grid.spatial_ref.height == grid.elev.shape[0]
    assert grid.core_shape == (128, 128)
    with pytest.raises(ValueError, match="limite de tiles"):
        dem.load_terrarium_dem((-100.0, -60.0, 100.0, 60.0), 8192)


def test_tile_estimate_api_validates_payload(api):
    result = requests.post(api + "tiles/estimate", json={"bbox": [0, 0, 1, 1], "long_side": 128})
    assert result.status_code == 200
    assert result.json() == {"zoom": 8, "tile_count": 4, "estimated_bytes": None, "downloadable": True}
    for payload in (
        {"bbox": [1, 0, 0, 1], "long_side": 128},
        {"bbox": [0, 0, 1, 1], "long_side": 9000},
        {"bbox": [0, 0, 1, 1], "long_side": 128, "path": "/etc/passwd"},
    ):
        response = requests.post(api + "tiles/estimate", json=payload)
        assert response.status_code == 400
        assert "/etc/passwd" not in response.text


def test_terrarium_preview_tile_returns_color_relief(api, tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(dem, "APP_HOME", tmp_path)
    cache = tmp_path / "tiles" / "3" / "4"
    cache.mkdir(parents=True)
    relief = np.zeros((dem.TILE_SIZE, dem.TILE_SIZE, 3), dtype=np.uint8)
    relief[:, :, 0] = np.arange(dem.TILE_SIZE, dtype=np.uint8)
    relief[:, :, 1] = 128
    Image.fromarray(relief).save(cache / "2.png")

    response = requests.get(api[:-5] + "/api/tiles/preview/3/4/2.png")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "image/png"
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.size == (dem.TILE_SIZE, dem.TILE_SIZE)
        assert len(image.convert("RGB").getcolors(dem.TILE_SIZE ** 2)) > 1

    invalid = requests.get(api[:-5] + "/api/tiles/preview/3/8/0.png")
    assert invalid.status_code == 400
    traversal = requests.get(api[:-5] + f"/api/tiles/preview/{tmp_path}/tile.png")
    assert traversal.status_code == 400
    assert str(tmp_path) not in traversal.text


def test_http_rejections(api):
    for method in (requests.get, requests.post):
        assert method(api+"catalog", headers={"Host":"outside.invalid"}).status_code == 403
    assert requests.post(api+"render", json=[]).status_code == 400
    assert requests.post(api+"preview", json=SCENE, headers={"X-Job":"bad id"}).status_code == 400
    assert requests.get(api+"files/a.txt").status_code == 400
    assert requests.get(api+"files/missing.png").status_code == 404
    assert requests.post(api+"missing").status_code == 404
    assert requests.get(api+"missing").status_code == 404


def test_static_modules(api):
    for asset in ("state", "controls", "api", "preview", "viewport", "app", "history", "projects", "settings", "scene", "compare", "map", "altitude"):
        assert requests.get(api[:-4]+asset+".js").ok


def test_projects_api(api, tmp_path):
    scene = {"render": {"long_side": 192, "quality": "fast"}, "floor": {"mode": "ocean"}}
    saved = requests.post(api+"projects/save", json={"name":"Serra", "spec":scene,
                          "ui":{"exportRes":4096}, "thumbnail":""})
    assert saved.status_code == 200
    project = saved.json()
    archive = requests.get(api[:-4]+project["url"].lstrip("/")).content
    opened = requests.post(api+"projects/open", data=archive,
                           headers={"X-Filename":"serra.toporender"})
    assert opened.status_code == 200
    assert opened.json()["name"] == "Serra"
    assert opened.json()["spec"]["floor"]["mode"] == "ocean"
    assert opened.json()["ui"]["exportRes"] == 4096
    assert opened.json()["id"] != project["id"]
    assert requests.get(api+"projects").json()[0]["name"] == "Serra"
    assert requests.get(api+"projects").json()[0]["available"] is True
    invalid = requests.post(api+"projects/open", data=b"invalid", headers={"X-Filename":"invalid.toporender"})
    assert invalid.status_code == 400
    assert requests.post(api+"projects/save", json={"thumbnail":"x"*1024*1024,
                          "spec":scene}).status_code == 400
    missing = {"dem":{"source":"file","path":str(tmp_path/"removed.png")}}
    assert requests.post(api+"projects/validate", json={"spec":missing}).status_code == 400
    assert requests.post(api+"projects/validate", json={"spec":scene}).json() == {"ok":True}
    assert requests.get(api+"status").json()["ram_mib"] > 0
    assert requests.get(api+"projects/"+"0"*24).status_code == 404


def test_status_and_static_asset_fallbacks(api, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "WEB_DIR", tmp_path)
    assert requests.get(api[:-4]+"app.js").status_code == 404
    monkeypatch.setattr(server, "MAX_JSON_BYTES", 8)
    assert requests.post(api+"projects/validate", data=b'{"spec":{}}').status_code == 400
    monkeypatch.setattr(server.Path, "read_text", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError()))
    status = server._runtime_status()
    assert status["ram_mib"] is None
    assert status["cpu_percent"] is None


def test_project_api_hides_unexpected_failures(api, monkeypatch):
    def fail_create(*_args, **_kwargs):
        raise RuntimeError("private detail")
    monkeypatch.setattr(server.projects, "create", fail_create)
    response = requests.post(api+"projects/save", json={"spec":SCENE})
    assert response.status_code == 500
    assert response.json() == {"error":"Falha ao processar solicitação"}


def test_cancel_export(api, tmp_path, monkeypatch):
    engine = server._StudioHandler.engine
    original = engine.render
    def cancel_after_encode(*args, **kwargs):
        result = original(*args, **kwargs)
        assert requests.get(api+"jobs/export").json()["stage"] == "Codificação"
        assert requests.post(api+"cancel/export").ok
        return result
    monkeypatch.setattr(engine, "render", cancel_after_encode)
    response = requests.post(api+"render", json=SCENE, headers={"X-Job":"export"})
    assert response.status_code == 409
    assert not list((tmp_path/"outputs").iterdir())
    monkeypatch.setattr(engine, "render", original)
    assert requests.post(api+"preview", json=SCENE).ok


def test_cache_pressure(monkeypatch):
    monkeypatch.setenv("TOPORENDER_CACHE_MB", "1")
    engine = RenderEngine()
    for side in (192, 256, 128):
        spec = parse_spec({"render":{"long_side":side, "quality":"fast"},
                           "light":{"cast_shadows":False, "bounce_intensity":0}})
        assert engine.render(spec).image_bytes
        assert engine.cache.used <= 1048576
    engine.clear_cache()
    assert engine.cache.used == 0


def test_cli_paths(tmp_path, capsys):
    import json
    from toporender.cli import main
    scene = tmp_path/"scene.json"
    image = tmp_path/"map.png"
    image.write_bytes(png())
    scene.write_text(json.dumps(dict(SCENE, light={"shadow_blur":0.8}, style={"overlay_path":str(image)})))
    target = tmp_path/"out.png"
    assert main(["render", str(scene), "-o", str(target)]) == 0
    assert json.loads(capsys.readouterr().out)["output"] == str(target)
    assert main(["bench", "--size", "128"]) == 0
    assert "relight" in capsys.readouterr().out


def test_gpkg_layer_selection(api, tmp_path):
    import json
    from pathlib import Path
    import fiona
    path = tmp_path / "layers.gpkg"
    for layer in ["A", "B & espaços"]:
        with fiona.open(path, "w", driver="GPKG", layer=layer, crs="EPSG:3857",
                        schema={"geometry": "Point", "properties": {}}) as output:
            output.write({"geometry": {"type": "Point", "coordinates": [1000, 0]}, "properties": {}})
    body = path.read_bytes()
    headers = {"X-Filename": path.name}
    listing = requests.post(api + "vector/layers", data=body, headers=headers)
    assert listing.json()["layers"] == ["A", "B & espaços"]
    for index in [None, "-1", "2", "bad"]:
        choice = {} if index is None else {"X-Vector-Layer": index}
        assert requests.post(api + "vector/upload", data=body, headers=headers | choice).status_code == 400
    result = requests.post(api + "vector/upload", data=body, headers=headers | {"X-Vector-Layer": "1"})
    assert result.status_code == 200, result.text
    geometry = json.loads(Path(result.json()["path"]).read_bytes())["features"][0]["geometry"]
    assert geometry["coordinates"][0] == pytest.approx(0.00898315, abs=1e-7)


def test_vector_module_and_parts(api):
    import json
    import shapefile
    module = requests.get(api.replace("/api/", "/vector-files.js"))
    assert module.status_code == 200 and "importFiles" in module.text
    parts = {key: io.BytesIO() for key in ("shp", "shx", "dbf")}
    with shapefile.Writer(**parts, shapeType=shapefile.POINT) as writer:
        writer.field("name", "C")
        writer.point(1, 2)
        writer.record("A")
    body = b"".join(part.getvalue() for part in parts.values())
    sizes = {"." + key: len(file.getvalue()) for key, file in parts.items()}
    headers = {"X-Filename": "area.shp", "X-Shape-Parts": json.dumps(sizes)}
    result = requests.post(api + "vector/upload", data=body, headers=headers)
    assert result.json()["feature_count"] == 1
    headers["Sec-Fetch-Site"] = "cross-site"
    assert requests.post(api + "vector/layers", data=body, headers=headers).status_code == 403
