import numpy as np
import requests

from test_studio import api  # noqa: F401


def test_offline_geometry(api):
    body = b"<kml><Placemark><Point><coordinates>1,2</coordinates></Point></Placemark></kml>"
    uploaded = requests.post(api + "vector/upload", data=body, headers={"X-Filename": "a.kml"}).json()
    url = api + "vector/geometry"
    data = {"path": uploaded["path"]}
    assert requests.post(url, json=data).json() == [{"type": "Point", "coordinates": [1, 2]}]
    for path in ["/etc/passwd", "../data.geojson", None, "a" * 24 + "_vector.geojson"]:
        assert requests.post(url, json={"path":path}).status_code == 400
    assert requests.post(url, json=data, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
    for name in ["leaflet.js", "leaflet.css", "vector-map.js", "vector-view.js"]:
        assert requests.get(api[:-4] + name).status_code == 200


def test_dem_mapping_metadata(api):
    import rasterio
    from affine import Affine
    for expected in [True, False]:
        with rasterio.MemoryFile() as source:
            transform = Affine.translation(5, 4) @ Affine.scale(.1, -.1)
            with source.open(driver="GTiff", height=16, width=16, count=1, dtype="uint8",
                             crs="EPSG:4326" if expected else None, transform=transform) as dataset:
                dataset.write(np.ones((16, 16), dtype=np.uint8), 1)
            info = requests.post(api + "dem/upload", data=source.read(), headers={"X-Filename":"a.tif"}).json()
            assert info["georeferenced"] is expected


def test_project_vector_view():
    from toporender.projects import _safe_ui

    assert _safe_ui({"vectorView": True})["vectorView"] is True
    assert "vectorView" not in _safe_ui({"vectorView": "osm"})
