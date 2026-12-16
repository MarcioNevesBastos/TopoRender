"""TopoRender 4.0 — High-speed orthographic relief rendering engine.

Photorealistic Blender Cycles-grade shaded relief maps with exact O(N)
convex-hull soft shadows, analytic GTAO sky visibility, occluder-guided
multi-bounce GI, Oren-Nayar rough diffuse BRDF, AgX filmic tone mapping,
and volumetric 2.5D clouds.
"""

from __future__ import annotations

import os
import pathlib
import sys

VERSION = "4.0.0"

_profile = os.environ.get("TOPORENDER_PROFILE")
if _profile:
    _threads = {"basic": 2, "standard": 4, "advanced": 8}[_profile]
    _available = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    _requested = int(os.environ.get("TOPORENDER_THREADS") or _threads)
    if _requested < 1:
        raise ValueError("TOPORENDER_THREADS deve ser positivo")
    os.environ.setdefault("NUMBA_NUM_THREADS", str(min(_available, _requested)))

_home = pathlib.Path(os.environ.get("TOPORENDER_HOME", pathlib.Path.home() / ".toporender"))
os.environ.setdefault("NUMBA_CACHE_DIR", str(_home / "numba"))
if os.name == "nt":
    os.environ.setdefault("NUMBA_COLOR_SCHEME", "no_color")

for _stream in ("stdout", "stderr"):
    try:
        getattr(sys, _stream).reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:
        pass

__version__ = VERSION
__all__ = ["VERSION", "__version__"]
