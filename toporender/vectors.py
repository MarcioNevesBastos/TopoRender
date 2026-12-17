"""Validated vector import for the Studio."""
from __future__ import annotations

import io
import json
import secrets
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from rasterio.crs import CRS
from rasterio.errors import CRSError, RasterioError
from rasterio.features import geometry_mask, rasterize
from rasterio.warp import transform_geom
from shapely import get_num_coordinates
from shapely.geometry import mapping, shape
from shapely.validation import explain_validity

from . import storage, vector_sources
from .spatial import SpatialReference

MAX_VECTOR_UPLOAD_BYTES = 100 * 1024 ** 2
MAX_VECTOR_EXPANDED_BYTES = 100 * 1024 ** 2
MAX_VECTOR_FEATURES = 50_000
MAX_VECTOR_COORDINATES = 2_000_000


@dataclass(frozen=True)
class VectorUpload:
    path: str
    feature_count: int
    source_crs: str
    counts: dict


def import_vector(stream, length: int, filename: str, layer=None) -> VectorUpload:
    suffix = Path(filename).suffix.lower()
    if suffix not in (".geojson", ".json", ".zip", ".kml", ".kmz", ".gpkg"):
        raise ValueError("Use GeoJSON, Shapefile, KML, KMZ ou GeoPackage")
    payload = _read_payload(stream, length)
    if suffix in (".geojson", ".json"):
        return _save(*_read_geojson(payload))
    return _normalize(*vector_sources.read(payload, suffix, layer, _limits()))


def _limits():
    return vector_sources.Limits(MAX_VECTOR_FEATURES, MAX_VECTOR_COORDINATES, MAX_VECTOR_EXPANDED_BYTES)


def _normalize(items, source):
    return _save([_validated_feature(item, source) for item in items], source)


def list_layers(stream, length, *, describe=False):
    return vector_sources.list_layers(_read_payload(stream, length), describe=describe)


def import_parts(stream, length, header):
    sizes = json.loads(header)
    if not isinstance(sizes, dict) or any(not ext.startswith(".") for ext in sizes):
        raise ValueError("Componentes Shapefile inválidos")
    if any(type(size) is not int or size <= 0 for size in sizes.values()) or sum(sizes.values()) != length:
        raise ValueError("Tamanho de componente inválido")
    names = ["area" + ext for ext in sizes]
    vector_sources.validate_shapefile_parts(sizes, names)
    payload = io.BytesIO(_read_payload(stream, length))
    parts = {ext: payload.read(size) for ext, size in sizes.items()}
    return _normalize(*vector_sources.read_shapefile(None, _limits(), parts))


def _save(features, source):
    canonical = _canonical_geojson(_limit_features(features))
    path = _persist(canonical)
    points = sum(item["geometry"]["type"] in ("Point", "MultiPoint") for item in features)
    counts = {"point": points, "polygon": len(features) - points}
    return VectorUpload(str(path), len(features), source.to_string(), counts)


def _read_payload(stream, length):
    if not 0 < length <= MAX_VECTOR_UPLOAD_BYTES:
        raise ValueError("O vetor excede o limite de 100 MiB")
    chunks, remaining = [], length
    while remaining:
        chunk = stream.read(min(remaining, 1024 ** 2))
        if not chunk:
            raise ValueError("Upload vetorial incompleto")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_geojson(payload: bytes):
    try:
        document = json.loads(payload.decode("utf-8"))
        if not isinstance(document, dict):
            raise ValueError("GeoJSON inválido")
        source = _source_crs(document.get("crs"))
        entries = _geojson_features(document)
        features = [_validated_feature(item, source) for item in entries]
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, TypeError) as exc:
        raise ValueError("GeoJSON inválido ou sem CRS declarado") from exc
    return _limit_features(features), source


def _geojson_features(document):
    if document.get("type") == "FeatureCollection":
        entries = document.get("features")
    elif document.get("type") == "Feature":
        entries = [document]
    else:
        entries = [{"type": "Feature", "geometry": document, "properties": {}}]
    if not isinstance(entries, list) or not entries or len(entries) > MAX_VECTOR_FEATURES:
        raise ValueError("GeoJSON sem feições ou excede o limite")
    return entries


def _source_crs(value):
    if not isinstance(value, dict) or not isinstance(value.get("properties"), dict):
        raise ValueError("GeoJSON sem CRS declarado")
    name = value["properties"].get("name")
    if not name:
        raise ValueError("GeoJSON sem CRS declarado")
    try:
        return CRS.from_user_input(name)
    except (ValueError, TypeError, CRSError, RasterioError) as exc:
        raise ValueError("CRS do vetor inválido") from exc


def _validated_feature(feature, source):
    if not isinstance(feature, dict) or not isinstance(feature.get("geometry"), dict):
        raise ValueError("A feição vetorial não tem geometria")
    try:
        geometry = shape(feature["geometry"])
        _validate_geometry(geometry)
        if source != CRS.from_epsg(4326):
            geometry = shape(transform_geom(source, "EPSG:4326", mapping(geometry)))
        _validate_wgs84(geometry)
    except (ValueError, TypeError, OverflowError, CRSError, RasterioError) as exc:
        raise ValueError(f"Geometria vetorial inválida: {exc}") from exc
    properties = feature.get("properties") or {}
    if not isinstance(properties, dict):
        raise ValueError("Propriedades da feição inválidas")
    return {"type": "Feature", "geometry": mapping(geometry), "properties": properties}


def _validate_geometry(geometry):
    if geometry.is_empty or geometry.geom_type not in (
            "Polygon", "MultiPolygon", "Point", "MultiPoint"):
        raise ValueError("São aceitos somente pontos ou polígonos não vazios")
    if not geometry.is_valid:
        raise ValueError(explain_validity(geometry))
    if geometry.geom_type in ("Polygon", "MultiPolygon") and geometry.area <= 0:
        raise ValueError(explain_validity(geometry))
    if get_num_coordinates(geometry) > MAX_VECTOR_COORDINATES:
        raise ValueError("A geometria excede 2 milhões de coordenadas")


def _validate_wgs84(geometry):
    west, south, east, north = geometry.bounds
    if west < -180 or east > 180 or south < -90 or north > 90:
        raise ValueError("Coordenadas fora dos limites WGS84")
    _validate_geometry(geometry)


def _limit_features(features):
    if not features:
        raise ValueError("O vetor não contém polígonos ou feições")
    return features


def _canonical_geojson(features):
    document = {"type": "FeatureCollection", "crs": {"type": "name",
        "properties": {"name": "EPSG:4326"}}, "features": features}
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _persist(payload):
    if len(payload) > MAX_VECTOR_EXPANDED_BYTES:
        raise ValueError("GeoJSON validado excede 100 MiB")
    root = storage.APP_HOME / "uploads"
    if root.is_symlink():
        raise ValueError("Pasta de uploads inválida")
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{secrets.token_hex(12)}_vector.geojson"
    temporary = target.with_suffix(".part")
    try:
        temporary.write_bytes(payload)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _projected_geometries(path: str, reference: SpatialReference):
    source_path = Path(path)
    if source_path.stat().st_size > MAX_VECTOR_EXPANDED_BYTES:
        raise ValueError("Vetor excede 100 MiB")
    document = json.loads(source_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("GeoJSON inválido")
    source = _source_crs(document.get("crs"))
    entries = _geojson_features(document)
    geometries = []
    for feature in entries:
        geometry = shape(_validated_feature(feature, source)["geometry"])
        if source.to_string() != reference.crs:
            try:
                geometry = shape(transform_geom(source, reference.crs, mapping(geometry)))
            except RasterioError as exc:
                raise ValueError("Não foi possível reprojetar o vetor para o terreno") from exc
        geometries.append(geometry)
    return geometries


def vector_mask(path: str, reference: SpatialReference) -> np.ndarray:
    """Rasterize point locations or polygon interiors on the supplied reference grid."""
    if not path or not Path(path).is_file():
        raise ValueError("O arquivo vetorial não está disponível")
    geometries = _projected_geometries(path, reference)
    if geometries and all(item.geom_type in ("Point", "MultiPoint") for item in geometries):
        mask = rasterize(((mapping(item), 1) for item in geometries),
                         out_shape=(reference.height, reference.width),
                         transform=reference.transform, fill=0,
                         all_touched=True, dtype="uint8").astype(bool)
    else:
        mask = geometry_mask([mapping(item) for item in geometries],
                             out_shape=(reference.height, reference.width), transform=reference.transform,
                             all_touched=False, invert=True)
    if not mask.any():
        raise ValueError("O vetor não tem interseção com o terreno")
    return np.ascontiguousarray(mask)


def _draw_markers(points, reference):
    pixels = rasterize(points, out_shape=(reference.height, reference.width),
                       transform=reference.transform, dtype="uint8")
    radius = min(16, max(4, round(max(pixels.shape) / 256)))
    size = 2 * radius + 1
    disk = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    cv2.dilate(pixels, disk, dst=pixels)
    return pixels


def _split_geometries(geometries):
    points, polygons = [], []
    for item in geometries:
        if item.geom_type in ("Point", "MultiPoint"):
            points.append(mapping(item))
        else:
            polygons.append(item)
    return points, polygons


def vector_outline(path: str, reference: SpatialReference) -> np.ndarray:
    """Draw point markers and polygon edges separately, preserving thin boundaries."""
    if not path or not Path(path).is_file():
        raise ValueError("O arquivo vetorial não está disponível")
    points, polygons = _split_geometries(_projected_geometries(path, reference))
    pixels = _draw_markers(points, reference) if points else None
    if polygons:
        pixels = rasterize((mapping(item.boundary) for item in polygons), out=pixels,
                           out_shape=(reference.height, reference.width),
                           transform=reference.transform, all_touched=True, dtype="uint8")
    if pixels is None or not (pixels.any() or _covers_grid(polygons, reference)):
        raise ValueError("O vetor não tem interseção com o terreno")
    return pixels.view(np.bool_)


def _covers_grid(polygons, reference):
    if not polygons:
        return False
    return geometry_mask([mapping(item) for item in polygons],
                         out_shape=(reference.height, reference.width),
                         transform=reference.transform, invert=True).any()
