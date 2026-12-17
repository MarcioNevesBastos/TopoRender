"""Studio-owned files. The CLI retains its local path semantics."""
import secrets
from pathlib import Path
from PIL import Image

from .config import APP_HOME


FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP",
           ".tif": "TIFF", ".tiff": "TIFF"}
DEM_FORMATS = {".tif": "TIFF", ".tiff": "TIFF", ".png": "PNG"}
OVERLAY_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG",
                   ".webp": "WEBP", ".tif": "TIFF", ".tiff": "TIFF"}
MAX_UPLOAD_BYTES = 512 * 1024 ** 2
MAX_VECTOR_BYTES = 100 * 1024 ** 2
MAX_PIXELS = 64_000_000


def validate_paths(spec):
    root = APP_HOME / "uploads"
    assets = ((spec.dem.path, set(FORMATS)), (spec.style.overlay_path, set(FORMATS)),
              (spec.vector.path, {".geojson"}))
    assets += tuple((layer.path, {".geojson"}) for layer in spec.layers)
    for value, formats in assets:
        _validate_asset(root, value, formats)


def _validate_asset(root, value, formats):
    if not value:
        return
    path = Path(value)
    if path.parent != root or root.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Use um arquivo enviado ao Studio")
    if path.suffix.lower() not in formats:
        raise ValueError("Arquivo não permitido")
    if path.suffix.lower() == ".geojson" and path.stat().st_size > MAX_VECTOR_BYTES:
        raise ValueError("Vetor excede 100 MiB")


def _dimensions(width, height):
    if width * height > MAX_PIXELS:
        raise ValueError("A imagem excede 64 milhões de pixels")
    return dict(width=width, height=height)


def _inspect(path, expected):
    if expected == "TIFF":
        import rasterio
        from .dem import _geotiff_reference
        with rasterio.open(path, driver="GTiff") as src:
            dims = _dimensions(src.width, src.height)
            dims["georeferenced"] = _geotiff_reference(src, src.width, src.height) is not None
            for _, window in src.block_windows(1):
                src.read(1, window=window)
            return dims
    with Image.open(path, formats=[expected]) as image:
        dims = _dimensions(*image.size)
        image.verify()
    with Image.open(path, formats=[expected]) as image:
        image.load()
    return dims


def _copy(stream, dest, remaining):
    with dest.open("xb") as file:
        while remaining:
            chunk = stream.read(min(remaining, 1024 ** 2))
            if not chunk:
                raise ValueError("Upload incompleto")
            file.write(chunk)
            remaining -= len(chunk)


def upload(stream, name, length, allowed_formats=None):
    formats = FORMATS if allowed_formats is None else allowed_formats
    suffix = Path(name).suffix.lower()
    expected = formats.get(suffix)
    if not expected:
        raise ValueError("Formato de arquivo não permitido")
    if not 0 < length <= MAX_UPLOAD_BYTES:
        raise ValueError("Tamanho de arquivo inválido")
    root = APP_HOME / "uploads"
    if root.is_symlink():
        raise ValueError("Pasta inválida")
    root.mkdir(exist_ok=True, parents=True)
    dest = root / f"{secrets.token_hex(12)}_{name}"
    tmp = dest.with_suffix(".part")
    try:
        _copy(stream, tmp, length)
        dims = _inspect(tmp, expected)
        tmp.replace(dest)
        return dict(path=str(dest), name=name, bytes=length, **dims)
    except Exception as exc:
        raise ValueError("Imagem inválida ou incompleta") from exc
    finally:
        tmp.unlink(missing_ok=True)


def _files(group):
    root = APP_HOME / group
    if root.is_symlink():
        return
    for file in root.rglob("*"):
        if file.is_file() and not file.is_symlink():
            yield file


def usage():
    return {group: sum(f.stat().st_size for f in _files(group) if f.exists())
            for group in ("uploads", "outputs", "tiles", "numba")}


def clear_tiles():
    for file in _files("tiles"):
        if file.suffix in (".png", ".tmp"):
            file.unlink(missing_ok=True)
