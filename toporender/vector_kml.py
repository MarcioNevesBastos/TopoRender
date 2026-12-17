"""Read local KML placemarks without following external references."""
import io
import math
import re

from defusedxml import ElementTree as xml

_GEOMETRIES = {"Point", "Polygon", "MultiGeometry"}
_UNSUPPORTED = {"NetworkLink", "LineString", "Model", "Track", "MultiTrack", "GroundOverlay"}


def _coordinates(node):
    text = node.findtext("coordinates") or ""
    points = []
    for match in re.finditer(r"\S+", text):
        token = match.group()
        if len(token) > 128:
            raise ValueError("Coordenada KML longa demais")
        values = tuple(map(float, token.split(",")))
        if len(values) not in (2, 3) or not all(map(math.isfinite, values)):
            raise ValueError("Coordenadas KML inválidas")
        points.append(values[:2])
    return points


def _ring(boundary):
    ring = boundary.find("LinearRing")
    points = _coordinates(ring) if ring is not None else []
    if len(points) < 4 or points[0] != points[-1]:
        raise ValueError("Anel KML inválido")
    return points


def _simple(node):
    if node.tag == "Point":
        points = _coordinates(node)
        if len(points) != 1:
            raise ValueError("Ponto KML inválido")
        return points[0]
    outer = node.findall("outerBoundaryIs")
    if len(outer) != 1:
        raise ValueError("Polígono KML sem limite externo único")
    return [_ring(outer[0]), *map(_ring, node.findall("innerBoundaryIs"))]


def _geometry(node):
    if node.tag != "MultiGeometry":
        return {"type": node.tag, "coordinates": _simple(node)}
    parts = list(node)
    kinds = {item.tag for item in parts}
    if len(kinds) != 1 or not kinds <= {"Point", "Polygon"}:
        raise ValueError("Use apenas pontos ou apenas polígonos por MultiGeometry")
    return {"type": "Multi" + parts[0].tag, "coordinates": list(map(_simple, parts))}


def _feature(node):
    geometries = [item for item in node if item.tag in _GEOMETRIES]
    if len(geometries) != 1:
        raise ValueError("Cada Placemark precisa de uma geometria KML")
    return {"geometry": _geometry(geometries[0]), "properties": {"name": node.findtext("name", "")}}


def read_kml(payload, limit, coordinates):
    if len(payload) > 16 * 1024 ** 2:
        raise ValueError("O XML KML excede 16 MiB")
    elements = 0
    features = []
    depth = 0
    try:
        events = xml.iterparse(io.BytesIO(payload), ("start", "end"), forbid_dtd=True)
        for event, node in events:
            if event == "start":
                depth += 1
                node.tag = node.tag.rsplit("}", 1)[-1]
                elements += 1
                _check_tag(node.tag, depth, elements)
            else:
                depth -= 1
                coordinates = _finish(node, features, limit, coordinates)
    except (xml.ParseError, LookupError, UnicodeError) as exc:
        raise ValueError("XML KML inválido") from exc
    return features


def _finish(node, features, limit, coordinates):
    if node.tag == "coordinates":
        coordinates -= sum(1 for _ in re.finditer(r"\S+", node.text or ""))
        if coordinates < 0:
            raise ValueError("KML excede o limite de coordenadas")
    if node.tag != "Placemark":
        return coordinates
    if len(features) >= limit:
        raise ValueError("KML excede o limite de feições")
    features.append(_feature(node))
    node.clear()
    return coordinates


def _check_tag(tag, depth, elements):
    if elements > 250_000 or depth > 64 or (depth == 1 and tag != "kml") or tag in _UNSUPPORTED:
        raise ValueError("Estrutura ou geometria KML não suportada")
