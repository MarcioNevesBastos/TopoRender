import pytest

from toporender import storage
from toporender.config import parse_spec


def test_validate_paths_rejects_oversized_geojson(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    vector = uploads / "area.geojson"
    vector.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(storage, "APP_HOME", tmp_path)
    monkeypatch.setattr(storage, "MAX_VECTOR_BYTES", 1)
    spec = parse_spec({"vector": {"path": str(vector)}})

    with pytest.raises(ValueError, match="100 MiB"):
        storage.validate_paths(spec)
