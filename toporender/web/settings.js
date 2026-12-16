import { $, state } from "./state.js";
import { schedulePreview } from "./preview.js";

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

function filterGroups(query) {
  const normalized = query.trim().toLocaleLowerCase("pt-BR");
  let visible = false;
  document.querySelectorAll(".sidebar .group").forEach((group) => {
    const match = !normalized || group.textContent.toLocaleLowerCase("pt-BR").includes(normalized);
    group.hidden = !match;
    visible ||= match;
  });
  $("search-empty").hidden = visible;
  document.querySelectorAll(".tab-pane").forEach((pane) => {
    pane.classList.toggle("search-active", Boolean(normalized));
  });
}

function resizePanel(separator, property, min, max) {
  const layout = $("panel-resize").parentElement;
  let start;
  const width = () => Number(localStorage.getItem(property) || (property === "--tools-width" ? 332 : 280));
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

export function initSettings(data) {
  catalog = data;
  $("settings-search").oninput = (event) => filterGroups(event.target.value);
  $("panel-toggle").onclick = () => $("layout").classList.toggle("tools-collapsed");
  $("inspector-toggle").onclick = () => $("layout").classList.toggle("inspector-collapsed");
  $("fullscreen").onclick = () => document.fullscreenElement
    ? document.exitFullscreen() : document.documentElement.requestFullscreen();
  $("favorite-palette").onclick = () => toggleFavorite("palettes", state.style.palette);
  $("sel-palette").addEventListener("change", updateStars);
  resizePanel($("panel-resize"), "--tools-width", 240, 520);
  resizePanel($("inspector-resize"), "--inspector-width", 220, 420);
  renderFavorites();
  updateStars();
  runtimeStatus();
  setInterval(runtimeStatus, 3000);
}

export { updateStars };
