/* TopoRender 4.0 Studio — Relief, Floor, PBR Ocean & Volumetric Clouds UI */

const $ = (id) => document.getElementById(id);

const localNow = new Date();
const localDate = [localNow.getFullYear(), String(localNow.getMonth() + 1).padStart(2, "0"),
  String(localNow.getDate()).padStart(2, "0")].join("-");
const localTime = [String(localNow.getHours()).padStart(2, "0"),
  String(localNow.getMinutes()).padStart(2, "0")].join(":");

const state = {
  catalog: null,
  preset: "clay_cycles",
  dem: { source: "demo", path: null, bbox: null, label: "Demo Alpino", elevation_range_m: null },
  tileEstimate: null,
  terrain: { relief: 0.11, detail: 1.15, smooth_px: 0.0, clamp_sea: true, coast_lift: 0.03 },
  floor: {
    mode: "solid",
    color: "#eceae6",
    aspect_ratio: "free",
    padding: 0.0,
    sea_level_m: 0.0,
    ocean_deep: "#072038",
    ocean_shallow: "#1c6e8c",
    wave_strength: 0.55,
    wave_scale: 1.0,
    sun_glint: 1.15,
    sky_reflect: 0.85,
    coast_foam: 0.45,
  },
  light: {
    azimuth: 310, elevation: 24,
    cast_shadows: true, shadow_strength: 1.0, shadow_blur: 0.0, shadow_lift: 0.0,
    sun_angle: 3.5,
    sun_intensity: 2.6, sky_intensity: 0.58, bounce_intensity: 0.85,
    ambient_occlusion: 0.78, sun_color_auto: false, alpenglow: 0.0,
    sun_tint: "#fffbf4", sky_tint: "#e4ecfa", roughness: 0.90, exposure: 0.0,
  },
  solar: {
    enabled: false, latitude: null, longitude: null, local_date: localDate,
    local_time: localTime, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
  },
  solarPosition: null,
  style: {
    palette: "clay_cycles", custom_palette: [], overlay_path: null, overlay_opacity: 0.92,
    overlay_saturation: 1.0, water_enabled: false, water_depth: 0.45,
    snow: 0.0, aerial_depth: 0.06, tonemap: "agx",
  },
  layers: [],
  vector: { path: null, enabled: false, clip: false, name: "" },
  cartography: {
    contours_enabled: false, contour_interval_m: 50,
    scale_bar_enabled: false, scale_anchor: "bottom-left",
    north_arrow_enabled: false, north_anchor: "top-right",
    grid_enabled: false, grid_interval: 1, grid_crs: "EPSG:4326",
    labels_enabled: false, line_color: "#fffbf4", line_width: 1.5,
  },
  clouds: {
    type: "none", target: "both", coverage: 0.30, opacity: 0.78, shadow: 0.55,
    scale: 32, height_m: 900, wind_deg: 290, optical_depth: 10, seed: 12,
    paint: [],
  },
  brushMode: "off",
  brushRadius: 0.09,
  paintHistory: [],
  previewRes: 1024,
  zoom: 1,
  panX: 0,
  panY: 0,
  imgW: 0,
  imgH: 0,
  fittedOnce: false,
};

let toastTimer = null;

function showToast(msg, isError = false) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.toggle("is-error", isError);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, isError ? 4500 : 2400);
}

function buildSpec(longSide, quality, bitDepth = 8) {
  return {
    preset: state.preset,
    dem: { source: state.dem.source, path: state.dem.path, bbox: state.dem.bbox },
    terrain: { ...state.terrain },
    floor: { ...state.floor },
    light: { ...state.light },
    solar: { ...state.solar },
    style: { ...state.style },
    clouds: { ...state.clouds },
    layers: structuredClone(state.layers),
    vector: { path: state.vector.path, enabled: state.vector.enabled, clip: state.vector.clip },
    cartography: { ...state.cartography },
    render: { long_side: longSide, quality, bit_depth: bitDepth },
  };
}


export { $, state, showToast, buildSpec };
