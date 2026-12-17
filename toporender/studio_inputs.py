"""Validate Studio request inputs before changing the active scene."""
from . import storage, vectors
from .config import parse_spec
from .memory import check_budget


def render_spec(body):
    spec = parse_spec(body)
    storage.validate_paths(spec)
    check_budget(spec.render.long_side)
    return spec


def vector_input(stream, filename, headers, listing):
    length = int(headers.get("Content-Length", "0"))
    if listing:
        return vectors.list_layers(stream, length, describe=True)
    if filename.lower().endswith(".shp"):
        imported = vectors.import_parts(stream, length, headers.get("X-Shape-Parts", "{}"))
    else:
        imported = vectors.import_vector(stream, length, filename, headers.get("X-Vector-Layer"))
    return {"path": imported.path, "name": filename, "bytes": length,
            "counts": imported.counts, "feature_count": imported.feature_count, "source_crs": imported.source_crs}
