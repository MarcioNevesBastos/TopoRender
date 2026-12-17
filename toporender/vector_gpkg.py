"""Read ordinary GeoPackage feature tables with bounded, read-only SQLite queries."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile

import shapely
from shapely.geometry import mapping


def _authorize(action, _table, _column, database, origin):
    if origin or database not in (None, "main"):
        return sqlite3.SQLITE_DENY
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


@contextmanager
def _package(payload):
    if not payload.startswith(b"SQLite format 3\0") or payload[68:72] not in (b"GPKG", b"GP10", b"GP11"):
        raise ValueError("Assinatura GeoPackage inválida")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "source.gpkg"
        path.write_bytes(payload)
        try:
            with closing(sqlite3.connect(path.as_uri() + "?immutable=1&mode=ro", uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.set_progress_handler(lambda: 1, 2_000_000)
                db.set_authorizer(_authorize)
                yield db
        except (sqlite3.Error, shapely.errors.GEOSException) as exc:
            raise ValueError("GeoPackage inválido ou ilegível") from exc


def _identifier(name):
    if not isinstance(name, str) or not name or len(name) > 512 or "\0" in name:
        raise ValueError("Nome de camada ou coluna inválido")
    return '"' + name.replace('"', '""') + '"'


def _layers(db):
    names = [row[0] for row in db.execute(
        "SELECT table_name FROM gpkg_contents WHERE data_type='features' ORDER BY table_name LIMIT 257")]
    if not 1 <= len(names) <= 256:
        raise ValueError("O GeoPackage deve conter de 1 a 256 camadas vetoriais")
    for name in names:
        _identifier(name)
    return names


def list_layers(payload, *, describe=False):
    with _package(payload) as db:
        names = _layers(db)
        if not describe:
            return names
        empty = [index for index, name in enumerate(names)
                 if db.execute(f"SELECT 1 FROM {_identifier(name)} LIMIT 1").fetchone() is None]
        return {"layers": names, "empty": empty}


def _select(names, index):
    if index is None and len(names) == 1:
        return names[0]
    if not str(index).isdecimal() or int(index) >= len(names):
        raise ValueError("Selecione uma camada vetorial válida")
    return names[int(index)]


def _metadata(db, name):
    rows = db.execute("SELECT column_name, srs_id FROM gpkg_geometry_columns WHERE table_name=? LIMIT 2",
                      (name,)).fetchall()
    if len(rows) != 1:
        raise ValueError("Camada sem coluna de geometria única")
    column, srid = rows[0]
    row = db.execute("SELECT definition FROM gpkg_spatial_ref_sys WHERE srs_id=?", (srid,)).fetchone()
    if not row or not isinstance(row[0], str) or row[0].lower() in ("", "undefined"):
        raise ValueError("Camada sem CRS definido")
    return column, srid, row[0]


def _geometry(data, srid):
    if not isinstance(data, bytes) or len(data) < 13 or data[:3] != b"GP\0":
        raise ValueError("Geometria GeoPackage inválida")
    flags = data[3]
    endian = "little" if flags & 1 else "big"
    if flags > 9 or int.from_bytes(data[4:8], endian, signed=True) != srid:
        raise ValueError("Geometria vazia, estendida ou com CRS inconsistente")
    offset = 8 + (0, 32, 48, 48, 64)[flags >> 1]
    return shapely.from_wkb(data[offset:])


def read_layer(payload, index, limit, coordinates):
    with _package(payload) as db:
        name = _select(_layers(db), index)
        column, srid, wkt = _metadata(db, name)
        table = _identifier(name)
        rows = db.execute(f"SELECT * FROM {table} LIMIT ?", (limit + 1,))
        fields = [item[0] for item in rows.description]
        return _features(rows, fields, (column, srid), limit, coordinates), wkt


def _features(rows, fields, geometry, limit, coordinates):
    column, srid = geometry
    features = []
    for row in rows:
        if len(features) >= limit:
            raise ValueError("GeoPackage excede o limite de feições")
        props = dict(zip(fields, row))
        shape = _geometry(props.pop(column, None), srid)
        coordinates -= shapely.get_num_coordinates(shape)
        if coordinates < 0:
            raise ValueError("GeoPackage excede o limite de coordenadas")
        attributes = {k: v for k, v in props.items() if not isinstance(v, bytes)}
        features.append({"geometry": mapping(shape), "properties": attributes})
    return features
