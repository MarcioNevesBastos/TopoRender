"""Shared archive checks for vector uploads."""
import io
import zipfile
import zlib
from pathlib import PurePosixPath


def _check_path(entry, nested):
    name = entry.filename
    path = PurePosixPath(name)
    mode = (entry.external_attr >> 16) & 0o170000
    if not name or "\\" in name or ":" in name or path.is_absolute() or ".." in path.parts:
        raise ValueError("Caminho inseguro no ZIP vetorial")
    if mode == 0o120000 or not nested and (len(path.parts) != 1 or entry.is_dir()):
        raise ValueError("Caminho inseguro no ZIP vetorial")
    return name


def _check_size(entry):
    if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError("Compactação ou criptografia não suportada")
    if entry.file_size > 1024 ** 2 and entry.file_size > 100 * max(entry.compress_size, 1):
        raise ValueError("Taxa de compressão do ZIP vetorial é excessiva")


def checked_names(entries, limit, nested=False):
    if len(entries) > 256 or sum(entry.file_size for entry in entries) > limit:
        raise ValueError("Limite de arquivos ou 100 MiB descompactados excedido")
    for entry in entries:
        _check_size(entry)
    names = [_check_path(item, nested) for item in entries]
    if len(set(name.casefold() for name in names)) != len(names):
        raise ValueError("ZIP vetorial contém arquivos duplicados")
    return names


def read_kmz(payload, limit):
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = checked_names(archive.infolist(), limit, nested=True)
            documents = [name for name in names if name.lower().endswith(".kml")]
            if len(documents) != 1:
                raise ValueError("O KMZ precisa conter exatamente um KML")
            return archive.read(documents[0])
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise ValueError("KMZ inválido") from exc
