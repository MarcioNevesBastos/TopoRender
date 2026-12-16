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
