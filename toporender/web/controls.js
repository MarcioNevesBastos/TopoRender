import { importFiles } from "./vector-files.js";
import { $, state, showToast } from "./state.js";
import { uploadRawFile } from "./api.js";
import { schedulePreview, runHighResDownload } from "./preview.js";
import { initTerrariumMap, openTerrariumMap } from "./map.js";
import { refreshPaletteEditor } from "./settings.js";
import { editableAltitudeRange } from "./altitude.js";

const DEM_FORMATS = [".tif", ".tiff", ".png"];
const OVERLAY_FORMATS = [".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"];

function validateImportFile(file, formats, kind) {
  const suffix = file.name.toLowerCase().slice(file.name.toLowerCase().lastIndexOf("."));
  if (!formats.includes(suffix)) {
    throw new Error(`Formato não suportado para ${kind}. Use ${formats.join(", ")}.`);
  }
}

function clearElevationRange() {
  state.dem.elevation_range_m = null;
  state.solarPosition = null;
  document.dispatchEvent(new Event("toporender:solar-position"));
  refreshPaletteEditor();
}

function defaultCustomPalette(paletteId) {
  const range = editableAltitudeRange(state.dem.elevation_range_m);
  if (!range) return [];
  const palette = state.catalog?.palettes.find((item) => item.id === paletteId);
  const colors = palette?.stops || ["#31572c", "#fff3b0"];
  return [[range[0], colors[0]], [range[1], colors.at(-1)]];
}

async function uploadDemFile(file) {
  try {
    validateImportFile(file, DEM_FORMATS, "DEM");
    showToast(`Enviando ${file.name}…`);
    const info = await uploadRawFile(file, "/api/dem/upload");
    state.dem = { source: "file", path: info.path, bbox: null, label: info.name, elevation_range_m: null };
    clearElevationRange();
    state.tileEstimate = null;
    $("download-btn").disabled = false;
    const dims = info.width ? ` (${info.width}×${info.height} px)` : "";
    $("dem-status").textContent = `DEM local: ${info.name}${dims}`;
    setActiveSourceBtn("src-upload");
    document.querySelectorAll(".place-btn").forEach((b) => b.classList.remove("is-active"));
    state.fittedOnce = false;
    schedulePreview(10);
  } catch (err) {
    showToast(err.message, true);
  }
}

export async function uploadOverlayFile(file) {
  try {
    validateImportFile(file, OVERLAY_FORMATS, "sobreposição");
    showToast(`Carregando mapa ${file.name}…`);
    const info = await uploadRawFile(file, "/api/overlay/upload");
    state.style.overlay_path = info.path;
    $("overlay-status").textContent = `Mapa aplicado: ${info.name}`;
    $("overlay-controls").hidden = false;
    $("overlay-clear-btn").hidden = false;
    schedulePreview(10);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function uploadVectorFile(file, files = [file]) {
  try {
    const name = files.find(item => /\.shp$/i.test(item.name))?.name || file.name;
    showToast(`Importando ${name}…`);
    const info = await importFiles(files);
    if (!info) return;
    state.vector = {path: info.path, enabled: true, clip: false, name,
      feature_count: info.feature_count, source_crs: info.source_crs};
    syncVectorControls();
    schedulePreview(10);
  } catch (err) {
    showToast(err.message, true);
  }
}

/* ---------------- Sun Compass ---------------- */

function updateCompassUI() {
  const az = state.solar.enabled && state.solarPosition
    ? state.solarPosition.azimuth_deg : state.light.azimuth;
  const rad = (az * Math.PI) / 180;
  const r = 41;
  $("compass-sun").style.left = `${56 + Math.sin(rad) * r}px`;
  $("compass-sun").style.top = `${56 - Math.cos(rad) * r}px`;
  $("compass-ray").style.transform = `rotate(${az - 90}deg)`;
  $("out-az").textContent = `${Math.round(az)}°`;
}

function initCompass() {
  const el = $("sun-compass");
  let active = false;
  function setFromPointer(e) {
    const rect = el.getBoundingClientRect();
    const dx = e.clientX - (rect.left + rect.width / 2);
    const dy = e.clientY - (rect.top + rect.height / 2);
    let deg = (Math.atan2(dx, -dy) * 180) / Math.PI;
    if (deg < 0) deg += 360;
    state.light.azimuth = Math.round(deg) % 360;
    updateCompassUI();
    schedulePreview(25);
  }
  el.addEventListener("pointerdown", (e) => { active = true; el.setPointerCapture(e.pointerId); setFromPointer(e); });
  el.addEventListener("pointermove", (e) => { if (active) setFromPointer(e); });
  el.addEventListener("pointerup", () => { active = false; });
  el.addEventListener("pointercancel", () => { active = false; });
}

/* ---------------- Preset & Controls Sync ---------------- */

function setActiveSourceBtn(id) {
  ["src-demo", "src-upload", "src-bbox"].forEach((k) => $(k).classList.toggle("is-active", k === id));
  $("bbox-box").hidden = id !== "src-bbox";
}

function applyPreset(presetId) {
  const p = state.catalog?.presets?.find((x) => x.id === presetId);
  if (!p) return;
  state.preset = presetId;
  Object.assign(state.terrain, p.terrain);
  if (p.floor) {
    const keepFrame = { aspect_ratio: state.floor.aspect_ratio, padding: state.floor.padding };
    Object.assign(state.floor, p.floor, keepFrame);
  }
  Object.assign(state.light, p.light);
  const keepOv = {
    overlay_path: state.style.overlay_path,
    overlay_opacity: state.style.overlay_opacity,
    overlay_saturation: state.style.overlay_saturation,
  };
  Object.assign(state.style, p.style, keepOv);
  syncInputsFromState();
  document.querySelectorAll(".preset-card").forEach((c) => c.classList.toggle("is-active", c.dataset.id === presetId));
  schedulePreview(15);
}

function syncInputsFromState() {
  syncTerrain();
  syncStyle();
  syncVectorControls();
  syncCartography();
}

function syncCartography() {
  const controls = {
    "cart-contours": "contours_enabled", "cart-contour-interval": "contour_interval_m",
    "cart-scale": "scale_bar_enabled", "cart-scale-anchor": "scale_anchor",
    "cart-north": "north_arrow_enabled", "cart-north-anchor": "north_anchor",
    "cart-grid": "grid_enabled", "cart-grid-interval": "grid_interval",
    "cart-grid-crs": "grid_crs", "cart-labels": "labels_enabled",
    "cart-line-color": "line_color", "cart-line-width": "line_width",
  };
  for (const [id, key] of Object.entries(controls)) {
    const control = $(id);
    control.value = state.cartography[key];
    if (control.type === "checkbox") control.checked = state.cartography[key];
  }
}

function syncVectorControls() {
  const loaded = Boolean(state.vector.path);
  $("vector-enabled").checked = state.vector.enabled;
  $("vector-clip").checked = state.vector.clip;
  $("vector-enabled").disabled = !loaded;
  $("vector-clip").disabled = !loaded;
  $("vector-clear-btn").hidden = !loaded;
  const details = [state.vector.name || state.vector.path?.split(/[\\/]/).pop()];
  if (state.vector.feature_count) details.push(`${state.vector.feature_count} feições`);
  if (state.vector.source_crs) details.push(state.vector.source_crs);
  $("vector-status").textContent = loaded ? details.join(" · ") : "Nenhum limite carregado";
}

function syncTerrain() {
  // Terrain & Framing
  $("sel-aspect").value = state.floor.aspect_ratio;
  $("sl-padding").value = Math.round(state.floor.padding * 100);
  $("out-padding").textContent = `${Math.round(state.floor.padding * 100)}%`;
  $("sl-relief").value = (state.terrain.relief * 100).toFixed(1);
  $("out-relief").textContent = `${(state.terrain.relief * 100).toFixed(1)}%`;
  $("sl-detail").value = Math.round(state.terrain.detail * 100);
  $("out-detail").textContent = `${Math.round(state.terrain.detail * 100)}%`;
  $("sl-coast-lift").value = (state.terrain.coast_lift * 100).toFixed(1);
  $("out-coast-lift").textContent = `${(state.terrain.coast_lift * 100).toFixed(1)}%`;
  $("sl-smooth").value = state.terrain.smooth_px.toFixed(1);
  $("out-smooth").textContent = `${state.terrain.smooth_px.toFixed(1)} px`;
  $("chk-clamp-sea").checked = state.terrain.clamp_sea;

  // Floor & Ocean
  document.querySelectorAll(".floor-mode-btn").forEach((b) => b.classList.toggle("is-active", b.dataset.mode === state.floor.mode));
  $("floor-solid-box").hidden = state.floor.mode !== "solid";
  $("floor-ocean-box").hidden = state.floor.mode !== "ocean";
  $("col-floor").value = state.floor.color.toLowerCase();
  $("sl-sea-level").value = Math.round(state.floor.sea_level_m);
  $("out-sea-level").textContent = `${Math.round(state.floor.sea_level_m)} m`;
  $("col-oc-deep").value = state.floor.ocean_deep.toLowerCase();
  $("col-oc-shallow").value = state.floor.ocean_shallow.toLowerCase();
  $("sl-wave-str").value = Math.round(state.floor.wave_strength * 100);
  $("out-wave-str").textContent = `${Math.round(state.floor.wave_strength * 100)}%`;
  $("sl-wave-scale").value = state.floor.wave_scale.toFixed(1);
  $("out-wave-scale").textContent = `${state.floor.wave_scale.toFixed(1)}×`;
  $("sl-sun-glint").value = Math.round(state.floor.sun_glint * 100);
  $("out-sun-glint").textContent = `${Math.round(state.floor.sun_glint * 100)}%`;
  $("sl-sky-ref").value = Math.round(state.floor.sky_reflect * 100);
  $("out-sky-ref").textContent = `${Math.round(state.floor.sky_reflect * 100)}%`;
  $("sl-foam").value = Math.round(state.floor.coast_foam * 100);
  $("out-foam").textContent = `${Math.round(state.floor.coast_foam * 100)}%`;
}

function syncStyle() {
  // Style
  $("sel-palette").value = state.style.palette;
  refreshPaletteEditor();
  $("sel-tonemap").value = state.style.tonemap;
  $("chk-water").checked = state.style.water_enabled;
  $("sl-snow").value = Math.round(state.style.snow * 100);
  $("out-snow").textContent = `${Math.round(state.style.snow * 100)}%`;
  $("sl-aerial").value = Math.round(state.style.aerial_depth * 100);
  $("out-aerial").textContent = `${Math.round(state.style.aerial_depth * 100)}%`;

  // Light & Shadows
  updateCompassUI();
  $("sl-el").value = state.light.elevation;
  $("out-el").textContent = `${Math.round(state.light.elevation)}°`;
  syncSolarUI();
  $("sl-sun-angle").value = state.light.sun_angle;
  $("out-sun-angle").textContent = `${Number(state.light.sun_angle).toFixed(1)}°`;
  $("chk-sun-auto").checked = state.light.sun_color_auto;
  $("chk-cast-shadows").checked = state.light.cast_shadows;
  $("shadow-sliders").hidden = !state.light.cast_shadows;
  $("sl-sh-str").value = Math.round(state.light.shadow_strength * 100);
  $("out-sh-str").textContent = `${Math.round(state.light.shadow_strength * 100)}%`;
  $("sl-sh-blur").value = Number(state.light.shadow_blur).toFixed(1);
  $("out-sh-blur").textContent = `${Number(state.light.shadow_blur).toFixed(1)} px`;
  $("sl-sh-lift").value = Math.round(state.light.shadow_lift * 100);
  $("out-sh-lift").textContent = `${Math.round(state.light.shadow_lift * 100)}%`;
  $("sl-sun-i").value = state.light.sun_intensity;
  $("out-sun-i").textContent = Number(state.light.sun_intensity).toFixed(1);
  $("sl-sky-i").value = state.light.sky_intensity;
  $("out-sky-i").textContent = Number(state.light.sky_intensity).toFixed(2);
  $("sl-bnc-i").value = state.light.bounce_intensity;
  $("out-bnc-i").textContent = Number(state.light.bounce_intensity).toFixed(2);
  $("sl-ao").value = Math.round(state.light.ambient_occlusion * 100);
  $("out-ao").textContent = `${Math.round(state.light.ambient_occlusion * 100)}%`;
  $("sl-alpenglow").value = Math.round(state.light.alpenglow * 100);
  $("out-alpenglow").textContent = `${Math.round(state.light.alpenglow * 100)}%`;
  $("sl-rough").value = Math.round(state.light.roughness * 100);
  $("out-rough").textContent = `${Math.round(state.light.roughness * 100)}%`;
  $("sl-exp").value = state.light.exposure;
  $("out-exp").textContent = `${state.light.exposure >= 0 ? "+" : ""}${Number(state.light.exposure).toFixed(2)}`;
  $("col-sun").value = state.light.sun_tint.toLowerCase();
  $("col-sky").value = state.light.sky_tint.toLowerCase();

  // Clouds
  $("cloud-sliders").hidden = state.clouds.type === "none";
  document.querySelectorAll(".cloud-type-btn").forEach((b) => b.classList.toggle("is-active", b.dataset.id === state.clouds.type));
  document.querySelectorAll(".cloud-target-btn").forEach((b) => b.classList.toggle("is-active", b.dataset.target === state.clouds.target));
  $("out-c-seed").textContent = state.clouds.seed;
}

function syncSolarUI() {
  const solar = state.solar;
  $("solar-status").classList.remove("is-error");
  updateCompassUI();
  $("chk-solar-enabled").checked = solar.enabled;
  $("solar-fields").hidden = !solar.enabled;
  $("solar-date").value = solar.local_date || "";
  $("solar-time").value = solar.local_time || "";
  $("solar-timezone").value = solar.timezone || "UTC";
  $("solar-latitude").value = solar.latitude ?? "";
  $("solar-longitude").value = solar.longitude ?? "";
  $("sl-el").disabled = solar.enabled;
  $("sun-compass").classList.toggle("is-solar", solar.enabled);
  const position = state.solarPosition;
  if (!solar.enabled) {
    $("sl-el").value = state.light.elevation;
    $("out-el").textContent = Math.round(state.light.elevation) + "°";
    $("solar-status").textContent = "Modo manual: direção e altura do Sol ficam sob controle do compasso.";
  } else if (!position) {
    $("solar-status").textContent = "Informe data, hora e fuso; as coordenadas podem vir do centro do DEM.";
  } else {
    $("solar-status").textContent = solarStatus(position);
    $("out-az").textContent = Math.round(position.azimuth_deg) + "°";
    $("out-el").textContent = position.elevation_deg.toFixed(1) + "°";
    $("sl-el").value = Math.max(4, Math.min(85, position.elevation_deg));
  }
}

function solarStatus(position) {
  const location = Number.isFinite(position.latitude) && Number.isFinite(position.longitude)
    ? " Local " + position.latitude.toFixed(3) + "°, " + position.longitude.toFixed(3) + "°." : "";
  const summary = position.is_above_horizon
    ? "Azimute " + position.azimuth_deg.toFixed(1) + "°, altura "
      + position.elevation_deg.toFixed(1) + "°. Posição aplicada ao relevo." + location
    : "Sol abaixo do horizonte. Luz direta e sombras solares desligadas; luz do céu mantida." + location;
  return position.ambiguous_local_time
    ? summary + " Horário repetido: aplicada a primeira ocorrência ("
      + formatOffset(position.utc_offset_minutes) + ")." : summary;
}

function formatOffset(minutes) {
  const sign = minutes < 0 ? "−" : "+";
  const absolute = Math.abs(minutes);
  return "UTC" + sign + String(Math.floor(absolute / 60)).padStart(2, "0")
    + ":" + String(absolute % 60).padStart(2, "0");
}

function bindSlider(id, outId, fmt, setter) {
  $(id).addEventListener("input", (e) => {
    const v = Number(e.target.value);
    $(outId).textContent = fmt(v);
    setter(v);
    schedulePreview(30);
  });
}

function bindControls() {
  bindSources();
  bindVectors();
  bindCartography();
  bindTerrain();
  bindStyle();
  bindSolar();
  bindClouds();
}

function bindSolar() {
  const calculate = () => {
    state.solar.enabled = $("chk-solar-enabled").checked;
    state.solar.local_date = $("solar-date").value || null;
    state.solar.local_time = $("solar-time").value || null;
    state.solar.timezone = $("solar-timezone").value.trim();
    state.solar.latitude = $("solar-latitude").value === "" ? null : Number($("solar-latitude").value);
    state.solar.longitude = $("solar-longitude").value === "" ? null : Number($("solar-longitude").value);
    state.solarPosition = null;
    syncSolarUI();
    schedulePreview(15);
  };
  $("chk-solar-enabled").onchange = calculate;
  $("solar-calculate").onclick = () => {
    $("chk-solar-enabled").checked = true;
    calculate();
  };
  document.addEventListener("toporender:solar-position", syncSolarUI);
}

function bindCartography() {
  const toggles = [["cart-contours", "contours_enabled"], ["cart-scale", "scale_bar_enabled"],
    ["cart-north", "north_arrow_enabled"], ["cart-grid", "grid_enabled"], ["cart-labels", "labels_enabled"]];
  for (const [id, key] of toggles) {
    $(id).onchange = (event) => { state.cartography[key] = event.target.checked; schedulePreview(20); };
  }
  const numeric = [["cart-contour-interval", "contour_interval_m"], ["cart-grid-interval", "grid_interval"],
    ["cart-line-width", "line_width"]];
  for (const [id, key] of numeric) {
    $(id).onchange = (event) => { state.cartography[key] = Number(event.target.value); schedulePreview(20); };
  }
  const text = [["cart-scale-anchor", "scale_anchor"], ["cart-north-anchor", "north_anchor"],
    ["cart-grid-crs", "grid_crs"], ["cart-line-color", "line_color"]];
  for (const [id, key] of text) {
    $(id).onchange = (event) => { state.cartography[key] = event.target.value; schedulePreview(20); };
  }
}

function bindSources() {
  // Tabs
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("is-active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("is-active"));
      tab.classList.add("is-active");
      $(`pane-${tab.dataset.tab}`).classList.add("is-active");
    });
  });

  $("preview-res").onchange = (e) => { state.previewRes = Number(e.target.value); schedulePreview(10); };
  $("download-btn").onclick = runHighResDownload;
  bindVectors();

  // Source buttons
  $("src-demo").onclick = () => {
    state.dem = { source: "demo", path: null, bbox: null, label: "Demo Alpino", elevation_range_m: null };
    clearElevationRange();
    state.tileEstimate = null;
    $("download-btn").disabled = false;
    $("dem-status").textContent = "Terreno demonstrativo de alta definição (erosão fluvial)";
    setActiveSourceBtn("src-demo");
    document.querySelectorAll(".place-btn").forEach((b) => b.classList.remove("is-active"));
    state.fittedOnce = false;
    schedulePreview(10);
  };
  $("src-upload").onclick = () => $("dem-file-input").click();
  $("dem-file-input").onchange = (e) => {
    const f = e.target.files?.[0];
    if (f) uploadDemFile(f);
    e.target.value = "";
  };
  $("src-bbox").onclick = () => {
    setActiveSourceBtn("src-bbox");
    openTerrariumMap();
  };
  $("apply-bbox").onclick = () => {
    const w = Number($("bbox-w").value), s = Number($("bbox-s").value);
    const e = Number($("bbox-e").value), n = Number($("bbox-n").value);
    if (!(w >= -180 && e <= 180 && s >= -85 && n <= 85 && w < e && s < n)) {
      showToast("Coordenadas inválidas (Oeste < Leste e Sul < Norte)", true); return;
    }
    if (state.tileEstimate?.downloadable !== true) {
      showToast("Aguarde uma estimativa válida ou reduza a área", true); return;
    }
    state.dem = { source: "terrarium", path: null, bbox: [w, s, e, n], label: "Área customizada", elevation_range_m: null };
    clearElevationRange();
    $("dem-status").textContent = `Terrarium: [${w.toFixed(2)}, ${s.toFixed(2)}, ${e.toFixed(2)}, ${n.toFixed(2)}]`;
    state.fittedOnce = false;
    schedulePreview(10);
  };
  initTerrariumMap();
}

function bindVectors() {
  $("vector-upload-btn").onclick = () => $("vector-file-input").click();
  $("vector-file-input").onchange = (event) => {
    const file = event.target.files?.[0];
    if (file) uploadVectorFile(file, Array.from(event.target.files));
    event.target.value = "";
  };
  $("vector-enabled").onchange = (event) => {
    state.vector.enabled = event.target.checked;
    schedulePreview(20);
  };
  $("vector-clip").onchange = (event) => {
    state.vector.clip = event.target.checked;
    schedulePreview(20);
  };
  $("vector-clear-btn").onclick = () => {
    state.vector = {path: null, enabled: false, clip: false, name: ""};
    syncVectorControls();
    schedulePreview(20);
  };
}

function bindTerrain() {
  // Framing & Terrain sliders
  $("sel-aspect").onchange = (e) => { state.floor.aspect_ratio = e.target.value; state.fittedOnce = false; schedulePreview(15); };
  bindSlider("sl-padding", "out-padding", (v) => `${v}%`, (v) => { state.floor.padding = v / 100; });
  bindSlider("sl-relief", "out-relief", (v) => `${v.toFixed(1)}%`, (v) => { state.terrain.relief = v / 100; });
  bindSlider("sl-detail", "out-detail", (v) => `${v}%`, (v) => { state.terrain.detail = v / 100; });
  bindSlider("sl-coast-lift", "out-coast-lift", (v) => `${v.toFixed(1)}%`, (v) => { state.terrain.coast_lift = v / 100; });
  bindSlider("sl-smooth", "out-smooth", (v) => `${v.toFixed(1)} px`, (v) => { state.terrain.smooth_px = v; });
  $("chk-clamp-sea").onchange = (e) => { state.terrain.clamp_sea = e.target.checked; schedulePreview(20); };

  // Floor & Realistic Ocean
  document.querySelectorAll(".floor-mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.floor.mode = btn.dataset.mode;
      syncInputsFromState();
      schedulePreview(15);
    });
  });
  $("col-floor").oninput = (e) => { state.floor.color = e.target.value; schedulePreview(20); };
  document.querySelectorAll(".swatch-dot").forEach((dot) => {
    dot.addEventListener("click", () => {
      state.floor.color = dot.dataset.color;
      $("col-floor").value = dot.dataset.color;
      schedulePreview(15);
    });
  });
  $("col-oc-deep").oninput = (e) => { state.floor.ocean_deep = e.target.value; schedulePreview(20); };
  $("col-oc-shallow").oninput = (e) => { state.floor.ocean_shallow = e.target.value; schedulePreview(20); };
  bindSlider("sl-sea-level", "out-sea-level", (v) => `${v} m`, (v) => { state.floor.sea_level_m = v; });
  bindSlider("sl-wave-str", "out-wave-str", (v) => `${v}%`, (v) => { state.floor.wave_strength = v / 100; });
  bindSlider("sl-wave-scale", "out-wave-scale", (v) => `${v.toFixed(1)}×`, (v) => { state.floor.wave_scale = v; });
  bindSlider("sl-sun-glint", "out-sun-glint", (v) => `${v}%`, (v) => { state.floor.sun_glint = v / 100; });
  bindSlider("sl-sky-ref", "out-sky-ref", (v) => `${v}%`, (v) => { state.floor.sky_reflect = v / 100; });
  bindSlider("sl-foam", "out-foam", (v) => `${v}%`, (v) => { state.floor.coast_foam = v / 100; });
}

function bindStyle() {
  // Overlay
  $("overlay-upload-btn").onclick = () => $("overlay-file-input").click();
  $("overlay-file-input").onchange = (e) => {
    const f = e.target.files?.[0];
    if (f) uploadOverlayFile(f);
    e.target.value = "";
  };
  $("overlay-clear-btn").onclick = () => {
    state.style.overlay_path = null;
    $("overlay-status").textContent = "Nenhuma imagem aplicada";
    $("overlay-controls").hidden = true;
    $("overlay-clear-btn").hidden = true;
    schedulePreview(10);
  };
  bindSlider("sl-ov-opacity", "out-ov-opacity", (v) => `${v}%`, (v) => { state.style.overlay_opacity = v / 100; });
  bindSlider("sl-ov-sat", "out-ov-sat", (v) => `${v}%`, (v) => { state.style.overlay_saturation = v / 100; });

  // Style
  $("sel-palette").onchange = (e) => {
    const previous = state.style.palette;
    if (e.target.value === "custom" && !state.style.custom_palette.length)
      state.style.custom_palette = defaultCustomPalette(previous);
    state.style.palette = e.target.value;
    refreshPaletteEditor();
    schedulePreview(15);
  };
  $("sel-tonemap").onchange = (e) => { state.style.tonemap = e.target.value; schedulePreview(15); };
  $("chk-water").onchange = (e) => { state.style.water_enabled = e.target.checked; schedulePreview(15); };
  bindSlider("sl-snow", "out-snow", (v) => `${v}%`, (v) => { state.style.snow = v / 100; });
  bindSlider("sl-aerial", "out-aerial", (v) => `${v}%`, (v) => { state.style.aerial_depth = v / 100; });

  // Light & Shadows
  bindSlider("sl-el", "out-el", (v) => `${v}°`, (v) => { state.light.elevation = v; });
  bindSlider("sl-sun-angle", "out-sun-angle", (v) => `${v.toFixed(1)}°`, (v) => { state.light.sun_angle = v; });
  $("chk-sun-auto").onchange = (e) => { state.light.sun_color_auto = e.target.checked; schedulePreview(15); };
  $("chk-cast-shadows").onchange = (e) => {
    state.light.cast_shadows = e.target.checked;
    $("shadow-sliders").hidden = !e.target.checked;
    schedulePreview(15);
  };
  bindSlider("sl-sh-str", "out-sh-str", (v) => `${v}%`, (v) => { state.light.shadow_strength = v / 100; });
  bindSlider("sl-sh-blur", "out-sh-blur", (v) => `${v.toFixed(1)} px`, (v) => { state.light.shadow_blur = v; });
  bindSlider("sl-sh-lift", "out-sh-lift", (v) => `${v}%`, (v) => { state.light.shadow_lift = v / 100; });
  bindSlider("sl-sun-i", "out-sun-i", (v) => v.toFixed(1), (v) => { state.light.sun_intensity = v; });
  bindSlider("sl-sky-i", "out-sky-i", (v) => v.toFixed(2), (v) => { state.light.sky_intensity = v; });
  bindSlider("sl-bnc-i", "out-bnc-i", (v) => v.toFixed(2), (v) => { state.light.bounce_intensity = v; });
  bindSlider("sl-ao", "out-ao", (v) => `${v}%`, (v) => { state.light.ambient_occlusion = v / 100; });
  bindSlider("sl-alpenglow", "out-alpenglow", (v) => `${v}%`, (v) => { state.light.alpenglow = v / 100; });
  bindSlider("sl-rough", "out-rough", (v) => `${v}%`, (v) => { state.light.roughness = v / 100; });
  bindSlider("sl-exp", "out-exp", (v) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}`, (v) => { state.light.exposure = v; });
  $("col-sun").oninput = (e) => { state.light.sun_tint = e.target.value; state.light.sun_color_auto = false; $("chk-sun-auto").checked = false; schedulePreview(20); };
  $("col-sky").oninput = (e) => { state.light.sky_tint = e.target.value; schedulePreview(20); };
}

function bindClouds() {
  // Clouds
  document.querySelectorAll(".cloud-target-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.clouds.target = btn.dataset.target;
      syncInputsFromState();
      schedulePreview(20);
    });
  });
  bindSlider("sl-c-cov", "out-c-cov", (v) => `${v}%`, (v) => { state.clouds.coverage = v / 100; });
  bindSlider("sl-c-op", "out-c-op", (v) => `${v}%`, (v) => { state.clouds.opacity = v / 100; });
  bindSlider("sl-c-sh", "out-c-sh", (v) => `${v}%`, (v) => { state.clouds.shadow = v / 100; });
  bindSlider("sl-c-h", "out-c-h", (v) => `${v} m`, (v) => { state.clouds.height_m = v; });
  bindSlider("sl-c-scale", "out-c-scale", (v) => `${v}`, (v) => { state.clouds.scale = v; });
  bindSlider("sl-c-wind", "out-c-wind", (v) => `${v}°`, (v) => { state.clouds.wind_deg = v; });
  bindSlider("sl-c-od", "out-c-od", (v) => `${v}×`, (v) => { state.clouds.optical_depth = v; });
  $("btn-cloud-seed").onclick = () => {
    state.clouds.seed = Math.floor(Math.random() * 99999);
    $("out-c-seed").textContent = state.clouds.seed;
    schedulePreview(15);
  };

  // Cloud Brush
  function setBrushMode(mode) {
    state.brushMode = state.brushMode === mode ? "off" : mode;
    $("brush-add").classList.toggle("is-active", state.brushMode === "add");
    $("brush-erase").classList.toggle("is-active", state.brushMode === "erase");
    $("viewport").classList.toggle("is-painting", state.brushMode !== "off");
    $("brush-hint").textContent = state.brushMode === "off"
      ? "Ative Pintar ou Apagar e arraste sobre qualquer parte da imagem."
      : `Modo ${state.brushMode === "add" ? "Pintar" : "Apagar"} ativo — arraste no mapa (clique no botão para sair).`;
  }
  $("brush-add").onclick = () => setBrushMode("add");
  $("brush-erase").onclick = () => setBrushMode("erase");
  $("brush-undo").onclick = () => {
    const n = state.paintHistory.pop();
    if (n) { state.clouds.paint.splice(-n, n); schedulePreview(15); }
  };
  $("brush-clear").onclick = () => {
    state.clouds.paint = [];
    state.paintHistory = [];
    schedulePreview(15);
  };
  $("sl-brush-r").oninput = (e) => {
    const v = Number(e.target.value);
    $("out-brush-r").textContent = `${v}%`;
    state.brushRadius = v / 100;
  };
}


export { bindControls, initCompass, uploadDemFile, uploadVectorFile, setActiveSourceBtn, applyPreset, syncInputsFromState };
