from typing import Any, Dict, List
from . import VERSION

# ---------------------------------------------------------------------------
# Curated Palettes (Fine-Art Cycles & Cartographic Styles)
# ---------------------------------------------------------------------------

PALETTES: Dict[str, List[str]] = {
    "clay_cycles":         ["#D8D8D6", "#DFDFDD", "#E6E6E4", "#DCDCD9"],
    "plaster_warm":        ["#E7E2D8", "#EDE8DF", "#F2EEE6", "#E2DCD0"],
    "obsidian_slate":      ["#24272D", "#363B43", "#4F5661", "#788290", "#B4BCC7"],
    "sunset_gold":         ["#4B5B4A", "#8B7D5A", "#C98D5B", "#DC9A66", "#E6BA8A", "#F0DAC0"],
    "twilight_indigo":     ["#27384C", "#3D556E", "#657B91", "#92A3B5", "#C7D2DE", "#E2E9F0"],
    "continental_atlas":   ["#466B44", "#718C52", "#B3AE73", "#C99F6E", "#A3785A", "#867770", "#D6D8DC"],
    "vintage_atlas":       ["#E8DEC6", "#D9C39A", "#C49E72", "#9D6E52", "#6A4A3C", "#DFD3BA"],
    "geological_scotland": ["#E6DEC8", "#B5A68C", "#C98D5B", "#B84932", "#7A2E38", "#3D664D", "#E8DFC8"],
    "alpine_natural":      ["#5E7852", "#889A63", "#C2B98A", "#B89A78", "#8B7D72", "#C9CDD1"],
    "imhof_swiss":         ["#9AB3A2", "#B9C9A5", "#DBD8AA", "#ECDFB5", "#F2E6CB", "#D6BD9C"],
    "desert_canyon":       ["#7A3522", "#AD4F2E", "#D17843", "#E2A76B", "#EDD0A1", "#DFC294"],
    "emerald_tropical":    ["#1B3E2B", "#2C5E3C", "#48804C", "#78A35E", "#B2BE7C", "#DCD0A4"],
    "nordic_fjord":        ["#2C404A", "#496366", "#748A7F", "#A6B0A3", "#CFD4D0", "#BDC6C8"],
    "volcanic_basalt":     ["#1D1B1C", "#3A2F2C", "#623F33", "#925236", "#C47545", "#E5B47D"],
    "hypsometric_classic": ["#6E9660", "#B9C67E", "#E8DC9D", "#D6AE75", "#AD825E", "#8A6D5E", "#C6A282"],
}

PALETTE_WATER: Dict[str, str] = {
    "clay_cycles":         "#CFD1D2",
    "plaster_warm":        "#DCD8CE",
    "obsidian_slate":      "#171B22",
    "sunset_gold":         "#2B445C",
    "twilight_indigo":     "#152336",
    "continental_atlas":   "#1A5276",
    "vintage_atlas":       "#C4D1D4",
    "geological_scotland": "#ECE7DA",
    "alpine_natural":      "#4B7D9B",
    "imhof_swiss":         "#B9D0DB",
    "desert_canyon":       "#5D8A99",
    "emerald_tropical":    "#1F5261",
    "nordic_fjord":        "#26475C",
    "volcanic_basalt":     "#262D34",
    "hypsometric_classic": "#8FB8CC",
}


# ---------------------------------------------------------------------------
# Cycles-Inspired Presets (10 Curated Studio Looks)
# ---------------------------------------------------------------------------

PRESETS: Dict[str, Dict[str, Any]] = {
    "clay_cycles": {
        "name": "Clay Cycles",
        "desc": "Escultura monocromática estilo Blender Cycles com micro-relevo ultra nítido",
        "swatches": ["#E6E6E4", "#C8C8C6", "#8E8E8C", "#545452"],
        "terrain": {"relief": 0.11, "detail": 1.15, "smooth_px": 0.0, "coast_lift": 0.03},
        "floor": {"mode": "solid", "color": "#ECEAE6"},
        "light": {
            "azimuth": 310.0, "elevation": 24.0, "sun_angle": 3.5,
            "sun_intensity": 2.6, "sky_intensity": 0.58, "bounce_intensity": 0.85,
            "ambient_occlusion": 0.78, "sun_color_auto": False, "alpenglow": 0.0,
            "sun_tint": "#FFFBF4", "sky_tint": "#E4ECFA", "roughness": 0.90, "exposure": 0.0,
        },
        "style": {
            "palette": "clay_cycles", "water_enabled": False,
            "snow": 0.0, "aerial_depth": 0.06, "tonemap": "agx",
        },
    },
    "continental_ocean": {
        "name": "Mar Realista PBR",
        "desc": "Relevo continental sobre oceano realista com ondas, reflexo Fresnel e brilho solar",
        "swatches": ["#072038", "#1C6E8C", "#718C52", "#D6D8DC"],
        "terrain": {"relief": 0.12, "detail": 1.20, "smooth_px": 0.0, "coast_lift": 0.02},
        "floor": {
            "mode": "ocean", "color": "#0A2A43",
            "ocean_deep": "#061D33", "ocean_shallow": "#1B7290",
            "wave_strength": 0.58, "wave_scale": 1.0,
            "sun_glint": 1.35, "sky_reflect": 0.90, "coast_foam": 0.50,
        },
        "light": {
            "azimuth": 302.0, "elevation": 22.0, "sun_angle": 3.2,
            "sun_intensity": 2.9, "sky_intensity": 0.58, "bounce_intensity": 0.82,
            "ambient_occlusion": 0.76, "sun_color_auto": True, "alpenglow": 0.08,
            "sun_tint": "#FFF0D8", "sky_tint": "#C9E0FA", "roughness": 0.86, "exposure": 0.05,
        },
        "style": {
            "palette": "continental_atlas", "water_enabled": True,
            "water_depth": 0.70, "snow": 0.28, "aerial_depth": 0.18, "tonemap": "agx",
        },
    },
    "golden_sunset": {
        "name": "Pôr do Sol (Sunset)",
        "desc": "Sol rasante 10° dourado-âmbar, sombras longas frias e alpenglow nas cristas",
        "swatches": ["#2E3E5C", "#8B7D5A", "#DC9A66", "#FFBA6B"],
        "terrain": {"relief": 0.12, "detail": 1.15, "smooth_px": 0.0, "coast_lift": 0.02},
        "floor": {
            "mode": "ocean", "color": "#1D283A",
            "ocean_deep": "#0B1B2E", "ocean_shallow": "#24546E",
            "wave_strength": 0.62, "wave_scale": 1.1,
            "sun_glint": 1.85, "sky_reflect": 1.05, "coast_foam": 0.35,
        },
        "light": {
            "azimuth": 278.0, "elevation": 10.0, "sun_angle": 2.8,
            "sun_intensity": 3.5, "sky_intensity": 0.46, "bounce_intensity": 0.95,
            "ambient_occlusion": 0.82, "sun_color_auto": True, "alpenglow": 0.45,
            "sun_tint": "#FFAE5C", "sky_tint": "#8FB2EA", "roughness": 0.88, "exposure": 0.10,
        },
        "style": {
            "palette": "sunset_gold", "water_enabled": True,
            "water_depth": 0.65, "snow": 0.25, "aerial_depth": 0.28, "tonemap": "agx",
        },
    },
    "blue_hour": {
        "name": "Hora Azul",
        "desc": "Crepúsculo atmosférico azul-índigo com sombras profundas e picos iluminados",
        "swatches": ["#121E30", "#27384C", "#657B91", "#D8E4F2"],
        "terrain": {"relief": 0.13, "detail": 1.20, "smooth_px": 0.0, "coast_lift": 0.03},
        "floor": {
            "mode": "ocean", "color": "#111A28",
            "ocean_deep": "#06111F", "ocean_shallow": "#183B54",
            "wave_strength": 0.50, "wave_scale": 1.0,
            "sun_glint": 1.25, "sky_reflect": 1.10, "coast_foam": 0.25,
        },
        "light": {
            "azimuth": 292.0, "elevation": 12.0, "sun_angle": 4.0,
            "sun_intensity": 2.9, "sky_intensity": 0.62, "bounce_intensity": 0.72,
            "ambient_occlusion": 0.86, "sun_color_auto": False, "alpenglow": 0.22,
            "sun_tint": "#FFD4B2", "sky_tint": "#7AA6E8", "roughness": 0.85, "exposure": 0.05,
        },
        "style": {
            "palette": "twilight_indigo", "water_enabled": True,
            "water_depth": 0.60, "snow": 0.35, "aerial_depth": 0.32, "tonemap": "agx",
        },
    },
    "plaster_museum": {
        "name": "Gesso Museu",
        "desc": "Relevo em gesso quente de galeria sobre base limpa com sombras suaves",
        "swatches": ["#F2EEE6", "#DFD8CA", "#A89F90", "#6B6358"],
        "terrain": {"relief": 0.12, "detail": 1.10, "smooth_px": 0.0, "coast_lift": 0.04},
        "floor": {"mode": "solid", "color": "#F4F0E8"},
        "light": {
            "azimuth": 302.0, "elevation": 19.0, "sun_angle": 5.0,
            "sun_intensity": 2.8, "sky_intensity": 0.54, "bounce_intensity": 0.95,
            "ambient_occlusion": 0.82, "sun_color_auto": False, "alpenglow": 0.0,
            "sun_tint": "#FFF2DC", "sky_tint": "#D8E4F8", "roughness": 0.92, "exposure": 0.05,
        },
        "style": {
            "palette": "plaster_warm", "water_enabled": False,
            "water_depth": 0.25, "snow": 0.0, "aerial_depth": 0.08, "tonemap": "agx",
        },
    },
    "vintage_relief": {
        "name": "Mapa Histórico 3D",
        "desc": "Estética de mapa geológico vintage sobre papel (ideal com imagem overlay)",
        "swatches": ["#E8DEC6", "#C98D5B", "#B84932", "#3D664D"],
        "terrain": {"relief": 0.13, "detail": 1.20, "smooth_px": 0.0, "coast_lift": 0.04},
        "floor": {"mode": "solid", "color": "#EFE9DC"},
        "light": {
            "azimuth": 308.0, "elevation": 21.0, "sun_angle": 3.0,
            "sun_intensity": 2.9, "sky_intensity": 0.50, "bounce_intensity": 0.80,
            "ambient_occlusion": 0.88, "sun_color_auto": False, "alpenglow": 0.0,
            "sun_tint": "#FFF4E0", "sky_tint": "#D6E2F5", "roughness": 0.86, "exposure": 0.05,
        },
        "style": {
            "palette": "geological_scotland", "water_enabled": False,
            "water_depth": 0.15, "snow": 0.0, "aerial_depth": 0.05, "tonemap": "agx",
        },
    },
    "alpine_real": {
        "name": "Alpino Realista",
        "desc": "Montanhas fotorealistas com neve nos cumes, luz dourada e perspectiva aérea",
        "swatches": ["#5E7852", "#C2B98A", "#EDF2F7", "#4B7D9B"],
        "terrain": {"relief": 0.11, "detail": 1.15, "smooth_px": 0.0, "coast_lift": 0.02},
        "floor": {"mode": "ocean", "color": "#2E546B", "ocean_deep": "#0A2A45", "ocean_shallow": "#267896"},
        "light": {
            "azimuth": 298.0, "elevation": 18.0, "sun_angle": 3.2,
            "sun_intensity": 2.9, "sky_intensity": 0.56, "bounce_intensity": 0.82,
            "ambient_occlusion": 0.74, "sun_color_auto": True, "alpenglow": 0.12,
            "sun_tint": "#FFEBD2", "sky_tint": "#C9DDF8", "roughness": 0.85, "exposure": 0.0,
        },
        "style": {
            "palette": "alpine_natural", "water_enabled": True,
            "water_depth": 0.65, "snow": 0.42, "aerial_depth": 0.22, "tonemap": "agx",
        },
    },
    "emerald_tropical": {
        "name": "Esmeralda Tropical",
        "desc": "Florestas tropicais densas, bacias verdes e oceano turquesa realista",
        "swatches": ["#1B3E2B", "#48804C", "#B2BE7C", "#1C7A8C"],
        "terrain": {"relief": 0.11, "detail": 1.18, "smooth_px": 0.0, "coast_lift": 0.02},
        "floor": {
            "mode": "ocean", "color": "#144757",
            "ocean_deep": "#062638", "ocean_shallow": "#1A8296",
            "wave_strength": 0.55, "wave_scale": 1.0,
            "sun_glint": 1.30, "sky_reflect": 0.88, "coast_foam": 0.55,
        },
        "light": {
            "azimuth": 308.0, "elevation": 26.0, "sun_angle": 3.8,
            "sun_intensity": 2.8, "sky_intensity": 0.60, "bounce_intensity": 0.85,
            "ambient_occlusion": 0.76, "sun_color_auto": False, "alpenglow": 0.0,
            "sun_tint": "#FFF6E5", "sky_tint": "#CCE4FA", "roughness": 0.88, "exposure": 0.05,
        },
        "style": {
            "palette": "emerald_tropical", "water_enabled": True,
            "water_depth": 0.72, "snow": 0.08, "aerial_depth": 0.20, "tonemap": "agx",
        },
    },
    "desert_canyon": {
        "name": "Cânion Dourado",
        "desc": "Arenito esculpido com sol rasante de fim de tarde e sombras profundas",
        "swatches": ["#7A3522", "#D17843", "#E2A76B", "#EDD0A1"],
        "terrain": {"relief": 0.12, "detail": 1.25, "smooth_px": 0.0, "coast_lift": 0.03},
        "floor": {"mode": "solid", "color": "#E8DCC8"},
        "light": {
            "azimuth": 286.0, "elevation": 15.0, "sun_angle": 2.8,
            "sun_intensity": 3.1, "sky_intensity": 0.48, "bounce_intensity": 0.92,
            "ambient_occlusion": 0.80, "sun_color_auto": True, "alpenglow": 0.15,
            "sun_tint": "#FFE3BC", "sky_tint": "#C8DAF5", "roughness": 0.88, "exposure": 0.0,
        },
        "style": {
            "palette": "desert_canyon", "water_enabled": False,
            "water_depth": 0.50, "snow": 0.0, "aerial_depth": 0.18, "tonemap": "agx",
        },
    },
    "obsidian_studio": {
        "name": "Obsidiana Studio",
        "desc": "Escultura escura dramática sobre base grafite com iluminação rasante",
        "swatches": ["#14171D", "#363B43", "#788290", "#D5DCE6"],
        "terrain": {"relief": 0.13, "detail": 1.20, "smooth_px": 0.0, "coast_lift": 0.04},
        "floor": {"mode": "solid", "color": "#14171D"},
        "light": {
            "azimuth": 315.0, "elevation": 17.0, "sun_angle": 2.5,
            "sun_intensity": 3.4, "sky_intensity": 0.42, "bounce_intensity": 0.70,
            "ambient_occlusion": 0.90, "sun_color_auto": False, "alpenglow": 0.0,
            "sun_tint": "#FFF6EA", "sky_tint": "#B8CCE8", "roughness": 0.72, "exposure": 0.15,
        },
        "style": {
            "palette": "obsidian_slate", "water_enabled": False,
            "water_depth": 0.55, "snow": 0.0, "aerial_depth": 0.10, "tonemap": "aces",
        },
    },
}


# ---------------------------------------------------------------------------
# Featured Real-World Places (Terrarium Elevation Tiles)
# ---------------------------------------------------------------------------

PLACES: List[Dict[str, Any]] = [
    {"id": "serra_do_mar", "name": "Serra do Mar", "tag": "RJ/SP · Brasil", "bbox": [-44.90, -22.50, -44.50, -22.20]},
    {"id": "rio_de_janeiro", "name": "Rio de Janeiro", "tag": "Maciços costeiros · RJ", "bbox": [-43.75, -23.08, -43.05, -22.72]},
    {"id": "chapada_diamantina", "name": "Chapada Diamantina", "tag": "Platôs e cânions · BA", "bbox": [-41.65, -12.95, -41.15, -12.45]},
    {"id": "aparados_da_serra", "name": "Aparados da Serra", "tag": "Cânions · RS/SC", "bbox": [-50.25, -29.25, -49.85, -28.95]},
    {"id": "grand_canyon", "name": "Grand Canyon", "tag": "Arizona · EUA", "bbox": [-112.35, 35.98, -111.85, 36.32]},
    {"id": "matterhorn", "name": "Matterhorn", "tag": "Alpes Suíços", "bbox": [7.52, 45.86, 7.84, 46.10]},
    {"id": "dolomitas", "name": "Dolomitas", "tag": "Alpes · Itália", "bbox": [11.78, 46.42, 12.22, 46.68]},
    {"id": "monte_fuji", "name": "Monte Fuji", "tag": "Honshu · Japão", "bbox": [138.56, 35.22, 138.90, 35.50]},
    {"id": "torres_del_paine", "name": "Torres del Paine", "tag": "Patagônia · Chile", "bbox": [-73.28, -51.14, -72.78, -50.82]},
    {"id": "everest", "name": "Monte Everest", "tag": "Himalaia · Nepal", "bbox": [86.72, 27.82, 87.12, 28.14]},
]


# ---------------------------------------------------------------------------
# Spec Parser & Validator
# ---------------------------------------------------------------------------

CUSTOM_PALETTE_ID = "custom"

def catalog_payload() -> Dict[str, Any]:
    """UI catalog returned by GET /api/catalog."""
    return {
        "version": VERSION,
        "presets": [{"id": pid, **p} for pid, p in PRESETS.items()],
        "palettes": [
            {"id": pid, "name": pid.replace("_", " ").title(), "stops": stops}
            for pid, stops in PALETTES.items()
        ] + [{"id": CUSTOM_PALETTE_ID, "name": "Personalizada", "stops": []}],
        "places": PLACES,
        "aspect_ratios": [
            {"id": "free", "name": "Livre (DEM)"},
            {"id": "16:9", "name": "16:9 Widescreen"},
            {"id": "1:1", "name": "1:1 Quadrado"},
            {"id": "4:5", "name": "4:5 Retrato"},
            {"id": "3:2", "name": "3:2 Paisagem"},
            {"id": "9:16", "name": "9:16 Vertical"},
        ],
        "cloud_types": [
            {"id": "none", "name": "Sem nuvens"},
            {"id": "cumulus", "name": "Cúmulos"},
            {"id": "orographic", "name": "Orográfica"},
            {"id": "valley_fog", "name": "Névoa de vale"},
            {"id": "stratus", "name": "Estratos"},
            {"id": "cirrus", "name": "Cirros"},
        ],
    }
