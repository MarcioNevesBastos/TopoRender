import json

import pytest
from affine import Affine

from toporender.spatial import SpatialReference
from toporender.vectors import vector_mask, vector_outline


GRID = SpatialReference("EPSG:4326", Affine(1, 0, 0, 0, -1, 40), 40, 40)
POINT = {"type": "Point", "coordinates": [8.5, 31.5]}
AREA = {"type": "Polygon", "coordinates": [[[20, 10], [30, 10], [30, 20], [20, 20], [20, 10]]]}


def layer(tmp_path, *geometries):
    path = tmp_path / "markers.geojson"
    path.write_text(json.dumps({
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": GRID.crs}},
        "features": [{"type": "Feature", "geometry": g, "properties": {}} for g in geometries],
    }))
    return str(path)


@pytest.mark.parametrize("items", [(POINT, AREA), (AREA, POINT)])
def test_mixed_markers_preserve_polygon_edges(tmp_path, items):
    edges = vector_outline(layer(tmp_path, AREA), GRID)
    path = layer(tmp_path, *items)
    mixed = vector_outline(path, GRID)
    assert mixed[8, 8] and mixed[8, 10]
    assert edges.any() and (edges[16:] == mixed[16:]).all()
    assert not mixed[25, 25]
    assert not vector_mask(path, GRID)[8, 10]


def test_multipoint_edges_and_single_pixel_mask(tmp_path):
    path = layer(tmp_path, {"type": "MultiPoint", "coordinates": [[0.5, 39.5], [19.5, 20.5]]})
    outline = vector_outline(path, GRID)
    assert outline[0, 0] and outline[0, 2] and not outline[-1, -1]
    assert outline[19, 19] and outline[21, 19] and not outline[23, 23]
    assert vector_mask(path, GRID).sum() == 2


def test_point_outside_grid(tmp_path):
    path = layer(tmp_path, {"type": "Point", "coordinates": [-0.5, 20]})
    with pytest.raises(ValueError, match="interseção"):
        vector_outline(path, GRID)


def test_polygon_enclosing_grid_has_no_visible_edge(tmp_path):
    outer = [[-1, -1], [42, -1], [42, 42], [-1, 42], [-1, -1]]
    path = layer(tmp_path, {"type": "Polygon", "coordinates": [outer]})
    assert not vector_outline(path, GRID).any()
