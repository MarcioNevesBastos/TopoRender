import { $, state, buildSpec, showToast } from "./state.js";
import { schedulePreview, setPendingFrame, projectImage } from "./preview.js";
import { resetHistory } from "./history.js";
import { syncSceneUI } from "./scene.js";
import { refreshPaletteEditor } from "./settings.js";
import { chooseOption } from "./vector-files.js";
import { uploadVectorFile, uploadDemFile, uploadOverlayFile } from "./controls.js";

const RECOVERY_KEY = "toporender.recovery.v1";
const MAX_RECENTS = 12;
let saveTimer;
let saveRecovery = () => {};

function uiSettings() {
  return {vectorView:state.dem.vectorView, georeferenced:state.dem.georeferenced, previewRes: state.previewRes, exportRes: Number($("export-res").value),
    exportBits: Number($("export-bits").value), name: $("project-name").value,
    frameWidth:state.imgW, zoom: state.zoom, panX: state.panX, panY: state.panY};
}

function sceneSpec() {
  return buildSpec(state.previewRes, "fast", 8);
}

function restoreFrame({zoom, panX, panY, frameWidth}) {
  if (zoom) Object.assign(state, {zoom, panX, panY});
  setPendingFrame(zoom ? {zoom, panX, panY, frameWidth} : null);
}

function setScene(spec, ui = {}) {
  const {layers = []} = spec;
  state.layers = structuredClone(layers);
  state.vector = {path:null, enabled:false, clip:false};
  for (const key of ["preset", "dem", "terrain", "floor", "light", "solar", "style", "clouds", "vector", "cartography"])
    if (spec[key]) state[key] = structuredClone(spec[key]);
  state.dem.vectorView = ui.vectorView === true;
  state.dem.georeferenced = ui.georeferenced === true;
  state.solarPosition = null;
  state.dem.elevation_range_m = null;
  state.previewRes = ui.previewRes || spec.render?.long_side || 1024;
  restoreFrame(ui);
  $("preview-res").value = String(state.previewRes);
  $("export-res").value = String(ui.exportRes || 4096);
  $("export-bits").value = String(ui.exportBits || 8);
  $("project-name").value = ui.name || "Projeto sem título";
  state.fittedOnce = false;
  syncSceneUI();
  refreshPaletteEditor();
  resetHistory();
  schedulePreview(10);
}

function remember(item) {
  const recent = JSON.parse(localStorage.getItem("toporender.recent.v1") || "[]");
  const next = [item, ...recent.filter((entry) => entry.id !== item.id)].slice(0, MAX_RECENTS);
  localStorage.setItem("toporender.recent.v1", JSON.stringify(next));
  renderRecent(next);
}

function renderRecent(items) {
  const list = $("recent-projects");
  list.replaceChildren();
  for (const item of items) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "recent-project";
    if (item.thumbnail) {
      const image = document.createElement("img");
      image.alt = "";
      image.src = "data:image/jpeg;base64," + hexToBase64(item.thumbnail);
      button.append(image);
    }
    const label = document.createElement("span");
    label.textContent = item.name + (item.available === false ? " · indisponível" : "");
    button.append(label);
    button.disabled = item.available === false;
    button.title = new Date(item.saved_at).toLocaleString();
    button.onclick = () => openRecent(item.id);
    list.append(button);
  }
  $("recent-empty").hidden = items.length > 0;
}

async function refreshRecent() {
  const local = JSON.parse(localStorage.getItem("toporender.recent.v1") || "[]");
  try {
    const response = await fetch("/api/projects");
    if (!response.ok) throw new Error("Falha ao listar projetos");
    const remote = await response.json();
    renderRecent(remote.length ? remote : local);
  } catch {
    renderRecent(local);
  }
}

async function projectThumbnail() {
  const image = projectImage();
  const width = image.naturalWidth ?? image.width;
  const height = image.naturalHeight ?? image.height;
  if (!width || !height) return "";
  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 320 / Math.max(width, height));
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.72));
  if (!blob || blob.size > 512 * 1024) return "";
  return Array.from(new Uint8Array(await blob.arrayBuffer()), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function saveProject() {
  try {
    const name = $("project-name").value.trim() || "Projeto TopoRender";
    const thumbnail = await projectThumbnail();
    const response = await fetch("/api/projects/save", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name, spec: sceneSpec(), ui: uiSettings(), thumbnail}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Falha ao salvar projeto");
    clearTimeout(saveTimer);
    const file = await fetch(data.url);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await file.blob());
    link.download = data.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    localStorage.removeItem(RECOVERY_KEY);
    $("recovery").hidden = true;
    remember({...data, thumbnail, available: true});
    showToast("Projeto salvo como " + data.filename);
  } catch (error) {
    showToast(error.message, true);
  }
}

async function readProject(file) {
  const response = await fetch("/api/projects/open", {method: "POST",
    headers: {"X-Filename": encodeURIComponent(file.name)}, body: file});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Projeto inválido");
  return data;
}

async function importImage(file, suffix) {
  const dem = $("dem-file-input").accept.split(",").includes(suffix);
  const overlay = $("overlay-file-input").accept.split(",").includes(suffix);
  if (!dem && !overlay) throw new Error("Formato de arquivo não suportado.");
  if (dem && overlay) {
    const choice = await chooseOption("Usar imagem como", ["Terreno (DEM)", "Sobreposição"]);
    if (choice === null) return;
    if (choice === 1) return uploadOverlayFile(file);
  }
  return dem ? uploadDemFile(file) : uploadOverlayFile(file);
}

async function openFiles(files) {
  if (!files.length) return;
  const [file] = files;
  try {
    const suffix = file.name.toLowerCase().slice(file.name.lastIndexOf("."));
    if (files.length > 1 || $("vector-file-input").accept.split(",").includes(suffix)) {
      return uploadVectorFile(file, files);
    }
    if (suffix !== ".toporender") return await importImage(file, suffix);
    const project = await readProject(file);
    if (project.vector_counts) project.spec.vector.counts = project.vector_counts;
    setScene(project.spec, {...project.ui, name: project.name, georeferenced:project.georeferenced});
    if (project.thumbnail) $("stage-img").src = "data:image/jpeg;base64," + hexToBase64(project.thumbnail);
    remember({...project, saved_at: project.saved_at || new Date().toISOString(),
      available: true});
    localStorage.removeItem(RECOVERY_KEY);
    $("recovery").hidden = true;
  } catch (error) {
    showToast(error.message, true);
  }
}

async function openRecent(id) {
  try {
    const response = await fetch("/api/projects/" + id);
    if (!response.ok) throw new Error("Projeto recente indisponível");
    const file = new File([await response.blob()], "recente.toporender");
    await openFiles([file]);
  } catch (error) {
    showToast(error.message, true);
  }
}

function hexToBase64(hex) {
  const bytes = Uint8Array.from(hex.match(/.{2}/g) || [], (part) => parseInt(part, 16));
  return btoa(String.fromCharCode(...bytes));
}

function persistRecovery() {
  localStorage.setItem(RECOVERY_KEY,
    JSON.stringify({spec: sceneSpec(), ui: uiSettings(), savedAt: Date.now()}));
}

export function initProjects() {
  $("project-file").accept = [".toporender", $("vector-file-input").accept,
    $("overlay-file-input").accept, $("dem-file-input").accept]
    .flatMap(value => value.split(",")).filter((ext, i, all) => all.indexOf(ext) === i).join(",");
  $("project-open").onclick = () => $("project-file").click();
  $("project-file").onchange = (event) => {
    const files = Array.from(event.target.files);
    event.target.value = "";
    return openFiles(files);
  };
  $("project-save").onclick = saveProject;
  $("recent-toggle").onclick = refreshRecent;
  $("recover").onclick = async () => {
    const entry = JSON.parse(localStorage.getItem(RECOVERY_KEY) || "null");
    if (!entry) return;
    const response = await fetch("/api/projects/validate", {method: "POST",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({spec: entry.spec})});
    if (!response.ok) {
      $("recovery-note").textContent = "A sessão salva referencia um arquivo ausente.";
      showToast("A recuperação encontrou um arquivo ausente", true);
      return;
    }
    setScene(entry.spec, entry.ui);
    $("recovery").hidden = true;
  };
  $("dismiss-recovery").onclick = () => {
    localStorage.removeItem(RECOVERY_KEY);
    $("recovery").hidden = true;
  };
  saveRecovery = () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(persistRecovery, 700);
  };
  window.addEventListener("pagehide", persistRecovery);
  $("project-name").addEventListener("input", saveRecovery);
  $("preview-res").addEventListener("change", saveRecovery);
  $("export-res").addEventListener("change", saveRecovery);
  $("export-bits").addEventListener("change", saveRecovery);
  const recovery = localStorage.getItem(RECOVERY_KEY);
  if (recovery) {
    $("recovery").hidden = false;
    try {
      const entry = JSON.parse(recovery);
      fetch("/api/projects/validate", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({spec: entry.spec})}).then((response) => {
        if (!response.ok) $("recovery-note").textContent = "A sessão salva referencia um arquivo ausente.";
      });
    } catch { $("recovery-note").textContent = "A sessão salva está corrompida."; }
  }
  refreshRecent();
  return saveRecovery;
}
