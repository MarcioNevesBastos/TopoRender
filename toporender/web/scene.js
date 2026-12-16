import { $, state } from "./state.js";
import { syncInputsFromState, setActiveSourceBtn } from "./controls.js";
import { updateStars } from "./settings.js";

export function syncSceneUI() {
  syncInputsFromState();
  document.querySelectorAll(".preset-card").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.id === state.preset);
  });
  const fileSource = state.dem.source === "file";
  setActiveSourceBtn(fileSource ? "src-upload" : state.dem.bbox ? "src-bbox" : "src-demo");
  $("dem-status").textContent = state.dem.label || state.dem.path?.split("/").pop() || "Terreno demonstrativo";
  $("overlay-status").textContent = state.style.overlay_path
    ? "Mapa aplicado: " + state.style.overlay_path.split("/").pop() : "Nenhuma imagem aplicada";
  $("overlay-controls").hidden = !state.style.overlay_path;
  $("overlay-clear-btn").hidden = !state.style.overlay_path;
  updateStars();
}
