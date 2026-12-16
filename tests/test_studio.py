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
    assert requests.post(api+"preview", json=dict(SCENE, style={"overlay_path": str(path)})).ok


def test_geotiff(tmp_path, monkeypatch):
    import rasterio
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    path = tmp_path/"input.tif"
    with rasterio.open(path, "w", driver="GTiff", count=1, dtype="float32", width=16, height=16,
                       transform=rasterio.transform.from_origin(10, 20, 1, 1)) as out:
        out.write(np.ones((16, 16), dtype="float32"), 1)
    raw = path.read_bytes()
    assert storage.upload(io.BytesIO(raw), "x.tif", len(raw))["width"] == 16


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
    for asset in ("state", "controls", "api", "preview", "viewport", "app", "history", "projects", "settings", "scene", "compare"):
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
