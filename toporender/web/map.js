import { $, state, showToast } from "./state.js";

const TILE_SIZE = 256;
const MAX_ZOOM = 15;
const ESTIMATE_ZOOM = 4;
const tiles = new Map();
let initialized = false;
let centerX = 0;
let centerY = 0;
let zoom = ESTIMATE_ZOOM;
let drag = null;
let selecting = false;
let estimateRequest = 0;
let estimateTimer;

function readBBox() {
  const values = ["bbox-w", "bbox-s", "bbox-e", "bbox-n"].map((id) => {
    const value = $(id).value;
    return value === "" ? NaN : Number(value);
  });
  const [west, south, east, north] = values;
  return values.every(Number.isFinite) && west >= -180 && east <= 180 && west < east
    && south >= -85 && north <= 85 && south < north ? values : null;
}

function pixelX(lon, level) {
  return (lon + 180) / 360 * TILE_SIZE * 2 ** level;
}

function pixelY(lat, level) {
  const bounded = Math.max(-85, Math.min(85, lat));
  return (1 - Math.asinh(Math.tan(bounded * Math.PI / 180)) / Math.PI) / 2
    * TILE_SIZE * 2 ** level;
}

function fittedZoom(bbox) {
  const target = Math.min(320, $("terrarium-map").width * 0.6, $("terrarium-map").height * 0.6);
  let fitted = 0;
  for (let level = 0; level <= MAX_ZOOM; level++) {
    const spanX = pixelX(bbox[2], level) - pixelX(bbox[0], level);
    const spanY = pixelY(bbox[1], level) - pixelY(bbox[3], level);
    if (Math.max(spanX, spanY) > target) break;
    fitted = level;
  }
  return fitted;
}

function focusBBox(bbox) {
  zoom = fittedZoom(bbox);
  centerX = (pixelX(bbox[0], zoom) + pixelX(bbox[2], zoom)) / 2;
  centerY = (pixelY(bbox[1], zoom) + pixelY(bbox[3], zoom)) / 2;
}

function selectionBounds(bbox, left, top) {
  const x0 = pixelX(bbox[0], zoom) - left;
  const x1 = pixelX(bbox[2], zoom) - left;
  const y0 = pixelY(bbox[3], zoom) - top;
  const y1 = pixelY(bbox[1], zoom) - top;
  return {x: x0, y: y0, width: x1 - x0, height: y1 - y0};
}

function tileImage(context, x, y, left, top) {
  const count = 2 ** zoom;
  const wrappedX = ((x % count) + count) % count;
  const boundedY = Math.max(0, Math.min(count - 1, y));
  const url = `/api/tiles/preview/${zoom}/${wrappedX}/${boundedY}.png`;
  let image = tiles.get(url);
  if (!image) {
    image = new Image();
    image.onload = drawMap;
    image.onerror = () => { $("map-status").textContent = "Mapa Terrarium indisponível; a cena atual foi preservada."; };
    tiles.set(url, image);
    image.src = url;
  }
  if (image.complete && image.naturalWidth) {
    context.drawImage(image, x * TILE_SIZE - left, y * TILE_SIZE - top, TILE_SIZE, TILE_SIZE);
  }
}

function drawSelection(context, left, top) {
  const bbox = readBBox();
  if (bbox) {
    const rect = selectionBounds(bbox, left, top);
    context.fillStyle = "rgba(255, 191, 71, 0.20)";
    context.strokeStyle = "#ffc45b";
    context.lineWidth = 2;
    context.fillRect(rect.x, rect.y, rect.width, rect.height);
    context.strokeRect(rect.x, rect.y, rect.width, rect.height);
  }
  if (!drag || !drag.select) return;
  const end = drag.current || drag.start;
  const x = Math.min(drag.start.x, end.x), y = Math.min(drag.start.y, end.y);
  context.strokeStyle = "#ffffff";
  context.setLineDash([5, 4]);
  context.strokeRect(x, y, Math.abs(end.x - drag.start.x), Math.abs(end.y - drag.start.y));
  context.setLineDash([]);
}

function drawMap() {
  const canvas = $("terrarium-map");
  const context = canvas.getContext("2d");
  const left = centerX - canvas.width / 2, top = centerY - canvas.height / 2;
  context.fillStyle = "#26352f";
  context.fillRect(0, 0, canvas.width, canvas.height);
  const x0 = Math.floor(left / TILE_SIZE), x1 = Math.floor((left + canvas.width) / TILE_SIZE);
  const y0 = Math.floor(top / TILE_SIZE), y1 = Math.floor((top + canvas.height) / TILE_SIZE);
  for (let y = y0; y <= y1; y++) {
    for (let x = x0; x <= x1; x++) tileImage(context, x, y, left, top);
  }
  drawSelection(context, left, top);
  $("map-zoom-label").textContent = `z${zoom}`;
}

function pointerPoint(event) {
  const canvas = $("terrarium-map"), rect = canvas.getBoundingClientRect();
  return {x: (event.clientX - rect.left) * canvas.width / Math.max(rect.width, 1),
    y: (event.clientY - rect.top) * canvas.height / Math.max(rect.height, 1)};
}

function worldToCoordinates(point) {
  const canvas = $("terrarium-map");
  const world = TILE_SIZE * 2 ** zoom;
  const x = centerX - canvas.width / 2 + point.x;
  const y = Math.max(0, Math.min(world, centerY - canvas.height / 2 + point.y));
  const lon = x / world * 360 - 180;
  const lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * y / world))) * 180 / Math.PI;
  return [lon, lat];
}

function setBBoxFields(bbox) {
  ["bbox-w", "bbox-s", "bbox-e", "bbox-n"].forEach((id, index) => {
    $(id).value = bbox[index].toFixed(5);
  });
}

function applySelection(start, end) {
  if (Math.abs(end.x - start.x) < 4 || Math.abs(end.y - start.y) < 4) return;
  const first = worldToCoordinates(start), second = worldToCoordinates(end);
  const bbox = [Math.min(first[0], second[0]), Math.min(first[1], second[1]),
    Math.max(first[0], second[0]), Math.max(first[1], second[1])];
  if (bbox[0] >= bbox[2] || bbox[1] >= bbox[3]) return;
  setBBoxFields(bbox);
  focusBBox(bbox);
  refreshTileEstimate();
}

function setSelectionMode(enabled) {
  selecting = enabled;
  const button = $("map-select-toggle");
  button.classList.toggle("is-active", enabled);
  button.setAttribute("aria-pressed", String(enabled));
  button.textContent = enabled ? "Cancelar seleção" : "Selecionar área";
  $("terrarium-map").classList.toggle("is-selecting", enabled);
}

function handlePointerDown(event) {
  if (event.button !== 0) return;
  event.preventDefault();
  const point = pointerPoint(event);
  $("terrarium-map").setPointerCapture(event.pointerId);
  drag = {start: point, last: point, current: point, select: selecting};
}

function handlePointerMove(event) {
  if (!drag) return;
  const point = pointerPoint(event);
  if (!drag.select) {
    centerX -= point.x - drag.last.x;
    centerY -= point.y - drag.last.y;
  }
  drag.last = point;
  drag.current = point;
  drawMap();
}

function handlePointerUp(event) {
  if (!drag) return;
  const current = pointerPoint(event), finished = drag;
  drag = null;
  if (finished.select) {
    applySelection(finished.start, current);
    setSelectionMode(false);
  }
  drawMap();
}

function zoomMap(delta) {
  zoom = Math.max(0, Math.min(MAX_ZOOM, zoom + delta));
  drawMap();
}

function handleMapKey(event) {
  const pan = {ArrowLeft: [-40, 0], ArrowRight: [40, 0], ArrowUp: [0, -40], ArrowDown: [0, 40]}[event.key];
  if (pan) {
    event.preventDefault();
    centerX += pan[0];
    centerY += pan[1];
    drawMap();
  } else if (event.key === "+" || event.key === "=") zoomMap(1);
  else if (event.key === "-") zoomMap(-1);
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KiB", "MiB", "GiB"];
  let value = bytes / 1024, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
  return `${value.toFixed(1)} ${units[unit]}`;
}

function estimateLabel(estimate) {
  const storage = estimate.estimated_bytes === null
    ? "armazenamento indisponível sem amostras no cache"
    : `aprox. ${formatBytes(estimate.estimated_bytes)}`;
  const limit = estimate.downloadable ? "" : " · excede o limite de 1024 tiles";
  return `Zoom ${estimate.zoom} · ${estimate.tile_count} tiles · ${storage}${limit}`;
}

function updateEstimateControls(estimate, failed = false) {
  $("bbox-estimate").textContent = failed ? "Falha na estimativa; ajuste a área e tente novamente." : estimateLabel(estimate);
  $("bbox-estimate").classList.toggle("is-error", failed || !estimate.downloadable);
  $("apply-bbox").disabled = failed || !estimate.downloadable;
  if (state.dem.source === "terrarium") $("download-btn").disabled = failed || !estimate.downloadable;
}

export async function refreshTileEstimate() {
  const bbox = readBBox(), estimateBox = $("bbox-estimate");
  const request = ++estimateRequest;
  if (!bbox) {
    state.tileEstimate = null;
    estimateBox.textContent = "Coordenadas inválidas. Confira oeste, sul, leste e norte.";
    estimateBox.classList.add("is-error");
    $("apply-bbox").disabled = true;
    if (state.dem.source === "terrarium") $("download-btn").disabled = true;
    return;
  }
  state.tileEstimate = null;
  estimateBox.textContent = "Estimando tiles…";
  estimateBox.classList.remove("is-error");
  $("apply-bbox").disabled = true;
  if (state.dem.source === "terrarium") $("download-btn").disabled = true;
  try {
    const response = await fetch("/api/tiles/estimate", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({bbox, long_side: Number($("export-res").value) || 4096})});
    if (!response.ok) throw new Error("estimativa indisponível");
    const estimate = await response.json();
    if (request !== estimateRequest) return;
    state.tileEstimate = estimate;
    updateEstimateControls(estimate);
  } catch {
    if (request === estimateRequest) {
      state.tileEstimate = null;
      updateEstimateControls({downloadable: false}, true);
      $("map-status").textContent = "A estimativa falhou; a cena atual foi preservada.";
      $("map-status").classList.add("is-error");
    }
  }
}

function scheduleEstimate() {
  clearTimeout(estimateTimer);
  estimateTimer = setTimeout(refreshTileEstimate, 250);
  const bbox = readBBox();
  if (bbox) focusBBox(bbox);
  drawMap();
}

export function openTerrariumMap() {
  const bbox = readBBox();
  if (bbox) focusBBox(bbox);
  $("map-status").textContent = "";
  $("map-status").classList.remove("is-error");
  drawMap();
  refreshTileEstimate();
}

export function initTerrariumMap() {
  if (initialized) return;
  initialized = true;
  const canvas = $("terrarium-map");
  canvas.addEventListener("pointerdown", handlePointerDown);
  canvas.addEventListener("pointermove", handlePointerMove);
  canvas.addEventListener("pointerup", handlePointerUp);
  canvas.addEventListener("pointercancel", handlePointerUp);
  canvas.addEventListener("keydown", handleMapKey);
  canvas.addEventListener("wheel", (event) => { event.preventDefault(); zoomMap(event.deltaY < 0 ? 1 : -1); }, {passive: false});
  $("map-select-toggle").addEventListener("click", () => setSelectionMode(!selecting));
  $("map-zoom-in").addEventListener("click", () => zoomMap(1));
  $("map-zoom-out").addEventListener("click", () => zoomMap(-1));
  ["bbox-w", "bbox-s", "bbox-e", "bbox-n"].forEach((id) => $(id).addEventListener("input", scheduleEstimate));
  $("export-res").addEventListener("change", refreshTileEstimate);
}
