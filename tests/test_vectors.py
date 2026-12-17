import io
import json
import warnings
import zipfile
from datetime import date
from pathlib import Path

import pytest
import shapefile
from affine import Affine

from toporender import storage
from toporender.spatial import SpatialReference
from toporender import vectors
from toporender.vectors import import_vector, vector_mask, vector_outline


def _shape_components(include_prj=True):
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON) as writer:
        writer.field("name", "C")
        writer.poly([[(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]])
        writer.record("sample")
    components = {"district.shp": shp.getvalue(), "district.shx": shx.getvalue(),
                  "district.dbf": dbf.getvalue()}
    if include_prj:
        from rasterio.crs import CRS
        components["district.prj"] = CRS.from_epsg(4326).to_wkt().encode()
    return components


def _zip_bytes(components):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for name, data in components.items():
            output.writestr(name, data)
    return archive.getvalue()


def _geojson(geometry, crs="EPSG:4326"):
    payload = {"type": "FeatureCollection",
               "features": [{"type": "Feature", "properties": {}, "geometry": geometry}]}
    if crs:
        payload["crs"] = {"type": "name", "properties": {"name": crs}}
    return json.dumps(payload).encode()


def test_geojson_polygon_holes_reproject_to_wgs84(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    geometry = {"type": "Polygon", "coordinates": [
        [[0, 0], [1000, 0], [1000, 1000], [0, 1000], [0, 0]],
        [[400, 400], [400, 600], [600, 600], [600, 400], [400, 400]],
    ]}
    payload = {"type": "FeatureCollection", "crs": {"type": "name",
                "properties": {"name": "EPSG:3857"}},
               "features": [{"type": "Feature", "properties": {"name": "sample"},
                             "geometry": geometry}]}
    body = json.dumps(payload).encode()

    imported = import_vector(io.BytesIO(body), len(body), "areas.geojson")
    canonical = json.loads(Path(imported.path).read_text())
    output_geometry = canonical["features"][0]["geometry"]
    reference = SpatialReference("EPSG:3857", Affine(100, 0, 0, 0, -100, 1000), 10, 10)
    mask = vector_mask(imported.path, reference)

    assert imported.feature_count == 1
    assert imported.source_crs == "EPSG:3857"
    assert abs(output_geometry["coordinates"][0][1][0] - 0.008983) < 0.00001
    assert mask.shape == (10, 10)
    assert mask.sum() == 96
    assert not mask[4:6, 4:6].any()


def test_shapefile_zip_requires_prj_and_validates_all_files(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    components = _shape_components()
    missing_prj = _zip_bytes({name: data for name, data in components.items() if not name.endswith(".prj")})
    inferred = import_vector(io.BytesIO(missing_prj), len(missing_prj), "district.zip")
    assert inferred.source_crs == "EPSG:4326"

    body = _zip_bytes(components)
    imported = import_vector(io.BytesIO(body), len(body), "district.zip")

    assert imported.feature_count == 1
    assert imported.source_crs == "EPSG:4326"
    assert Path(imported.path).parent == tmp_path / "uploads"
    assert Path(imported.path).is_file()
    bad_crs = _zip_bytes({**components, "district.prj": b"not a CRS"})
    with pytest.raises(ValueError, match="Shapefile ZIP inválido"):
        import_vector(io.BytesIO(bad_crs), len(bad_crs), "district.zip")


def test_point_shapefile_without_prj_is_imported(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POINT) as writer:
        writer.field("NM_NOME", "C")
        writer.point(-68.5, 2.5)
        writer.record("Cidade Teste")
    body = _zip_bytes({
        "cidade.shp": shp.getvalue(),
        "cidade.shx": shx.getvalue(),
        "cidade.dbf": dbf.getvalue(),
    })

    imported = import_vector(io.BytesIO(body), len(body), "cidade.zip")
    document = json.loads(Path(imported.path).read_text())
    assert imported.feature_count == 1
    assert imported.source_crs == "EPSG:4326"
    assert document["features"][0]["geometry"]["type"] == "Point"
    assert document["features"][0]["properties"]["NM_NOME"] == "Cidade Teste"


def test_shapefile_date_properties_are_normalized_as_iso8601(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON) as writer:
        writer.field("surv_date", "D")
        writer.poly([[(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]])
        writer.record(date(2025, 6, 14))
    components = {"district.shp": shp.getvalue(), "district.shx": shx.getvalue(),
                  "district.dbf": dbf.getvalue()}
    from rasterio.crs import CRS
    components["district.prj"] = CRS.from_epsg(4326).to_wkt().encode()
    body = _zip_bytes(components)

    imported = import_vector(io.BytesIO(body), len(body), "district.zip")
    document = json.loads(Path(imported.path).read_text(encoding="utf-8"))

    assert document["features"][0]["properties"]["surv_date"] == "2025-06-14"


def test_reject_invalid_polygon_and_missing_geojson_crs(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [1, 0],
                                                        [0, 1], [0, 0]]]}
    missing_crs = _geojson({"type": "Polygon", "coordinates": [[[0, 0], [1, 0],
                                                                    [1, 1], [0, 0]]]}, None)
    for body in (_geojson(bowtie), missing_crs):
        with pytest.raises(ValueError, match="inválid|CRS"):
            import_vector(io.BytesIO(body), len(body), "bad.geojson")
    missing_geometry = {"type": "FeatureCollection", "crs": {"type": "name",
                       "properties": {"name": "EPSG:4326"}}, "features": [
                           {"type": "Feature", "properties": {}, "geometry": None}]}
    body = json.dumps(missing_geometry).encode()
    with pytest.raises(ValueError, match="geometria"):
        import_vector(io.BytesIO(body), len(body), "missing.geojson")
    empty_crs = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": ""}},
                 "features": [{"type": "Feature", "properties": {},
                               "geometry": missing_geometry["features"][0]["geometry"]}]}
    body = json.dumps(empty_crs).encode()
    with pytest.raises(ValueError, match="CRS"):
        import_vector(io.BytesIO(body), len(body), "empty-crs.geojson")
    assert not (tmp_path / "uploads").exists()


def test_vector_mask_rejects_empty_intersection(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    geometry = {"type": "Polygon", "coordinates": [[[10, 10], [11, 10], [11, 11],
                                                        [10, 11], [10, 10]]]}
    body = _geojson(geometry)
    imported = import_vector(io.BytesIO(body), len(body), "outside.geojson")
    reference = SpatialReference("EPSG:4326", Affine(0.1, 0, 0, 0, -0.1, 1), 10, 10)

    with pytest.raises(ValueError, match="interseção"):
        vector_mask(imported.path, reference)


def test_vector_upload_rejects_truncated_stream_without_creating_asset(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)

    with pytest.raises(ValueError, match="incompleto"):
        import_vector(io.BytesIO(b"{}"), 3, "short.geojson")
    with pytest.raises(ValueError, match="GeoJSON|Shapefile"):
        import_vector(io.BytesIO(b"{}"), 2, "unexpected.png")
    assert not (tmp_path / "uploads").exists()


def test_vector_zip_rejects_traversal_duplicate_and_compression_bomb(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    valid = _shape_components()
    traversal = _zip_bytes({"../district.shp": valid["district.shp"]})
    duplicate_file = io.BytesIO()
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Duplicate name:.*")
        with zipfile.ZipFile(duplicate_file, "w") as archive:
            archive.writestr("district.shp", valid["district.shp"])
            archive.writestr("district.shp", valid["district.shp"])
    bomb = _zip_bytes({"district.shp": b"A" * (2 * 1024 * 1024)})

    for body in (traversal, duplicate_file.getvalue(), bomb):
        with pytest.raises(ValueError):
            import_vector(io.BytesIO(body), len(body), "hostile.zip")
    assert not (tmp_path / "uploads").exists()


def test_geojson_accepts_single_feature_and_geometry_objects(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
    feature = {"type": "Feature", "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
               "properties": {}, "geometry": geometry}
    polygon = {**geometry, "crs": feature["crs"]}

    imported_feature = import_vector(io.BytesIO(json.dumps(feature).encode()),
                                     len(json.dumps(feature).encode()), "one.json")
    encoded_polygon = json.dumps(polygon).encode()
    imported_polygon = import_vector(io.BytesIO(encoded_polygon), len(encoded_polygon), "bare.geojson")

    assert imported_feature.feature_count == imported_polygon.feature_count == 1


def test_geojson_rejects_bad_documents_crs_and_coordinate_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    geometry = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
    cases = [b"{", b"\xff", json.dumps([]).encode(),
             _geojson(geometry, "invalid-crs"), _geojson(geometry, "")]
    outside = {"type": "Polygon", "coordinates": [[[200, 0], [201, 0], [201, 1],
                                                        [200, 1], [200, 0]]]}
    cases[-1] = _geojson(outside)
    for body in cases:
        with pytest.raises(ValueError):
            import_vector(io.BytesIO(body), len(body), "bad.geojson")

    bad_properties = {"type": "Feature", "properties": ["unsafe"], "geometry": geometry}
    body = json.dumps({"type": "FeatureCollection", "crs": {"type": "name",
        "properties": {"name": "EPSG:4326"}}, "features": [bad_properties]}).encode()
    with pytest.raises(ValueError, match="Propriedades"):
        import_vector(io.BytesIO(body), len(body), "bad.geojson")
    nonpolygon = {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}
    body = _geojson(nonpolygon)
    with pytest.raises(ValueError, match="somente pontos ou polígonos"):
        import_vector(io.BytesIO(body), len(body), "point.geojson")
    with pytest.raises(ValueError, match="limite"):
        import_vector(io.BytesIO(b""), vectors.MAX_VECTOR_UPLOAD_BYTES + 1, "large.geojson")
    assert not (tmp_path / "uploads").exists()


def test_vector_coordinate_limit_and_empty_feature_collection(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    monkeypatch.setattr(vectors, "MAX_VECTOR_COORDINATES", 4)
    body = _geojson({"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1],
                                                              [0, 1], [0, 0]]]})
    with pytest.raises(ValueError, match="coordenadas"):
        import_vector(io.BytesIO(body), len(body), "many.geojson")
    empty = {"type": "FeatureCollection", "crs": {"type": "name",
             "properties": {"name": "EPSG:4326"}}, "features": []}
    body = json.dumps(empty).encode()
    with pytest.raises(ValueError, match="feições"):
        import_vector(io.BytesIO(body), len(body), "empty.geojson")
    many = {"type": "FeatureCollection", "crs": {"type": "name",
            "properties": {"name": "EPSG:4326"}}, "features": [{}] * (vectors.MAX_VECTOR_FEATURES + 1)}
    body = json.dumps(many).encode()
    with pytest.raises(ValueError, match="feições"):
        import_vector(io.BytesIO(body), len(body), "too-many.geojson")
    assert not (tmp_path / "uploads").exists()


def test_vector_outline_and_storage_failures_are_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    body = _geojson({"type": "Polygon", "coordinates": [[[2, 2], [8, 2], [8, 8],
                                                              [2, 8], [2, 2]]]})
    imported = import_vector(io.BytesIO(body), len(body), "district.geojson")
    reference = SpatialReference("EPSG:4326", Affine(1, 0, 0, 0, -1, 10), 10, 10)
    outline = vector_outline(imported.path, reference)
    assert outline.any() and not outline.all()

    outside = SpatialReference("EPSG:4326", Affine(1, 0, 20, 0, -1, 10), 10, 10)
    with pytest.raises(ValueError, match="interseção"):
        vector_outline(imported.path, outside)
    with pytest.raises(ValueError, match="não está disponível"):
        vector_outline(str(tmp_path / "absent.geojson"), reference)

    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 1)
    with pytest.raises(ValueError, match="100 MiB"):
        import_vector(io.BytesIO(body), len(body), "district.geojson")

    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 100 * 1024 ** 2)
    alternate_home = tmp_path / "linked-home"
    alternate_home.mkdir()
    outside_dir = tmp_path / "outside-uploads"
    outside_dir.mkdir()
    (alternate_home / "uploads").symlink_to(outside_dir, target_is_directory=True)
    monkeypatch.setattr(storage, "APP_HOME", alternate_home)
    with pytest.raises(ValueError, match="Pasta de uploads"):
        import_vector(io.BytesIO(body), len(body), "district.geojson")
    assert not list(outside_dir.iterdir())


def test_vector_mask_rejects_oversized_canonical_file(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    body = _geojson({"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1],
                                                              [0, 1], [0, 0]]]})
    imported = import_vector(io.BytesIO(body), len(body), "district.geojson")
    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 1)
    reference = SpatialReference("EPSG:4326", Affine(0.1, 0, 0, 0, -0.1, 1), 10, 10)

    with pytest.raises(ValueError, match="100 MiB"):
        vector_mask(imported.path, reference)


def test_vector_mask_rejects_missing_and_malformed_saved_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    reference = SpatialReference("EPSG:4326", Affine(0.1, 0, 0, 0, -0.1, 1), 10, 10)
    with pytest.raises(ValueError, match="não está disponível"):
        vector_mask(str(tmp_path / "missing.geojson"), reference)
    path = tmp_path / "malformed.geojson"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="GeoJSON inválido"):
        vector_mask(str(path), reference)


def test_vector_zip_limits_components_and_feature_count(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    components = _shape_components()
    extra_file = _zip_bytes({**components, "notes.txt": b"ignored"})
    wrong_stem = _zip_bytes({"other.shp": components["district.shp"],
        **{name: data for name, data in components.items() if not name.endswith(".shp")}})
    for body in (extra_file, wrong_stem, b"not a zip"):
        with pytest.raises(ValueError):
            import_vector(io.BytesIO(body), len(body), "invalid.zip")

    oversized_parts = _zip_bytes(components)
    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 10)
    with pytest.raises(ValueError, match="descompactados"):
        import_vector(io.BytesIO(oversized_parts), len(oversized_parts), "large.zip")

    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 100 * 1024 ** 2)
    monkeypatch.setattr(vectors, "MAX_VECTOR_FEATURES", 0)
    with pytest.raises(ValueError, match="50 mil"):
        import_vector(io.BytesIO(_zip_bytes(components)), len(_zip_bytes(components)), "many.zip")
    assert not (tmp_path / "uploads").exists()


def test_vector_zip_with_no_records_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON) as writer:
        writer.field("name", "C")
    from rasterio.crs import CRS
    components = {"empty.shp": shp.getvalue(), "empty.shx": shx.getvalue(),
                  "empty.dbf": dbf.getvalue(), "empty.prj": CRS.from_epsg(4326).to_wkt().encode()}
    body = _zip_bytes(components)

    with pytest.raises(ValueError, match="não contém polígonos"):
        import_vector(io.BytesIO(body), len(body), "empty.zip")
    assert not (tmp_path / "uploads").exists()


def test_shapefile_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    files = _shape_components()
    body = b"".join(files.values())
    sizes = {Path(k).suffix: len(v) for k, v in files.items()}
    result = vectors.import_parts(io.BytesIO(body), len(body), json.dumps(sizes))
    zipped = _zip_bytes(files)
    expected = import_vector(io.BytesIO(zipped), len(zipped), "a.zip")
    assert Path(result.path).read_bytes() == Path(expected.path).read_bytes()
    for invalid in ({}, {**sizes, ".dbf": -1}, {**sizes, ".shp": 2}, {**sizes, ".txt": 1}):
        with pytest.raises(ValueError):
            vectors.import_parts(io.BytesIO(body), len(body), json.dumps(invalid))


def _kml(content):
    return f'<kml xmlns="http://www.opengis.net/kml/2.2"><Folder><Placemark>{content}</Placemark></Folder></kml>'.encode()


@pytest.mark.parametrize("suffix", ["kml", "kmz"])
def test_new_vector_kml(tmp_path, monkeypatch, suffix):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    point = '<Point><coordinates>-45,12,100</coordinates></Point>'
    xml = _kml(f'<MultiGeometry>{point}{point}</MultiGeometry>')
    body = xml if suffix == "kml" else _zip_bytes({"doc.kml": xml, "img/a.png": b"x"})
    info = import_vector(io.BytesIO(body), len(body), "map." + suffix)
    geom = json.loads(Path(info.path).read_bytes())["features"][0]["geometry"]
    assert geom == {"type": "MultiPoint", "coordinates": [[-45, 12]] * 2}


@pytest.mark.parametrize("xml", [
    b"<kml>", b"<!DOCTYPE kml [<!ENTITY x 'a'>]><kml/>", _kml("<NetworkLink/>"),
    _kml("<LineString/>"), _kml("<Folder>" * 70 + "</Folder>" * 70),
    _kml("<Point><coordinates>nan,1</coordinates></Point>"),
    _kml("<Point/>"), _kml("<Polygon/>"), _kml("<Polygon><outerBoundaryIs/></Polygon>"),
    _kml("<MultiGeometry><Polygon/><Point/></MultiGeometry>"), _kml(""),
])
def test_new_vector_invalid_xml(xml):
    with pytest.raises(ValueError):
        import_vector(io.BytesIO(xml), len(xml), "bad.kml")


def test_new_vector_kmz_archive_validation(monkeypatch):
    for files in [{"a.kml": b"", "b.kml": b""}, {"../a.kml": b""}, {"a.png": b"123"},
                  {"a.kml": b"1", "A.KML": b"2"}]:
        data = _zip_bytes(files)
        with pytest.raises(ValueError):
            import_vector(io.BytesIO(data), len(data), "archive.kmz")
    with pytest.raises(ValueError):
        import_vector(io.BytesIO(b"abc"), 3, "bad.kmz")
    monkeypatch.setattr(vectors, "MAX_VECTOR_EXPANDED_BYTES", 1)
    data = _zip_bytes({"a.kml": b"12"})
    with pytest.raises(ValueError, match="descompactados"):
        import_vector(io.BytesIO(data), len(data), "bad.kmz")


def test_new_vector_polygon_roundtrip(tmp_path, monkeypatch):
    from toporender import projects
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    outer = "0,0 8,0 8,8 0,8 0,0"
    inner = "2,2 2,4 4,4 4,2 2,2"
    polygon = "".join(f"<{kind}BoundaryIs><LinearRing><coordinates>{coords}</coordinates>"
                      f"</LinearRing></{kind}BoundaryIs>" for kind, coords in [("outer", outer), ("inner", inner)])
    xml = _kml(f"<Polygon>{polygon}</Polygon>")
    info = import_vector(io.BytesIO(xml), len(xml), "shape.kml")
    saved = projects.create("KML", {"vector": {"path": info.path, "enabled": True, "clip": True}})
    body = projects.get_project(saved["id"]).read_bytes()
    restored = projects.load(io.BytesIO(body), len(body), saved["filename"])["spec"]["vector"]
    reference = SpatialReference("EPSG:4326", Affine(1, 0, 0, 0, -1, 10), 10, 10)
    assert restored["clip"] and vector_mask(restored["path"], reference).sum() == 60
    assert vector_outline(restored["path"], reference).any()
    monkeypatch.setattr(vectors, "MAX_VECTOR_FEATURES", 0)
    with pytest.raises(ValueError, match="limite"):
        import_vector(io.BytesIO(xml), len(xml), "shape.kml")


def test_gpkg_invalid_source():
    for data in [b"abc", b"SQLite format 3\0" + bytes(52) + b"GPKG"]:
        with pytest.raises(ValueError):
            vectors.list_layers(io.BytesIO(data), len(data))


def test_new_vector_kml_limits_and_unknown_parts(monkeypatch):
    point = "<Point><coordinates>1,2</coordinates></Point>"
    unknown = _kml(f"<MultiGeometry>{point}<Unknown/></MultiGeometry>")
    with pytest.raises(ValueError):
        import_vector(io.BytesIO(unknown), len(unknown), "bad.kml")
    monkeypatch.setattr(vectors, "MAX_VECTOR_COORDINATES", 1)
    data = _kml(f"<MultiGeometry>{point}{point}</MultiGeometry>")
    with pytest.raises(ValueError, match="coordenadas"):
        import_vector(io.BytesIO(data), len(data), "many.kml")


def test_gpkg_rejects_views(tmp_path):
    import sqlite3
    from contextlib import closing
    path = tmp_path / "invalid.gpkg"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA application_id=1196444487")
        db.execute("CREATE VIEW gpkg_contents AS SELECT 'x' AS table_name, 'features' AS data_type")
    body = path.read_bytes()
    with pytest.raises(ValueError):
        vectors.list_layers(io.BytesIO(body), len(body))


def test_gpkg_polygon_and_limits(tmp_path, monkeypatch):
    import fiona
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    file = tmp_path / "polygon.gpkg"
    schema = {"geometry": "Polygon", "properties": {"label": "str"}}
    ring = [(1, 1), (1, 5), (5, 5), (5, 1), (1, 1)]
    with fiona.open(file, "w", driver="GPKG", schema=schema, crs="EPSG:4326") as dst:
        dst.write({"geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {"label": "A"}})
    data = file.read_bytes()
    result = import_vector(io.BytesIO(data), len(data), file.name)
    assert json.loads(Path(result.path).read_bytes())["features"][0]["properties"]["label"] == "A"
    monkeypatch.setattr(vectors, "MAX_VECTOR_COORDINATES", 4)
    with pytest.raises(ValueError, match="coordenadas"):
        import_vector(io.BytesIO(data), len(data), file.name)
    monkeypatch.setattr(vectors, "MAX_VECTOR_FEATURES", 0)
    with pytest.raises(ValueError, match="feições"):
        import_vector(io.BytesIO(data), len(data), file.name)


def test_gpkg_without_crs_or_features(tmp_path):
    import fiona
    import sqlite3
    from contextlib import closing
    path = tmp_path / "no_crs.gpkg"
    with fiona.open(path, "w", driver="GPKG", schema={"geometry": "Point", "properties": {}}):
        pass
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE gpkg_spatial_ref_sys SET definition='undefined'")
        db.commit()
        raw = path.read_bytes()
        with pytest.raises(ValueError, match="CRS"):
            import_vector(io.BytesIO(raw), len(raw), path.name)
        db.execute("DELETE FROM gpkg_contents")
        db.commit()
        raw = path.read_bytes()
        with pytest.raises(ValueError, match="camadas"):
            vectors.list_layers(io.BytesIO(raw), len(raw))


def test_new_vector_corrupt_archive_and_xml_limits():
    from toporender import vector_archive, vector_kml
    entry = zipfile.ZipInfo("doc.kml")
    entry.file_size = entry.compress_size = 10
    entry.flag_bits = 1
    with pytest.raises(ValueError, match="criptografia"):
        vector_archive.checked_names([entry], 100, True)
    entry.flag_bits = 0
    entry.external_attr = 0o120000 << 16
    with pytest.raises(ValueError, match="inseguro"):
        vector_archive.checked_names([entry], 100, True)
    with pytest.raises(ValueError, match="16 MiB"):
        vector_kml.read_kml(bytes(16 * 1024 ** 2 + 1), 1, 1)
    with pytest.raises(ValueError, match="longa"):
        vector_kml.read_kml(_kml("<Point><coordinates>" + "1"*130 + "</coordinates></Point>"), 1, 1)


@pytest.mark.parametrize("encoding", [b"UTF-8", b"\xff"])
def test_shapefile_bundle_encoding(tmp_path, monkeypatch, encoding):
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    files = _shape_components()
    files["district.cpg"] = encoding
    data = b"".join(files.values())
    sizes = {Path(name).suffix: len(value) for name, value in files.items()}
    result = vectors.import_parts(io.BytesIO(data), len(data), json.dumps(sizes))
    assert result.feature_count == 1
    for bad in [{"shp": 1}, {".dbf": 1}]:
        with pytest.raises(ValueError):
            vectors.import_parts(io.BytesIO(b"x"), 1, json.dumps(bad))


def test_gpkg_rejects_malformed_geometry():
    from toporender import vector_gpkg
    for blob in (None, b"GP\0" + bytes(12), b"GP\0\x10" + bytes(12)):
        with pytest.raises(ValueError):
            vector_gpkg._geometry(blob, 4326)
    with pytest.raises(ValueError):
        vector_gpkg._identifier("bad\0layer")
