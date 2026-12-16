"""Minimal, fast local HTTP server for TopoRender 4.0 Studio (stdlib only)."""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

from . import VERSION, dem, projects, storage, vectors
from .jobs import Job, Queue, Cancelled
from .memory import check_budget

from .config import APP_HOME, catalog_payload, parse_spec
from .pipeline import RenderEngine

WEB_DIR = Path(__file__).resolve().parent / "web"
UPLOADS_DIR = APP_HOME / "uploads"
OUTPUTS_DIR = APP_HOME / "outputs"

MAX_UPLOAD_BYTES = storage.MAX_UPLOAD_BYTES
MAX_JSON_BYTES = 8 * 1024 * 1024
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def _sanitize_name(raw: str) -> str:
    base = os.path.basename(raw.replace("\\", "/")).strip()
    clean = _SAFE_NAME.sub("_", base).lstrip(".")
    return clean or "upload.tif"


def _solar_headers(result):
    position, location = result.solar_position, result.solar_location
    return {
        "X-Solar-Azimuth": f"{position.azimuth_deg:.5f}",
        "X-Solar-Elevation": f"{position.elevation_deg:.5f}",
        "X-Solar-Above-Horizon": str(position.is_above_horizon).lower(),
        "X-Solar-Ambiguous": str(position.ambiguous_local_time).lower(),
        "X-Solar-Offset-Minutes": str(position.utc_offset_minutes),
        "X-Solar-Latitude": f"{location[0]:.6f}",
        "X-Solar-Longitude": f"{location[1]:.6f}",
    }


class _StudioHandler(BaseHTTPRequestHandler):
    server_version = f"TopoRender/{VERSION}"
    engine = RenderEngine()
    queue = Queue()

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _host_allowed(self) -> bool:
        hdr = (self.headers.get("Host") or "").strip().lower()
        if not hdr:
            return False
        host = hdr.split("]")[0] + "]" if hdr.startswith("[") else hdr.split(":")[0]
        return host in _ALLOWED_HOSTS

    def _send_headers(self, ctype: str, length: int, cache: str = "no-store") -> None:
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_headers("application/json; charset=utf-8", len(raw))
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, data: bytes, ctype: str, extra_headers: Dict[str, str] | None = None) -> None:
        self.send_response(HTTPStatus.OK)
        self._send_headers(ctype, len(data))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length < 0 or length > MAX_JSON_BYTES:
            raise ValueError("Payload JSON excede o limite permitido")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Esperado objeto JSON")
        return data

    def do_GET(self) -> None:
        if not self._host_allowed():
            self._send_json({"error": "Host não permitido"}, 403)
            return

        path = urllib.parse.urlparse(self.path).path

        static_map = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/styles.css": ("styles.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
        }
        for module in ("state", "api", "viewport", "controls", "preview", "history", "projects", "settings", "scene", "compare", "map", "altitude"):
            static_map[f"/{module}.js"] = (f"{module}.js", "text/javascript; charset=utf-8")
        if path in static_map:
            fname, ctype = static_map[path]
            asset = WEB_DIR / fname
            if not asset.is_file():
                self._send_json({"error": "Asset não encontrado"}, 404)
                return
            self._send_bytes(asset.read_bytes(), ctype)
            return

        if self._api_get(path):
            return

        self._send_json({"error": "Rota não encontrada"}, 404)

    def _api_get(self, path):
        routes = {
            "/api/storage": lambda: self._send_json(storage.usage()),
            "/api/projects": lambda: self._send_json(projects.list_recent()),
            "/api/status": lambda: self._send_json(_runtime_status()),
            "/api/catalog": lambda: self._send_json(catalog_payload()),
        }
        if path in routes:
            routes[path]()
            return True
        if path.startswith("/api/projects/"):
            self._project_file(path.rsplit("/", 1)[-1])
            return True
        if path.startswith("/api/jobs/"):
            job = self.queue.jobs.get(path.split("/")[-1])
            self._send_json(job.status if job else {})
            return True
        if path.startswith("/api/files/"):
            self._file(path)
            return True
        tile = re.fullmatch(r"/api/tiles/preview/(\d+)/(\d+)/(\d+)\.png", path)
        if tile:
            self._tile_preview(*(int(value) for value in tile.groups()))
            return True
        if path.startswith("/api/tiles/preview/"):
            self._send_json({"error": "Coordenada de tile inválida"}, 400)
            return True
        return False

    def _tile_preview(self, z, x, y):
        try:
            preview = dem.terrarium_preview_tile(z, x, y)
        except ValueError as exc:
            return self._send_json({"error": str(exc)}, 400)
        except Exception:
            return self._send_json({"error": "Tile Terrarium indisponível"}, 502)
        self._send_bytes(preview, "image/png", {"Cache-Control": "public, max-age=300"})

    def _file(self, path):
        fname = os.path.basename(urllib.parse.unquote(path[len("/api/files/"):]))
        if not re.fullmatch(r"[a-zA-Z0-9_-]+[.](?:png|tif|tiff)", fname) or OUTPUTS_DIR.is_symlink():
            return self._send_json({"error": "Arquivo inválido"}, 400)
        target = (OUTPUTS_DIR / fname).resolve()
        if not target.is_file() or OUTPUTS_DIR.resolve() not in target.parents:
            self._send_json({"error": "Arquivo não encontrado"}, 404)
            return
        ctype = "image/tiff" if target.suffix.lower() in (".tif", ".tiff") else "image/png"
        self._send_bytes(target.read_bytes(), ctype, {"Content-Disposition": f'attachment; filename="{fname}"'})
        return

    def _project_file(self, project_id):
        try:
            project = projects.get_project(project_id)
        except (ValueError, FileNotFoundError) as exc:
            return self._send_json({"error": str(exc)}, 404)
        self._send_bytes(project.read_bytes(), "application/zip",
                         {"Content-Disposition": f'attachment; filename="{project.stem}.toporender"'})

    def do_POST(self) -> None:
        if not self._host_allowed():
            self._send_json({"error": "Host não permitido"}, 403)
            return

        path = urllib.parse.urlparse(self.path).path
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return self._send_json({"error": "Origem inválida"}, 403)
        try:
            self._dispatch(path)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Cancelled as exc:
            self._send_json({"error": str(exc)}, 409)
        except (ValueError, TypeError, OverflowError, KeyError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception:
            self._send_json({"error": "Falha ao processar solicitação"}, 500)

    def _dispatch(self, path):
        if path == "/api/vector/upload":
            raw = urllib.parse.unquote(self.headers.get("X-Filename", "vector.geojson"))
            filename = _sanitize_name(raw)
            length = int(self.headers.get("Content-Length", "0"))
            imported = vectors.import_vector(self.rfile, length, filename)
            return self._send_json({"path": imported.path, "name": filename,
                "bytes": length, "feature_count": imported.feature_count,
                "source_crs": imported.source_crs})
        if path == "/api/upload":
            raw = urllib.parse.unquote(self.headers.get("X-Filename", "file.tif"))
            length = int(self.headers.get("Content-Length", "0"))
            return self._send_json(storage.upload(self.rfile, _sanitize_name(raw), length))
        if path == "/api/dem/upload":
            raw = urllib.parse.unquote(self.headers.get("X-Filename", "file.tif"))
            length = int(self.headers.get("Content-Length", "0"))
            return self._send_json(storage.upload(
                self.rfile, _sanitize_name(raw), length, storage.DEM_FORMATS))
        if path == "/api/overlay/upload":
            raw = urllib.parse.unquote(self.headers.get("X-Filename", "overlay.png"))
            length = int(self.headers.get("Content-Length", "0"))
            return self._send_json(storage.upload(
                self.rfile, _sanitize_name(raw), length, storage.OVERLAY_FORMATS))
        if self._dispatch_project(path):
            return
        if path == "/api/tiles/estimate":
            body = self._read_json()
            if set(body) != {"bbox", "long_side"}:
                raise ValueError("Informe somente bbox e long_side")
            estimate = dem.estimate_terrarium_tiles(body["bbox"], body["long_side"])
            return self._send_json({
                "zoom": estimate.zoom,
                "tile_count": estimate.tile_count,
                "estimated_bytes": estimate.estimated_bytes,
                "downloadable": estimate.downloadable,
            })
        if path.startswith("/api/cancel/"):
            self.queue.cancel(path.split("/")[-1])
            return self._send_json({"ok": True})
        if path == "/api/tiles/clear":
            if self.headers.get("X-Confirm") != "tiles":
                raise ValueError("Confirme a limpeza")
            with self.queue.slot(Job(secrets.token_hex(), False, None)):
                storage.clear_tiles()
            return self._send_json(storage.usage())
        if path not in ("/api/preview", "/api/render"):
            return self._send_json({"error": "Rota não encontrada"}, 404)
        self._render(path == "/api/preview")

    def _dispatch_project(self, path):
        if path == "/api/projects/save":
            body = self._read_json()
            encoded = body.pop("thumbnail", "")
            if not isinstance(encoded, str) or len(encoded) > 1024 * 1024:
                raise ValueError("Miniatura excede 512 KiB")
            thumbnail = bytes.fromhex(encoded)
            result = projects.create(body.get("name", "Projeto TopoRender"), body.get("spec", {}),
                                     thumbnail, body.get("ui"))
            self._send_json(result)
            return True
        if path == "/api/projects/validate":
            body = self._read_json()
            storage.validate_paths(parse_spec(body.get("spec", {})))
            self._send_json({"ok": True})
            return True
        if path == "/api/projects/open":
            filename = _sanitize_name(urllib.parse.unquote(self.headers.get("X-Filename", "projeto.toporender")))
            length = int(self.headers.get("Content-Length", "0"))
            opened = projects.load(self.rfile, length, filename)
            recent = projects.create(opened["name"], opened["spec"], bytes.fromhex(opened["thumbnail"]),
                                     opened["ui"])
            opened.update(id=recent["id"], saved_at=recent["saved_at"])
            self._send_json(opened)
            return True
        return False

    def _render(self, preview):
        body = self._read_json()
        output_format = body.pop("output_format", "png")
        if output_format not in ("png", "geotiff"):
            raise ValueError("Formato de saída inválido")
        spec = parse_spec(body)
        storage.validate_paths(spec)
        check_budget(spec.render.long_side)
        key = self.headers.get("X-Job", secrets.token_hex())
        if not re.fullmatch("[a-zA-Z0-9_-]{1,64}", key):
            raise ValueError("Identificador inválido")
        job = Job(key, preview, self.headers.get("X-Client"))
        with self.queue.slot(job):
            self.engine.checkpoint = job.checkpoint
            try:
                result = self.engine.render(spec, fmt="jpg", fast_compress=True) if preview else self._export(spec, output_format)
                if preview:
                    job.checkpoint(6)
            finally:
                self.engine.checkpoint = lambda index: None
        if not preview:
            return self._send_json(result)
        ctype = "image/png" if spec.floor.mode == "transparent" else "image/jpeg"
        headers = {
            "X-Render-Ms": str(result.total_ms),
            "X-Render-Width": str(result.width),
            "X-Render-Height": str(result.height),
            "X-Render-Exag": str(result.exaggeration),
            "X-Render-Hits": ",".join(result.cache_hits),
            "X-Georeferenced": "true" if result.georeferenced else "false",
            "X-Elevation-Min-M": str(result.elevation_range_m[0]),
            "X-Elevation-Max-M": str(result.elevation_range_m[1]),
        }
        if result.solar_position is not None:
            headers.update(_solar_headers(result))
        self._send_bytes(result.image_bytes, ctype, headers)


    def _export(self, spec, output_format="png"):
        if OUTPUTS_DIR.is_symlink():
            raise ValueError("Pasta inválida")
        OUTPUTS_DIR.mkdir(exist_ok=True, parents=True)
        extension = ".tif" if output_format == "geotiff" else ".png"
        name = f"toporender_{spec.preset}_{spec.render.long_side}px_{secrets.token_hex(8)}{extension}"
        dest = OUTPUTS_DIR / name
        tmp = dest.with_suffix(".part")
        try:
            res = (self.engine.render_geotiff(spec, tmp) if output_format == "geotiff"
                   else self.engine.render(spec, save_to=tmp))
            self.engine.checkpoint(6)
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
            tmp.with_suffix(".part.tmp").unlink(missing_ok=True)
        return dict(url=f"/api/files/{name}", filename=name, format=output_format,
                    width=res.width, height=res.height,
                    exaggeration=res.exaggeration, bytes=dest.stat().st_size, total_ms=res.total_ms,
                    timings_ms=res.timings_ms, cache_hits=res.cache_hits)


def run_studio(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """Start the local TopoRender Studio server."""
    print(f"TopoRender {VERSION} — aquecendo kernels Numba...", flush=True)
    t0 = time.perf_counter()
    RenderEngine.warmup()
    print(f"Kernels prontos em {(time.perf_counter() - t0) * 1000:.0f} ms.", flush=True)

    srv = ThreadingHTTPServer((host, port), _StudioHandler)
    url = f"http://{host}:{port}"
    print(f"TopoRender Studio rodando em {url} (Ctrl+C para encerrar)", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando TopoRender Studio.")
    finally:
        srv.server_close()


def _runtime_status():
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        ram_mib = round(pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024), 1)
    except (OSError, ValueError, IndexError):
        ram_mib = None
    cpu = None
    try:
        values = dict(line.split() for line in Path("/sys/fs/cgroup/cpu.stat").read_text().splitlines())
        now = int(values["usage_usec"])
        stamp = time.monotonic()
        previous = getattr(_runtime_status, "sample", (now, stamp))
        cpu = round(max(0, now - previous[0]) / max(1, (stamp - previous[1]) * 10000), 1)
        _runtime_status.sample = (now, stamp)
    except (OSError, ValueError, KeyError):
        pass
    return {"ram_mib": ram_mib, "cpu_percent": cpu, "cpus": os.cpu_count() or 1}
