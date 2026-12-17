import { $, state, showToast } from "./state.js";
import { schedulePreview } from "./preview.js";
import { zoomTo } from "./vector-view.js";
import { importFiles } from "./vector-files.js";

const colors = ["#ff884d", "#23cda7", "#569dff", "#c192ff", "#f5ce42", "#ed6598"];
const titles = {point:"Pontos", polygon:"Polígonos", mixed:"Vetor"};
let expanded;

function layerRows(info, source, offset) {
  const types = Object.keys(info.counts).filter(kind => info.counts[kind]);
  return types.map((kind, i) => {
    const base = info.table || source.replace(/\.[^.]+$/, "") || source;
    const prefix = info.table ? base + " · " : "";
    const name = types.length === 1 ? base : prefix + titles[kind];
    return {path:info.path, kind, name:name.slice(0, 128), source:source.slice(0, 512),
      count:info.counts[kind], color:colors[(offset + i) % colors.length],
      visible:true, clip:false, opacity:100, radius:4, width:2};
  });
}

function migrateVector() {
  const old = state.vector;
  if (!old.path) return;
  const source = old.name || old.path.split(/[\\/]/).pop();
  const counts = old.counts || {mixed:old.feature_count || 1};
  for (const layer of layerRows({path:old.path, counts}, source, 0)) {
    layer.visible = old.enabled;
    layer.clip = old.clip && layer.kind !== "point";
    if (!old.counts) layer.count = old.feature_count || 0;
    state.layers.push(layer);
  }
  state.vector = {path:null, enabled:false, clip:false};
}

export async function uploadVectorFile(file, files = [file]) {
  try {
    const source = files.find(item => /\.shp$/i.test(item.name))?.name || file.name;
    showToast(`Importando ${source}…`);
    if (state.layers.length >= 64) throw new Error("O projeto aceita até 64 camadas.");
    const items = await importFiles(files);
    if (!items) return;
    const rows = [];
    for (const item of items) rows.push(...layerRows(item, source, state.layers.length + rows.length));
    if (state.layers.length + rows.length > 64) throw new Error("O projeto aceita até 64 camadas.");
    migrateVector();
    state.layers.unshift(...rows);
    expanded = null;
    commit();
    if ($("settings-search").value) {
      $("settings-search").value = "";
      $("settings-search").dispatchEvent(new Event("input"));
    }
    $("nav-layers").click();
    showToast(rows.length === 1 ? "Camada adicionada" : `${rows.length} camadas adicionadas`);
  } catch (error) {
    showToast(error.message, true);
  }
}

export function bindVectors() {
  $("vector-upload-btn").onclick = () => $("vector-file-input").click();
  $("vector-file-input").onchange = (event) => {
    const files = Array.from(event.target.files);
    event.target.value = "";
    if (files.length) return uploadVectorFile(files[0], files);
  };
}

function node(tag, className, text = "") {
  const item = document.createElement(tag);
  item.className = className;
  item.textContent = text;
  return item;
}

function identify(control, key, label) {
  control.dataset.control = key;
  control.setAttribute("aria-label", label);
  control.title = label;
  return control;
}

function action(key, label, handler, text) {
  const button = node("button", "btn btn-ghost", text);
  button.type = "button";
  button.onclick = handler;
  return identify(button, key, label);
}

function commit(follow) {
  const active = document.activeElement;
  const control = active?.dataset.control;
  const index = follow ? state.layers.indexOf(follow) : active?.closest?.("[data-layer]")?.dataset.layer;
  syncVectorControls();
  if (control) {
    const row = $("layer-list").children[index];
    const target = row?.querySelector(`[data-control="${control}"]`);
    const fallback = row?.querySelector('[data-control="edit"]') || $("vector-upload-btn");
    (target && !target.disabled && control !== "remove" ? target : fallback).focus();
  }
  schedulePreview(20);
}

function editorInput(layer, key, label, type) {
  const input = identify(node("input", ""), key, label + " · " + layer.name);
  input.type = type;
  input.value = layer[key];
  input.onchange = () => {
    layer[key] = type === "number" ? Number(input.value) : input.value.trim() || layer[key];
    input.value = layer[key];
    const row = input.closest?.("[data-layer]");
    if (row) refreshTitle(row, layer);
    schedulePreview(20);
  };
  return input;
}

function refreshTitle(row, layer) {
  row.querySelector(".layer-title strong").textContent = layer.name;
  row.querySelector(".layer-swatch").style.color = layer.color;
  for (const control of row.querySelectorAll("[data-control]")) {
    const key = control.dataset.control;
    if (key === "edit") control.setAttribute("aria-label", "Editar " + layer.name);
    else if (control.tagName === "INPUT") identify(control, key, control.title.split(" · ")[0] + " · " + layer.name);
  }
}

function switchInput(layer, key, label) {
  const input = editorInput(layer, key, label, "checkbox");
  input.checked = layer[key];
  input.onchange = () => {
    if (key === "clip") state.layers.forEach(item => { item.clip = false; });
    layer[key] = input.checked;
    commit();
  };
  return input;
}

function field(label, input) {
  const wrapper = node("label", "field");
  wrapper.append(node("span", "", label), input);
  return wrapper;
}

function numeric(layer, key, label, max) {
  const input = editorInput(layer, key, label, "number");
  input.min = key === "opacity" ? 0 : 1;
  input.max = max;
  const change = input.onchange;
  input.onchange = () => {
    const n = Math.round(Number(input.value));
    input.value = input.value === "" ? layer[key] : Math.max(input.min, Math.min(max, n));
    change();
  };
  return field(label, input);
}

function reorder(layer, offset) {
  const i = state.layers.indexOf(layer);
  state.layers.splice(i, 1);
  if (offset) state.layers.splice(i + offset, 0, layer);
  else expanded = null;
  commit(offset ? layer : null);
}

function actions(layer, index) {
  const bar = node("div", "layer-actions");
  const up = action("up", "Mover para cima", () => reorder(layer, -1), "↑");
  const down = action("down", "Mover para baixo", () => reorder(layer, 1), "↓");
  up.disabled = index === 0;
  down.disabled = index === state.layers.length - 1;
  bar.append(up, down, action("remove", "Remover camada", () => reorder(layer, 0), "Remover"));
  return bar;
}

function editor(layer, index) {
  const panel = node("div", "layer-editor");
  panel.hidden = layer !== expanded;
  const name = editorInput(layer, "name", "Nome", "text");
  name.maxLength = 128;
  panel.append(field("Nome", name), field("Cor", editorInput(layer, "color", "Cor", "color")),
    numeric(layer, "opacity", "Opacidade (%)", 100));
  if (layer.kind !== "polygon") panel.append(numeric(layer, "radius", "Raio (px)", 32));
  if (layer.kind !== "point") {
    const clip = node("label", "check");
    clip.append(switchInput(layer, "clip", "Recortar terreno"), "Recortar terreno");
    panel.append(numeric(layer, "width", "Espessura (px)", 16), clip);
  }
  const zoom = action("zoom", "Enquadrar " + layer.name,
    () => zoomTo(layer, commit), "Zoom para camada");
  panel.append(zoom, actions(layer, index));
  return panel;
}

function layerRow(layer, index) {
  const row = node("div", "layer-row");
  row.dataset.layer = index;
  row.setAttribute("role", "listitem");
  const head = node("div", "layer-head");
  const panel = editor(layer, index);
  const edit = action("edit", "Editar " + layer.name, () => {
    expanded = layer === expanded ? null : layer;
    syncVectorControls();
    $("layer-list").children[index].querySelector?.('[data-control="edit"]').focus();
  }, "");
  edit.setAttribute("aria-expanded", String(!panel.hidden));
  const swatch = node("span", "layer-swatch " + layer.kind);
  swatch.style.color = layer.color;
  const title = node("span", "layer-title");
  const count = layer.count ? " · " + layer.count : "";
  title.append(node("strong", "", layer.name), node("small", "", layer.source + count));
  edit.title = layer.source + " · " + titles[layer.kind] + count;
  edit.append(swatch, title);
  if (layer.clip) edit.append(node("small", "layer-clip", "Recorte"));
  head.append(switchInput(layer, "visible", "Exibir"), edit);
  row.append(head, panel);
  return row;
}

export function syncVectorControls() {
  migrateVector();
  const layers = state.layers;
  $("layer-count").textContent = layers.length;
  $("layer-list").replaceChildren(...layers.map(layerRow));
  const visible = layers.filter(layer => layer.visible).length;
  const status = layers.length === 1 ? (visible ? "1 visível" : "1 oculta") : `${visible} de ${layers.length} visíveis`;
  $("vector-status").textContent = layers.length ? status : "";
  $("layer-hint").hidden = layers.length > 0;
}
