import { $, state, showToast } from "./state.js";
import { drawMap, closeMap, mapArea, mapImage, navigate } from "./vector-map.js";

let online = false, active = false, focus;
const controls = ["preview-res","export-res","export-bits","export-format","zoom-100",
  "compare-pin","compare-status","paint-map","erase-map"];

function hasTerrain(dem) {
  return dem.source === "terrarium" || (dem.source === "file" && dem.georeferenced === true);
}

export function usesMap(scene) {
  return scene.layers.length > 0 && (scene.dem.vectorView === true || !hasTerrain(scene.dem));
}

export function zoomTo(layer, render) {
  focus = layer;
  layer.visible = true;
  state.dem.vectorView = true;
  render();
}

function terrainArea() {
  const [west, south, east, north] = mapArea();
  if (west >= east || south >= north) return showToast("Enquadre uma região válida para o Terrarium.", true);
  [west,south,east,north].forEach((v,i) => { $(["bbox-w","bbox-s","bbox-e","bbox-n"][i]).value = v.toFixed(6); });
  $("pane-terrain").open = true;
  $("dem-source").open = true;
  $("src-bbox").click();
  $("dem-source").scrollIntoView({block:"start"});
}

function bindModes(render) {
  function choose(mode) {
    online = mode === "osm";
    state.dem.vectorView = mode !== "terrain";
    render();
  }
  $("mode-vector").onclick = () => choose("vector");
  $("mode-osm").onclick = () => choose("osm");
  $("mode-terrain").onclick = () => choose("terrain");
  $("area-terrain").onclick = terrainArea;
  $("fit-layers").onclick = () => navigate("fit");
}

function modeUI(enabled) {
  $("view-modes").hidden = !state.layers.length;
  $("mode-terrain").disabled = !hasTerrain(state.dem);
  $("vector-tools").hidden = !enabled;
  $("vector-map").hidden = !enabled;
  $("viewport").hidden = enabled;
  $("stage").classList.toggle("is-map", enabled);
  const current = enabled ? (online ? "osm" : "vector") : "terrain";
  for (const key of ["vector","osm","terrain"]) {
    $("mode-" + key).setAttribute("aria-pressed", String(current === key));
  }
  for (const id of controls) $(id).disabled = enabled;
}

export function syncView(render) {
  if (!$("mode-vector").onclick) bindModes(render);
  const enabled = usesMap(state);
  if (!enabled) online = false;
  modeUI(enabled);
  if (enabled) {
    $("download-btn").disabled = false;
    $("download-btn").textContent = "Baixar vetores em PNG";
    $("export-format-hint").textContent = "Área visível em 2D, sem o mapa-base. GeoTIFF requer relevo.";
    drawMap(state.layers, online, () => $("mode-vector").click(), focus);
    focus = null;
  } else if (active) {
    closeMap();
    $("download-btn").disabled = state.dem.source === "terrarium" && !state.tileEstimate?.downloadable;
  }
  active = enabled;
  return enabled;
}

export function downloadView() {
  mapImage().toBlob(blob => {
    if (!blob) return showToast("Não foi possível exportar os vetores.", true);
    const link = document.createElement("a");
    link.download = "vetores.png";
    link.href = URL.createObjectURL(blob);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }, "image/png");
}

export { navigate, mapImage };
