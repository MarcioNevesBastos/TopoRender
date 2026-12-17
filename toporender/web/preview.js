import { $, state, showToast, buildSpec } from "./state.js";
import { applyTransform, fitViewport, keepFrame } from "./viewport.js";
import { record } from "./history.js";
import { formatAltitudeRange } from "./altitude.js";

import { syncView, downloadView, mapImage, usesMap } from "./vector-view.js";

export function projectImage() {
  return usesMap(state) ? mapImage() : $("stage-img");
}

const client = crypto.randomUUID();
let generation = 0;
let timers = [];
let pendingSize;
let lastUrl;
let active;
let exporting;
let pendingFrame;
let georeferenced = false;
let exportControlsBound = false;

function updateExportControls() {
  const format = $("export-format");
  const geoOption = $("export-geotiff");
  geoOption.disabled = !georeferenced;
  if (!georeferenced && format.value === "geotiff") format.value = "png";
  $("export-format-hint").textContent = georeferenced
    ? "Este DEM tem CRS e transformação válidos."
    : "GeoTIFF requer um DEM georreferenciado.";
  $("download-btn").textContent = format.value === "geotiff"
    ? "Baixar GeoTIFF Alta Res."
    : "Baixar PNG Alta Res.";
}

function updateElevationRange(response) {
  const lower = Number(response.headers.get("X-Elevation-Min-M"));
  const upper = Number(response.headers.get("X-Elevation-Max-M"));
  if (!Number.isFinite(lower) || !Number.isFinite(upper) || lower >= upper) return;
  state.dem.elevation_range_m = [lower, upper];
  $("palette-range").textContent = `Faixa do DEM: ${formatAltitudeRange([lower, upper])} m`;
  $("palette-custom").disabled = false;
  document.dispatchEvent(new Event("toporender:elevation-range"));
}

function updateSolarPosition(response) {
  const azimuth = Number(response.headers.get("X-Solar-Azimuth"));
  const elevation = Number(response.headers.get("X-Solar-Elevation"));
  state.solarPosition = Number.isFinite(azimuth) && Number.isFinite(elevation) ? {
    azimuth_deg: azimuth,
    elevation_deg: elevation,
    is_above_horizon: response.headers.get("X-Solar-Above-Horizon") === "true",
    ambiguous_local_time: response.headers.get("X-Solar-Ambiguous") === "true",
    utc_offset_minutes: Number(response.headers.get("X-Solar-Offset-Minutes")),
    latitude: Number(response.headers.get("X-Solar-Latitude")),
    longitude: Number(response.headers.get("X-Solar-Longitude")),
  } : null;
  document.dispatchEvent(new Event("toporender:solar-position"));
}

export function updatePaletteRangeFromError(message) {
  const numeric = "-?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:e[+-]?\\d+)?";
  const match = String(message).match(new RegExp(
    `Faixa do DEM:\\s*(${numeric})\\s+até\\s*(${numeric})\\s+m`, "i"));
  if (!match) return false;
  const range = match.slice(1).map(Number);
  if (range[0] >= range[1]) return false;
  state.dem.elevation_range_m = range;
  $("palette-range").textContent = `Faixa do DEM: ${formatAltitudeRange(range)} m`;
  $("palette-custom").disabled = false;
  document.dispatchEvent(new Event("toporender:elevation-range"));
  return true;
}

export function setPendingFrame(frame) {
  pendingFrame = frame;
}

function updateActivity() {
  const current = exporting || active;
  $("perf-dot").classList.toggle("is-busy", Boolean(current));
  $("job").hidden = !current;
  if (!current || $("job").dataset.id === current.id) return;
  $("job").dataset.id = current.id;
  $("job-status").textContent = "Na fila";
  $("job-progress").value = 0;
  $("cancel").onclick = () => {
    if (current === active) invalidate();
    else cancel(current);
  };
}

async function progress(job) {
  if (job !== (exporting || active)) return;
  try {
    const response = await fetch("/api/jobs/" + job.id);
    const data = await response.json();
    if (!data.stage || job !== (exporting || active)) return;
    const eta = data.eta ? " · ~" + data.eta + " s" : "";
    $("job-status").textContent = data.stage + " · " + data.percent + "%" + eta;
    $("job-progress").value = data.percent;
  } catch {
    // A transient polling failure must not interrupt the main request.
  }
}

function cancel(job) {
  if (!job) return;
  job.controller.abort();
  fetch("/api/cancel/" + job.id, {method: "POST"}).catch(() => showToast("Falha ao cancelar", true));
}

function invalidate() {
  generation++;
  pendingSize = null;
  timers.forEach(clearTimeout);
  timers = [];
  cancel(active);
  active = null;
  updateActivity();
}

export function schedulePreview(delay = 35) {
  record();
  invalidate();
  if (syncView(schedulePreview)) return;
  updateExportControls();
  const version = generation;
  const sizes = new Map([[384, delay]]);
  if (state.previewRes > 384) sizes.set(Math.min(1024, state.previewRes), 300);
  if (state.previewRes > 1024) sizes.set(state.previewRes, 1000);
  for (const [size, wait] of sizes) {
    timers.push(setTimeout(() => {
      if (version !== generation) return;
      if (active) pendingSize = size;
      else run(false, size);
    }, wait));
  }
}

function updateFrame(previousWidth) {
  if (pendingFrame) {
    keepFrame();
    ({zoom: state.zoom, panX: state.panX, panY: state.panY} = pendingFrame);
    if (pendingFrame.frameWidth) state.zoom *= pendingFrame.frameWidth / state.imgW;
    pendingFrame = null;
    applyTransform();
  } else if (!state.fittedOnce) fitViewport(state.dem.source === "demo");
  else {
    state.zoom *= previousWidth / state.imgW;
    applyTransform();
  }
  state.fittedOnce = true;
}

async function display(response, job) {
  if (!exportControlsBound) {
    $("export-format").addEventListener("change", updateExportControls);
    exportControlsBound = true;
  }
  georeferenced = response.headers.get("X-Georeferenced") === "true";
  updateExportControls();
  const blob = await response.blob();
  if (active !== job) return;
  updateElevationRange(response);
  updateSolarPosition(response);
  const url = URL.createObjectURL(blob);
  const image = new Image();
  image.src = url;
  try {
    await image.decode();
    if (active !== job) return;
    const previousWidth = state.imgW;
    state.imgW = image.naturalWidth;
    state.imgH = image.naturalHeight;
    $("compare-before").style.width = state.imgW + "px";
    $("compare-before").style.height = state.imgH + "px";
    $("stage-img").src = url;
    updateFrame(previousWidth);
    if (lastUrl) URL.revokeObjectURL(lastUrl);
    lastUrl = url;
    const ms = response.headers.get("X-Render-Ms");
    const cache = response.headers.get("X-Render-Hits") ? " · cache" : "";
    const ex = response.headers.get("X-Render-Exag");
    $("perf-text").textContent = ms + " ms · " + state.imgW + "×" + state.imgH + " · " + ex + "×" + cache;
    $("status-resolution").textContent = state.imgW + " × " + state.imgH;
    $("status-zoom").textContent = "Zoom " + Math.round(state.zoom * 100) + "%";
    $("status-time").textContent = "Tempo " + ms + " ms";
  } finally {
    if (url !== lastUrl) URL.revokeObjectURL(url);
  }
}

async function download(response, job) {
  const data = await response.json();
  if (job.controller.signal.aborted) return;
  const link = document.createElement("a");
  link.href = data.url;
  link.download = data.filename;
  link.click();
  const label = data.format === "geotiff" ? "GeoTIFF" : "PNG";
  showToast(label + " " + data.width + "×" + data.height + " pronto em " + data.total_ms + " ms");
}

function request(job, output, size) {
  const quality = output ? (size >= 4096 ? "high" : "ultra") : (size >= 1536 ? "high" : "fast");
  const body = buildSpec(size, quality, output ? Number($("export-bits").value) : 8);
  body.output_format = output ? ($("export-format").value || "png") : "png";
  return fetch(output ? "/api/render" : "/api/preview", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Job": job.id, "X-Client": client},
    signal: job.controller.signal,
    body: JSON.stringify(body),
  });
}

async function run(output, size) {
  const job = {id: crypto.randomUUID(), controller: new AbortController()};
  if (output) exporting = job;
  else {
    cancel(active);
    active = job;
  }
  updateActivity();
  const timer = setInterval(() => progress(job), 400);
  try {
    const response = await request(job, output, size);
    if (!response.ok) throw new Error((await response.json()).error);
    await (output ? download : display)(response, job);
  } catch (err) {
    if (!job.controller.signal.aborted) {
      updatePaletteRangeFromError(err.message);
      $("palette-error").textContent = err.message;
      if (state.solar.enabled && /solar|fuso|horário|latitude|longitude|coordenadas/i.test(err.message)) {
        $("solar-status").textContent = err.message;
        $("solar-status").classList.add("is-error");
      }
      showToast(err.message, true);
    }
  } finally {
    clearInterval(timer);
    finish(job);
  }
}

export async function runHighResDownload() {
  if (usesMap(state)) return downloadView();
  const btn = $("download-btn");
  if (state.dem.source === "terrarium" && state.tileEstimate?.downloadable !== true) {
    showToast("Aguarde uma estimativa válida ou reduza a área", true);
    return;
  }
  btn.disabled = true;
  try {
    await run(true, Number($("export-res").value));
  } finally {
    btn.disabled = state.dem.source === "terrarium" && state.tileEstimate?.downloadable !== true;
  }
}


function finish(job) {
  if (job === exporting) exporting = null;
  else if (job === active) {
    active = null;
    if (pendingSize) {
      const size = pendingSize;
      pendingSize = null;
      run(false, size);
      return;
    }
  } else return;
  updateActivity();
}
