"""Decode source formats into feature dictionaries and a source CRS."""
import io
import struct
import zipfile
from datetime import date
from pathlib import Path
from typing import NamedTuple

import shapefile
from rasterio.crs import CRS
from rasterio.errors import CRSError, RasterioError

from . import vector_archive, vector_gpkg, vector_kml
from .vector_gpkg import list_layers as list_layers

_SHAPE_PARTS = {".shp", ".shx", ".dbf", ".prj", ".cpg"}


class Limits(NamedTuple):
    features: int
    coordinates: int
    expanded: int


def read(payload, suffix, layer, limits):
    if suffix == ".zip":
        return read_shapefile(payload, limits)
    if suffix == ".gpkg":
        items, wkt = vector_gpkg.read_layer(payload, layer, limits.features, limits.coordinates)
        return items, CRS.from_wkt(wkt)
    if suffix == ".kmz":
        payload = vector_archive.read_kmz(payload, limits.expanded)
    return vector_kml.read_kml(payload, limits.features, limits.coordinates), CRS.from_epsg(4326)


def read_shapefile(payload, limits, parts=None):
    try:
        components = parts or _zip_components(payload, limits.expanded)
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
        if reader.numRecords > limits.features:
            raise ValueError("Shapefile excede 50 mil feições")
        features = [_shape_record(record) for record in reader.iterShapeRecords()]
    except CRSError as exc:
        raise ValueError("Shapefile ZIP inválido ou sem .prj") from exc
    except ValueError:
        raise
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, OSError,
            shapefile.ShapefileException, struct.error, IndexError, RasterioError) as exc:
        raise ValueError("Shapefile ZIP inválido ou sem .prj") from exc
    return features, source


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


def _zip_components(payload, expanded):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        entries = archive.infolist()
        parts, names = _read_zip_parts(archive, entries, expanded)
    validate_shapefile_parts(parts, names)
    return parts


def _read_zip_parts(archive, entries, expanded):
    names = vector_archive.checked_names(entries, expanded)
    parts = {Path(name).suffix.lower(): archive.read(entry)
             for name, entry in zip(names, entries, strict=True)}
    return parts, names


def validate_shapefile_parts(parts, names):
    if not {".shp", ".shx", ".dbf"} <= parts.keys() or len(parts) != len(names):
        raise ValueError("Shapefile precisa conter .shp, .shx e .dbf")
    stems = {Path(name).stem.casefold() for name in names}
    if len(stems) != 1 or set(parts) - _SHAPE_PARTS:
        raise ValueError("Componentes Shapefile inválidos")


def _shape_record(record):
    properties = {
        key: value.isoformat() if isinstance(value, date) else value
        for key, value in record.record.as_dict().items()
    }
    return {"geometry": record.shape.__geo_interface__, "properties": properties}
