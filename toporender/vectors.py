"""Validated GeoJSON and zipped Shapefile import for the Studio."""
from __future__ import annotations

import io
import json
import secrets
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath

import numpy as np
import shapefile
from rasterio.crs import CRS
from rasterio.errors import CRSError, RasterioError
from rasterio.features import geometry_mask, rasterize
from rasterio.warp import transform_geom
from shapely.geometry import mapping, shape
from shapely.validation import explain_validity

from . import storage
from .spatial import SpatialReference

MAX_VECTOR_UPLOAD_BYTES = 100 * 1024 ** 2
MAX_VECTOR_EXPANDED_BYTES = 100 * 1024 ** 2
MAX_VECTOR_FEATURES = 50_000
MAX_VECTOR_COORDINATES = 2_000_000
_SHAPE_PARTS = {".shp", ".shx", ".dbf", ".prj", ".cpg"}


@dataclass(frozen=True)
class VectorUpload:
    path: str
    feature_count: int
    source_crs: str


def import_vector(stream, length: int, filename: str) -> VectorUpload:
    """Validate and persist a GeoJSON or zipped Shapefile in canonical WGS84."""
    suffix = Path(filename).suffix.lower()
    if suffix not in (".geojson", ".json", ".zip"):
        raise ValueError("Use GeoJSON ou Shapefile compactado em ZIP")
    if not 0 < length <= MAX_VECTOR_UPLOAD_BYTES:
        raise ValueError("O vetor excede o limite de 100 MiB")
    payload = _read_payload(stream, length)
    features, source = _read_geojson(payload) if suffix != ".zip" else _read_shapefile(payload)
    canonical = _canonical_geojson(features)
    path = _persist(canonical)
    return VectorUpload(str(path), len(features), source.to_string())


def _read_payload(stream, length):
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


def _read_shapefile(payload: bytes):
    try:
        components = _zip_components(payload)
        if ".prj" in components:
            source = CRS.from_wkt(components[".prj"].decode("utf-8-sig"))
        else:
            source = _infer_missing_shapefile_crs(components)
        encoding = _shapefile_encoding(components)
        reader = shapefile.Reader(
            shp=io.BytesIO(components[".shp"]),
            shx=io.BytesIO(components[".shx"]),
            dbf=io.BytesIO(components[".dbf"]),
            encoding=encoding,
        )
        if reader.numRecords > MAX_VECTOR_FEATURES:
            raise ValueError("Shapefile excede 50 mil feições")
        features = [_shape_record(record, source) for record in reader.iterShapeRecords()]
    except CRSError as exc:
        raise ValueError("Shapefile ZIP inválido ou sem .prj") from exc
    except ValueError:
        raise
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, OSError,
            shapefile.ShapefileException, CRSError, RasterioError) as exc:
        raise ValueError("Shapefile ZIP inválido ou sem .prj") from exc
    return _limit_features(features), source


def _shapefile_encoding(components):
    cpg = components.get(".cpg")
    if cpg:
        try:
            name = cpg.decode("ascii").strip().lower()
        except UnicodeDecodeError:
            name = ""
        encodings = {
            "utf-8": "utf-8",
            "utf8": "utf-8",
            "1252": "cp1252",
            "ansi 1252": "cp1252",
            "iso88591": "latin-1",
            "65001": "utf-8",
        }
        if name in encodings:
            return encodings[name]
    return "latin-1"


def _infer_missing_shapefile_crs(components):
    reader = shapefile.Reader(
        shp=io.BytesIO(components[".shp"]),
        shx=io.BytesIO(components[".shx"]),
        dbf=io.BytesIO(components[".dbf"]),
    )
    bounds = reader.bbox
    if not bounds or len(bounds) < 4:
        raise ValueError("Não foi possível identificar o CRS do Shapefile")
    west, south, east, north = bounds
    if west >= -180 and east <= 180 and south >= -90 and north <= 90:
        return CRS.from_epsg(4326)
    raise ValueError("Shapefile sem .prj e com coordenadas projetadas não suportadas")


def _zip_components(payload):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        entries = archive.infolist()
        parts, names = _read_zip_parts(archive, entries)
    _validate_shapefile_parts(parts, names)
    return parts


def _read_zip_parts(archive, entries):
    names = [_safe_zip_name(entry) for entry in entries]
    if len(set(name.casefold() for name in names)) != len(names):
        raise ValueError("ZIP vetorial contém arquivos duplicados")
    if sum(entry.file_size for entry in entries) > MAX_VECTOR_EXPANDED_BYTES:
        raise ValueError("Arquivos Shapefile excedem 100 MiB descompactados")
    for entry in entries:
        _safe_zip_size(entry)
    parts = {Path(name).suffix.lower(): archive.read(entry)
             for name, entry in zip(names, entries, strict=True)}
    return parts, names


def _validate_shapefile_parts(parts, names):
    if not {".shp", ".shx", ".dbf"} <= parts.keys() or len(parts) != len(names):
        raise ValueError("Shapefile precisa conter .shp, .shx e .dbf")
    stems = {Path(name).stem.casefold() for name in names}
    if len(stems) != 1 or set(parts) - _SHAPE_PARTS:
        raise ValueError("Componentes Shapefile inválidos")


def _safe_zip_name(entry):
    name = entry.filename
    path = PurePosixPath(name)
    mode = entry.external_attr >> 16
    if (not name or "\\" in name or ":" in name or path.is_absolute()
            or ".." in path.parts or len(path.parts) != 1 or entry.is_dir()
            or (mode & 0o170000) == 0o120000):
        raise ValueError("Caminho inseguro no ZIP vetorial")
    return name


def _safe_zip_size(entry):
    if entry.file_size > 1024 ** 2 and entry.file_size / max(entry.compress_size, 1) > 100:
        raise ValueError("Taxa de compressão do ZIP vetorial é excessiva")


def _shape_record(record, source):
    properties = {
        key: value.isoformat() if isinstance(value, date) else value
        for key, value in record.record.as_dict().items()
    }
    return _validated_feature({"geometry": record.shape.__geo_interface__, "properties": properties}, source)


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
    if geometry.geom_type in ("Point", "MultiPoint"):
        return
    polygons = [geometry] if geometry.geom_type == "Polygon" else geometry.geoms
    count = sum(len(polygon.exterior.coords) + sum(len(ring.coords) for ring in polygon.interiors)
                for polygon in polygons)
    if count > MAX_VECTOR_COORDINATES:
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


def vector_outline(path: str, reference: SpatialReference) -> np.ndarray:
    """Rasterize point locations or polygon boundaries on the same grid."""
    if not path or not Path(path).is_file():
        raise ValueError("O arquivo vetorial não está disponível")
    geometries = _projected_geometries(path, reference)
    if geometries and all(item.geom_type in ("Point", "MultiPoint") for item in geometries):
        outline = rasterize(((mapping(item), 1) for item in geometries),
                            out_shape=(reference.height, reference.width), transform=reference.transform,
                            fill=0, all_touched=True, dtype="uint8").astype(bool)
    else:
        outline = rasterize(((mapping(item.boundary), 1) for item in geometries),
                            out_shape=(reference.height, reference.width), transform=reference.transform,
                            fill=0, all_touched=True, dtype="uint8").astype(bool)
    if not outline.any() and not any(geometry_mask([mapping(item)],
            out_shape=(reference.height, reference.width), transform=reference.transform,
            invert=True).any() for item in geometries):
        raise ValueError("O polígono não tem interseção com o terreno")
    return np.ascontiguousarray(outline)
