import { $, state } from "./state.js";
import { schedulePreview } from "./preview.js";
import { editableAltitudeRange, formatAltitudeRange } from "./altitude.js";

const KEY = "toporender.favorites.v1";
let catalog;

function getFavorites() {
  try { return JSON.parse(localStorage.getItem(KEY) || '{"presets":[],"palettes":[]}'); }
  catch { return {presets: [], palettes: []}; }
}

export function toggleFavorite(kind, id) {
  const favorites = getFavorites();
  favorites[kind] = favorites[kind].includes(id)
    ? favorites[kind].filter((item) => item !== id) : [...favorites[kind], id];
  localStorage.setItem(KEY, JSON.stringify(favorites));
  renderFavorites();
}

function renderFavorites() {
  if (!catalog) return;
  const root = $("favorites-list");
  root.replaceChildren();
  const favorites = getFavorites();
  for (const [kind, items] of [["presets", favorites.presets], ["palettes", favorites.palettes]]) {
    const collection = catalog[kind];
    for (const id of items) {
      const item = collection.find((entry) => entry.id === id);
      if (!item) continue;
      const button = document.createElement("button");
      button.className = "favorite-item";
      button.textContent = "★  " + item.name;
      button.onclick = () => {
        if (kind === "presets") $("preset-grid").querySelector('[data-id="' + id + '"]')?.click();
        else {
          state.style.palette = id;
          $("sel-palette").value = id;
          updateStars();
          schedulePreview(20);
        }
      };
      root.append(button);
    }
  }
}

function updateStars() {
  const favorites = getFavorites();
  document.querySelectorAll("[data-favorite-id]").forEach((button) => {
    const {favoriteId: id, favoriteKind: kind} = button.dataset;
    button.textContent = favorites[kind].includes(id) ? "★" : "☆";
    button.setAttribute("aria-pressed", String(favorites[kind].includes(id)));
  });
  const starred = favorites.palettes.includes(state.style.palette);
  $("favorite-palette").textContent = (starred ? "★" : "☆") + " Paleta atual";
}

function altitudeRange() {
  const range = state.dem.elevation_range_m;
  return Array.isArray(range) && range.length === 2 && range.every(Number.isFinite) && range[1] > range[0]
    ? range : null;
}

function paletteError(stops, range) {
  if (stops.length < 2 || stops.length > 32) return "Use de 2 a 32 paradas.";
  if (!range) return "Aguardando a faixa de altitude do DEM.";
  const [lower, upper] = editableAltitudeRange(range);
  if (stops.some(([altitude]) => !Number.isFinite(Number(altitude)) || altitude < lower || altitude > upper))
    return `Use altitudes entre ${formatAltitudeRange(range).replace(" a ", " e ")} m.`;
  if (stops.some((stop, index) => index > 0 && Number(stop[0]) <= Number(stops[index - 1][0])))
    return "As altitudes devem ser únicas e crescentes.";
  return "";
}

function updatePaletteStop(index, key, value) {
  const stops = state.style.custom_palette.map((stop) => [...stop]);
  stops[index][key] = key === 0 ? Number(value) : value;
  state.style.custom_palette = stops;
  $("palette-error").textContent = paletteError(stops, altitudeRange());
  schedulePreview(80);
}

function createPaletteStop(index, range) {
  const stop = state.style.custom_palette[index];
  const row = document.createElement("div");
  row.className = "palette-stop";
  const altitudeLabel = document.createElement("label");
  altitudeLabel.textContent = "Altitude (m)";
  const altitude = document.createElement("input");
  altitude.type = "number";
  altitude.step = "any";
  altitude.value = String(stop[0]);
  if (range) [altitude.min, altitude.max] = editableAltitudeRange(range).map(String);
  altitude.setAttribute("aria-label", `Altitude da parada ${index + 1} em metros`);
  altitude.addEventListener("change", (event) => updatePaletteStop(index, 0, event.target.value));
  altitudeLabel.append(altitude);
  const colorLabel = document.createElement("label");
  colorLabel.textContent = "Cor";
  const color = document.createElement("input");
  color.type = "color";
  color.value = stop[1];
  color.setAttribute("aria-label", `Cor da parada ${index + 1}`);
  color.addEventListener("change", (event) => updatePaletteStop(index, 1, event.target.value));
  colorLabel.append(color);
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "btn btn-ghost";
  remove.textContent = "×";
  remove.disabled = state.style.custom_palette.length <= 2;
  remove.setAttribute("aria-label", `Remover parada ${index + 1}`);
  remove.onclick = () => removePaletteStop(index);
  row.append(altitudeLabel, colorLabel, remove);
  return row;
}

function removePaletteStop(index) {
  state.style.custom_palette = state.style.custom_palette.filter((_, i) => i !== index);
  refreshPaletteEditor();
  schedulePreview(80);
}

function addPaletteStop() {
  const stops = state.style.custom_palette;
  const gaps = stops.slice(1).map((stop, index) => ({
    index: index + 1,
    gap: Number(stop[0]) - Number(stops[index][0]),
  })).sort((a, b) => b.gap - a.gap);
  const largest = gaps[0];
  if (!largest || largest.gap <= 0 || stops.length >= 32) return;
  const next = stops.map((stop) => [...stop]);
  const altitude = (Number(stops[largest.index - 1][0]) + Number(stops[largest.index][0])) / 2;
  next.splice(largest.index, 0, [altitude, stops[largest.index - 1][1]]);
  state.style.custom_palette = next;
  refreshPaletteEditor();
  schedulePreview(80);
}

export function refreshPaletteEditor() {
  const range = altitudeRange();
  const option = $("palette-custom");
  if (option) option.disabled = !range;
  const editor = $("custom-palette-editor");
  const visible = state.style.palette === "custom";
  editor.hidden = !visible;
  if (!visible) return;
  $("palette-range").textContent = range
    ? `Faixa do DEM: ${formatAltitudeRange(range)} m`
    : "Carregando faixa de altitude do DEM…";
  const stops = state.style.custom_palette;
  const root = $("palette-stops");
  root.replaceChildren(...stops.map((_, index) => createPaletteStop(index, range)));
  $("palette-error").textContent = paletteError(stops, range);
  $("palette-add-stop").disabled = stops.length >= 32 || !range;
}

function filterGroups(query) {
  const normalized = query.trim().toLocaleLowerCase("pt-BR");
  let visible = false;
  document.querySelectorAll(".sidebar-body .group").forEach((group) => {
    const match = !normalized || group.textContent.toLocaleLowerCase("pt-BR").includes(normalized);
    group.classList.toggle("filtered", !match);
    if (normalized && match) group.open = true;
    visible ||= match;
  });
  $("search-empty").hidden = visible;
  document.querySelectorAll(".tab-pane").forEach((pane) => {
    if (normalized) pane.open = true;
  });
}

function resizePanel(separator, property, min, max) {
  const layout = $("panel-resize").parentElement;
  let start;
  const defaultWidth = property === "--tools-width" ? 218 : 344;
  const width = () => Number(localStorage.getItem(property)) || defaultWidth;
  const update = (value) => {
    const next = Math.min(max, Math.max(min, value));
    layout.style.setProperty(property, next + "px");
    separator.setAttribute("aria-valuenow", String(next));
    localStorage.setItem(property, String(next));
  };
  update(width());
  separator.addEventListener("pointerdown", (event) => {
    start = event.clientX;
    separator.setPointerCapture(event.pointerId);
  });
  separator.addEventListener("pointermove", (event) => {
    if (start === undefined) return;
    const direction = property === "--tools-width" ? 1 : -1;
    update(width() + (event.clientX - start) * direction);
    start = event.clientX;
  });
  const stop = () => { start = undefined; };
  separator.addEventListener("pointerup", stop);
  separator.addEventListener("pointercancel", stop);
  separator.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    update(width() + (event.key === "ArrowRight" ? 16 : -16));
  });
}

async function runtimeStatus() {
  try {
    const response = await fetch("/api/status");
    if (!response.ok) return;
    const data = await response.json();
    $("status-cpu").textContent = "CPU " + (data.cpu_percent == null ? "—" : data.cpu_percent + "%");
    $("status-ram").textContent = "RAM " + (data.ram_mib == null ? "—" : data.ram_mib + " MiB");
  } catch { /* The Studio remains usable if the status poll fails. */ }
}

function bindNavigation() {
  if (window.matchMedia?.("(max-width: 620px)").matches) $("layout").classList.add("tools-collapsed");
  $("nav-open").onclick = () => $("project-open").click();
  $("nav-save").onclick = () => $("project-save").click();
  $("nav-copy").onclick = () => {
    const name = prompt("Salvar como", $("project-name").value);
    if (!name?.trim()) return;
    $("project-name").value = name.trim().slice(0, 80);
    $("project-save").click();
  };
  $("move-map").onclick = () => {
    if (state.brushMode !== "off") $("brush-" + state.brushMode).click();
  };
  $("paint-map").onclick = () => $("brush-add").click();
  $("erase-map").onclick = () => $("brush-erase").click();
  document.querySelectorAll(".tab").forEach(tab => {
    tab.addEventListener("click", () => {
      $("layout").classList.remove("inspector-collapsed");
      if (window.matchMedia("(max-width: 900px)").matches) $("layout").classList.add("show-inspector");
      if (window.matchMedia("(max-width: 620px)").matches) $("layout").classList.add("tools-collapsed");
      const pane = $("pane-" + tab.dataset.tab);
      pane.open = true;
      pane.scrollIntoView({block: "start"});
    });
  });
}

export function initSettings(data) {
  bindNavigation();
  catalog = data;
  $("settings-search").oninput = (event) => filterGroups(event.target.value);
  $("panel-toggle").onclick = () => $("layout").classList.toggle("tools-collapsed");
  $("inspector-toggle").onclick = () => {
    const compact = window.matchMedia?.("(max-width: 900px)")?.matches;
    $("layout").classList.toggle(compact ? "show-inspector" : "inspector-collapsed");
  };
  $("fullscreen").onclick = () => document.fullscreenElement
    ? document.exitFullscreen() : document.documentElement.requestFullscreen();
  $("favorite-palette").onclick = () => toggleFavorite("palettes", state.style.palette);
  $("sel-palette").addEventListener("change", () => { updateStars(); refreshPaletteEditor(); });
  $("palette-add-stop").onclick = addPaletteStop;
  document.addEventListener("toporender:elevation-range", refreshPaletteEditor);
  resizePanel($("panel-resize"), "--tools-width", 175, 520);
  resizePanel($("inspector-resize"), "--inspector-width", 220, 420);
  renderFavorites();
  updateStars();
  refreshPaletteEditor();
  runtimeStatus();
  setInterval(runtimeStatus, 3000);
}

export { updateStars };
