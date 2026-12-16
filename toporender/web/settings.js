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
  $("sel-palette").addEventListener("change", updateStars);
  resizePanel($("panel-resize"), "--tools-width", 175, 520);
  resizePanel($("inspector-resize"), "--inspector-width", 220, 420);
  renderFavorites();
  updateStars();
  runtimeStatus();
  setInterval(runtimeStatus, 3000);
}

export { updateStars };
