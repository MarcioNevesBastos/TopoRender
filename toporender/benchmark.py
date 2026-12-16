"""Local, repeatable workloads. Peak RSS covers the whole process."""
import os
import platform
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from . import VERSION
from .config import parse_spec
from .pipeline import RenderEngine


def peak_mib():
    try:
        import resource
    except ImportError:
        return None
    scale = 1048576 if platform.system() == "Darwin" else 1024
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale, 2)


def measure(args):
    engine = RenderEngine()
    engine.warmup()
    light = dict(azimuth=275, elevation=18)
    runs = {}
    scene = dict(preset=args.preset, render=dict(long_side=args.size, quality=args.quality))
    with TemporaryDirectory() as folder:
        for label, changes in (("cold", {}), ("preview", {}), ("warm", {}),
                               ("relight", light), ("style", dict(light, exposure=0.2)),
                               ("export", {})):
            spec = parse_spec(dict(scene, light=changes))
            output = Path(folder) / "export.png" if label == "export" else None
            result = engine.render(spec, fmt="png" if label == "cold" else "jpg",
                                   fast_compress=True, use_cache=label != "cold", save_to=output)
            runs[label] = dict(ms=result.total_ms, stages=result.timings_ms,
                               hits=result.cache_hits, peak_mib=peak_mib())
    return dict(scene=scene, runs=runs, python=platform.python_version(),
                toporender=VERSION, threads=os.getenv("NUMBA_NUM_THREADS", "auto"),
                arch=platform.machine(), cpus=os.cpu_count(),
                versions={lib: version(lib) for lib in ("numpy", "numba", "scipy", "Pillow")})
