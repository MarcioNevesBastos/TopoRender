"""Versioned, portable TopoRender project archives."""
from __future__ import annotations

import io
import json
import re
import secrets
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image

from . import VERSION, storage, vectors
from .config import parse_spec
from .layers import MAX_LAYERS

FORMAT_VERSION = 3
VERSIONS = (1, 2, FORMAT_VERSION)
MAX_PROJECT_BYTES = 1024 ** 3
MAX_MANIFEST_BYTES = 4 * 1024 ** 2
MAX_UPLOAD_BYTES = storage.MAX_UPLOAD_BYTES
MAX_PROJECTS = 30
_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


def _root():
    root = storage.APP_HOME / "projects"
    if root.is_symlink():
        raise ValueError("Pasta de projetos inválida")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_name(value):
    raw = str(value).replace("\\", "_").replace("/", "_")
    if raw.lower().endswith(".toporender"):
        raw = raw[:-11]
    name = _NAME.sub("_", raw).strip(" .")[:80]
    return name or "Projeto TopoRender"


def _asset(spec, field, name, files):
    key = "overlay_path" if field == "style" else "path"
    value = spec[field].get(key)
    if not value:
        return
    path = Path(value)
    if (path.parent != storage.APP_HOME / "uploads" or path.is_symlink() or not path.is_file()
            or field == "vector" and path.suffix.lower() != ".geojson"):
        raise ValueError("O projeto usa um recurso que não está disponível no Studio")
    if field == "vector" and path.stat().st_size > vectors.MAX_VECTOR_EXPANDED_BYTES:
        raise ValueError("Vetor excede 100 MiB")
    arcname = f"assets/{name}{path.suffix.lower()}"
    files[arcname] = path.read_bytes()
    spec[field][key] = arcname


def _validate_thumbnail(data):
    if not data:
        return
    if len(data) > 512 * 1024:
        raise ValueError("Miniatura excede 512 KiB")
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG"]) as image:
            if image.width > 320 or image.height > 320:
                raise ValueError("Miniatura excede 320 px")
            image.verify()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Miniatura JPEG inválida") from exc


def _pack_layers(layers, files):
    paths = {}
    total = sum(map(len, files.values()))
    for layer in layers:
        source = layer["path"]
        if source not in paths:
            total += Path(source).stat().st_size
            if total > MAX_PROJECT_BYTES:
                raise ValueError("Projeto excede 1 GiB")
            _asset({"vector": layer}, "vector", f"layer-{len(paths)}", files)
            paths[source] = layer["path"]
        layer["path"] = paths[source]


def create(name, raw_spec, thumbnail=b"", ui=None):
    parsed = parse_spec(raw_spec)
    spec = parsed.to_dict()
    storage.validate_paths(parsed)
    files = {}
    _asset(spec, "dem", "terrain", files)
    _asset(spec, "style", "overlay", files)
    _asset(spec, "vector", "vector", files)
    _pack_layers(spec["layers"], files)
    _validate_thumbnail(thumbnail)
    version = FORMAT_VERSION if parsed.layers else 2
    manifest = json.dumps({"format": version, "app": VERSION, "name": _safe_name(name),
                           "saved_at": datetime.now(timezone.utc).isoformat(), "spec": spec,
                           "ui": _safe_ui(ui)},
                          ensure_ascii=False).encode()
    if len(manifest) > MAX_MANIFEST_BYTES:
        raise ValueError("Manifesto excede 4 MiB")
    if sum(map(len, files.values())) + len(manifest) + len(thumbnail) > MAX_PROJECT_BYTES:
        raise ValueError("Conteúdo do projeto excede o limite")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr("manifest.json", manifest)
        for filename, data in files.items():
            # Repetitive coordinates can exceed the reader's compression ratio guard.
            method = zipfile.ZIP_STORED if len(data) > 1024 ** 2 else zipfile.ZIP_DEFLATED
            archive.writestr(filename, data, compress_type=method)
        if thumbnail:
            archive.writestr("thumbnail.jpg", thumbnail)
    content = out.getvalue()
    if len(content) > MAX_PROJECT_BYTES:
        raise ValueError("Projeto excede 1 GiB")
    project_id = secrets.token_hex(12)
    target = _root() / f"{project_id}.toporender"
    temporary = target.with_suffix(".tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    _trim_recent()
    return {"id": project_id, "name": _safe_name(name), "filename": f"{_safe_name(name)}.toporender",
            "url": f"/api/projects/{project_id}", "saved_at": datetime.now(timezone.utc).isoformat()}


def _read_archive(stream, length):
    if length > MAX_PROJECT_BYTES:
        raise ValueError("Projeto excede 1 GiB")
    if length <= 0:
        raise ValueError("Tamanho de projeto inválido")
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("Projeto incompleto")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        entries = archive.infolist()
        names = _validate_archive_entries(entries)
        return archive, _read_manifest(archive, names), names
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError) as exc:
        raise ValueError("Arquivo .toporender inválido") from exc


def _validate_archive_entries(entries):
    names = {entry.filename for entry in entries}
    if len(entries) > MAX_LAYERS + 4 or len(names) != len(entries):
        raise ValueError("Estrutura de projeto inválida")
    total = 0
    for entry in entries:
        _validate_archive_entry(entry)
        total += entry.file_size
        if total > MAX_PROJECT_BYTES:
            raise ValueError("Conteúdo do projeto excede o limite")
    return names


def _validate_archive_entry(entry):
    path = Path(entry.filename)
    mode = entry.external_attr >> 16
    if path.is_absolute() or ".." in path.parts or (mode & 0o170000) == 0o120000:
        raise ValueError("Caminho inseguro no projeto")
    if entry.flag_bits & 1:
        raise ValueError("Projeto criptografado não é aceito")
    if entry.file_size > MAX_UPLOAD_BYTES + MAX_MANIFEST_BYTES:
        raise ValueError("Conteúdo do projeto excede o limite")
    if entry.filename.endswith(".geojson") and entry.file_size > vectors.MAX_VECTOR_EXPANDED_BYTES:
        raise ValueError("Vetor do projeto excede 100 MiB")
    if entry.file_size > 1024 ** 2 and entry.file_size / max(entry.compress_size, 1) > 100:
        raise ValueError("Taxa de compressão do projeto é excessiva")


def _read_manifest(archive, names):
    if "manifest.json" not in names:
        raise ValueError("Manifesto do projeto ausente")
    info = archive.getinfo("manifest.json")
    if info.file_size > MAX_MANIFEST_BYTES:
        raise ValueError("Manifesto excede o limite")
    manifest = json.loads(archive.read(info))
    if not isinstance(manifest, dict):
        raise ValueError("Manifesto do projeto inválido")
    return manifest


def _restore_asset(archive, manifest, key, filename):
    attr = "overlay_path" if key == "style" else "path"
    value = manifest["spec"].get(key, {}).get(attr)
    if not value:
        return
    if value != filename or value not in archive.namelist():
        raise ValueError("Recurso ausente ou não referenciado no projeto")
    data = archive.read(value)
    if key == "vector":
        info = vectors.import_vector(io.BytesIO(data), len(data), "vector.geojson")
        manifest["vector_counts"] = info.counts
        path = info.path
    else:
        info = storage.upload(io.BytesIO(data), Path(value).name, len(data))
        path = info["path"]
        if key == "dem":
            manifest["georeferenced"] = info.get("georeferenced", False)
    manifest["spec"][key][attr] = path


def load(stream, length, filename):
    archive, manifest, entries = _read_archive(stream, length)
    version = manifest.get("format")
    if version not in VERSIONS or not isinstance(manifest.get("spec"), dict):
        raise ValueError("Versão de projeto não suportada")
    allowed = {"manifest.json", "thumbnail.jpg", "assets/terrain.tif", "assets/terrain.tiff",
               "assets/terrain.png", "assets/overlay.tif", "assets/overlay.tiff", "assets/overlay.png",
               "assets/overlay.jpg", "assets/overlay.jpeg", "assets/overlay.webp"}
    if version == 2:
        allowed.add("assets/vector.geojson")
    parsed = parse_spec(manifest["spec"])
    allowed.update(_layer_entries(parsed.layers, version, entries))
    if entries - allowed:
        raise ValueError("O projeto contém arquivos inesperados")
    thumbnail = archive.read("thumbnail.jpg") if "thumbnail.jpg" in entries else b""
    _validate_thumbnail(thumbnail)
    manifest.pop("vector_counts", None)
    manifest.pop("georeferenced", None)
    loaded = _load_assets(archive, manifest)
    return {"name": _safe_name(manifest.get("name", Path(filename).stem)),
            "vector_counts": manifest.get("vector_counts"), "georeferenced": manifest.get("georeferenced", False),
            "spec": loaded.to_dict(), "ui": _safe_ui(manifest.get("ui")), "thumbnail": thumbnail.hex()}


def _layer_entries(layers, version, entries):
    if bool(layers) != (version == FORMAT_VERSION):
        raise ValueError("Versão de camadas inválida")
    paths = {layer.path for layer in layers}
    expected = {f"assets/layer-{index}.geojson" for index in range(len(paths))}
    if paths != expected or not paths <= entries:
        raise ValueError("Recurso de camada ausente ou inválido")
    return paths


def _restore_layers(archive, layers, created):
    restored = {}
    for layer in layers:
        key = layer["path"]
        if key not in restored:
            _restore_asset(archive, {"spec": {"vector": layer}}, "vector", key)
            restored[key] = layer["path"]
            created.append(Path(layer["path"]))
        layer["path"] = restored[key]


def _load_assets(archive, manifest):
    created = []
    try:
        for key in ("dem", "style", "vector"):
            attr = "overlay_path" if key == "style" else "path"
            value = manifest["spec"].get(key, {}).get(attr)
            if value:
                _restore_asset(archive, manifest, key, value)
                created.append(Path(manifest["spec"][key][attr]))
        _restore_layers(archive, manifest["spec"].get("layers", []), created)
        loaded = parse_spec(manifest["spec"])
        storage.validate_paths(loaded)
        return loaded
    except zipfile.BadZipFile as exc:
        for path in created:
            path.unlink(missing_ok=True)
        raise ValueError("Arquivo .toporender inválido") from exc
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def _safe_ui(raw):
    ui = raw if isinstance(raw, dict) else {}
    preview = ui.get("previewRes", 1024)
    export = ui.get("exportRes", 4096)
    bits = ui.get("exportBits", 8)
    safe = {"previewRes": preview if preview in (768, 1024, 1536) else 1024,
            "exportRes": export if export in (2048, 4096, 8192) else 4096,
            "exportBits": bits if bits in (8, 16) else 8}
    if ui.get("vectorView") is True:
        safe["vectorView"] = True
    safe.update(_safe_frame(ui))
    width = ui.get("frameWidth")
    if type(width) is int and 0 < width <= 8192:
        safe["frameWidth"] = width
    return safe


def _safe_frame(ui):
    frame = (ui.get("zoom"), ui.get("panX"), ui.get("panY"))
    valid = all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in frame)
    if not valid or any(abs(value) >= 100_000 for value in frame):
        return {}
    zoom, x, y = frame
    return {"zoom": zoom, "panX": x, "panY": y} if 0.1 <= zoom <= 10 else {}


def list_recent():
    root = _root()
    files = (path for path in root.glob("*.toporender") if not path.is_symlink() and path.is_file())
    recent = sorted(files, key=lambda item: item.stat().st_mtime, reverse=True)[:MAX_PROJECTS]
    return [_recent_item(path) for path in recent]


def _recent_item(path):
    name, thumbnail, available = path.stem, "", False
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = _read_manifest(archive, set(archive.namelist()))
            name = _safe_name(manifest.get("name", name))
            available = _recent_assets_available(manifest, set(archive.namelist()))
            thumbnail = _recent_thumbnail(archive)
    except (OSError, ValueError, zipfile.BadZipFile, KeyError, json.JSONDecodeError):
        pass
    return {"id": path.stem, "name": name, "saved_at": datetime.fromtimestamp(
        path.stat().st_mtime, timezone.utc).isoformat(), "bytes": path.stat().st_size,
        "thumbnail": thumbnail, "available": available}


def _recent_assets_available(manifest, names):
    version = manifest.get("format")
    if version not in VERSIONS or not isinstance(manifest.get("spec"), dict):
        return False
    spec = manifest["spec"]
    if not _assets_present(spec, names, (("dem", "path"), ("style", "overlay_path"))):
        return False
    if version == 2 and not _assets_present(spec, names, (("vector", "path"),)):
        return False
    if version == FORMAT_VERSION:
        try:
            _layer_entries(parse_spec(spec).layers, version, names)
        except (TypeError, ValueError):
            return False
    return True


def _assets_present(spec, names, fields):
    for section, key in fields:
        config = spec.get(section, {})
        if not isinstance(config, dict) or config.get(key) and config[key] not in names:
            return False
    return True


def _recent_thumbnail(archive):
    if "thumbnail.jpg" not in archive.namelist():
        return ""
    info = archive.getinfo("thumbnail.jpg")
    if info.file_size > 512 * 1024:
        return ""
    data = archive.read(info)
    _validate_thumbnail(data)
    return data.hex()


def get_project(project_id):
    if not re.fullmatch(r"[a-f0-9]{24}", project_id):
        raise ValueError("Projeto inválido")
    path = _root() / f"{project_id}.toporender"
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("Projeto não encontrado")
    return path


def _trim_recent():
    for item in sorted(_root().glob("*.toporender"), key=lambda path: path.stat().st_mtime, reverse=True)[MAX_PROJECTS:]:
        item.unlink(missing_ok=True)
