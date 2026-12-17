import { $, showToast } from "./state.js";

const resources = new Map();
let map, tiles, drawn, revision = 0, signature;
const background = "#232931";

async function readGeometry(path) {
  const response = await fetch("/api/vector/geometry", {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({path}),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Não foi possível abrir a geometria");
  return data;
}

function resource(path) {
  if (!resources.has(path)) {
    const loading = readGeometry(path).catch(error => {
      if (resources.get(path) === loading) resources.delete(path);
      throw error;
    });
    resources.set(path, loading);
  }
  return resources.get(path);
}

function updateScale() {
  $("zoom-readout").textContent = "z" + map.getZoom();
  const center = map.getCenter();
  $("status-resolution").textContent = center.lat.toFixed(4) + "°, " + center.lng.toFixed(4) + "°";
  $("status-zoom").textContent = "WGS 84";
  $("status-time").textContent = tiles ? "OpenStreetMap" : "Vetorial 2D";
}

function initMap() {
  const L = window.L;
  map = L.map("vector-map", {preferCanvas:true, zoomControl:false, zoomAnimation:false,
    zoomSnap:0.25, minZoom:0, maxZoom:22, attributionControl:false, renderer:L.canvas({padding:0.2})});
  L.control.attribution({prefix:false}).addTo(map);
  map.setView([0,0], 2);
  map.on("moveend", updateScale);
  drawn = L.featureGroup().addTo(map);
  new ResizeObserver(() => map.invalidateSize()).observe($("vector-map"));
}

function setBasemap(online, offline) {
  if (online && !tiles) {
    const source = window.L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxNativeZoom:19, maxZoom:22, noWrap:true,
      attribution:'© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
    });
    tiles = source;
    source.once("tileerror", () => {
      if (source !== tiles) return;
      offline();
      showToast("Mapa-base indisponível. Os vetores continuam disponíveis em 2D.");
    });
    source.addTo(map);
  } else if (!online && tiles) {
    tiles.remove();
    tiles = null;
  }
  updateScale();
}

function buildGroup(layer, geometries) {
  const L = window.L;
  const opacity = layer.opacity / 100;
  const shapes = geometries.filter(g => layer.kind === "mixed" || g.type.toLowerCase().endsWith(layer.kind));
  return L.geoJSON(shapes, {
    interactive:false,
    pointToLayer:(_, at) => L.circleMarker(at, {radius:layer.radius, interactive:false}),
    style:feature => ({color:layer.color, weight:layer.width, opacity,
      stroke:!feature.geometry.type.endsWith("Point"), fill:feature.geometry.type.endsWith("Point"),
      fillOpacity:opacity, interactive:false}),
  });
}

function fit(bounds) {
  if (bounds.isValid()) map.fitBounds(bounds, {paddingTopLeft:[32,68], paddingBottomRight:[32,28], maxZoom:17, animate:false});
  else showToast("Ative uma camada para enquadrar os vetores.");
}

export function navigate(action) {
  if (action === "fit") fit(drawn.getBounds());
  else map.setZoom(map.getZoom() + action);
}

export function mapArea() {
  const box = map.getBounds();
  return [Math.max(-180, box.getWest()), Math.max(-85, box.getSouth()),
    Math.min(180, box.getEast()), Math.min(85, box.getNorth())];
}

export function closeMap() {
  revision++;
  signature = null;
  resources.clear();
  drawn?.clearLayers();
  tiles?.remove();
  tiles = null;
}

export async function drawMap(layers, online, offline, focus) {
  const id = ++revision;
  try {
    if (!map) initMap();
    map.invalidateSize();
    setBasemap(online, offline);
    const paths = [...new Set(layers.map(layer => layer.path))];
    for (const path of resources.keys()) if (!paths.includes(path)) resources.delete(path);
    const visible = layers.filter(layer => layer.visible);
    const data = await Promise.all(visible.map(layer => resource(layer.path)));
    if (id !== revision) return;
    const groups = visible.map((layer, index) => buildGroup(layer, data[index]));
    drawn.clearLayers();
    for (const group of [...groups].reverse()) group.addTo(drawn);
    const key = JSON.stringify(paths.sort());
    if (focus) fit(groups[visible.indexOf(focus)].getBounds());
    else if (key !== signature) fit(drawn.getBounds());
    signature = key;
  } catch (error) {
    if (id === revision) showToast(error.message, true);
  }
}

export function mapImage() {
  const canvas = document.createElement("canvas");
  const view = $("vector-map").getBoundingClientRect();
  canvas.width = view.width;
  canvas.height = view.height;
  const context = canvas.getContext("2d");
  context.fillStyle = background;
  context.fillRect(0, 0, view.width, view.height);
  for (const source of $("vector-map").querySelectorAll(".leaflet-overlay-pane canvas")) {
    const box = source.getBoundingClientRect();
    context.drawImage(source, box.left-view.left, box.top-view.top, box.width, box.height);
  }
  return canvas;
}
