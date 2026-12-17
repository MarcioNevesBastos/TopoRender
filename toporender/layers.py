"""Validated display settings for an ordered stack of vector layers."""
import re
from dataclasses import dataclass

MAX_LAYERS = 64


@dataclass(frozen=True)
class Layer:
    path: str
    kind: str
    name: str
    source: str
    color: str
    visible: bool
    clip: bool
    opacity: int
    radius: int
    width: int
    count: int


def _text(raw, key, limit):
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError(f"Campo de camada inválido ({key})")
    return value


def _number(raw, key, default, low, high):
    value = raw.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Valor de camada inválido ({key})")
    return value


def _layer(raw):
    if not isinstance(raw, dict) or raw.get("kind") not in ("point", "polygon", "mixed"):
        raise ValueError("Tipo de camada inválido")
    visible, clip = raw.get("visible", True), raw.get("clip", False)
    if type(visible) is not bool or type(clip) is not bool or (clip and raw["kind"] == "point"):
        raise ValueError("Visibilidade ou recorte inválido")
    color = _text(raw, "color", 7)
    if not re.fullmatch("#[0-9a-fA-F]{6}", color):
        raise ValueError("Cor de camada inválida")
    return Layer(_text(raw, "path", 4096), raw["kind"], _text(raw, "name", 128),
                 _text(raw, "source", 512), color, visible, clip,
                 _number(raw, "opacity", 100, 0, 100), _number(raw, "radius", 4, 1, 32),
                 _number(raw, "width", 1, 1, 16), _number(raw, "count", 0, 0, 50000))


def parse_layers(values, legacy_path):
    if not isinstance(values, list) or len(values) > MAX_LAYERS:
        raise ValueError("Use até 64 camadas vetoriais")
    layers = [_layer(value) for value in values]
    if layers and legacy_path:
        raise ValueError("Converta o vetor anterior em camada antes de importar")
    if sum(layer.clip for layer in layers) > 1:
        raise ValueError("Escolha uma única camada de recorte")
    return layers
