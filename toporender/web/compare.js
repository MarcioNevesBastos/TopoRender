import { $, state, showToast } from "./state.js";

let referenceUrl;

async function captureCurrent() {
  const image = $("stage-img");
  if (!image.naturalWidth) throw new Error("Aguarde o preview antes de fixar a referência");
  const canvas = document.createElement("canvas");
  canvas.width = image.naturalWidth;
  canvas.height = image.naturalHeight;
  canvas.getContext("2d").drawImage(image, 0, 0);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
  if (!blob) throw new Error("Não foi possível capturar o preview");
  return URL.createObjectURL(blob);
}

function clearReference() {
  if (referenceUrl) URL.revokeObjectURL(referenceUrl);
  referenceUrl = null;
  $("compare-before").hidden = true;
  $("compare-before").classList.remove("compare-hidden");
  $("compare-labels").hidden = true;
  $("compare-slider-wrap").hidden = true;
  $("compare-slider").value = "50";
  $("compare-pin").lastChild.textContent = "Fixar antes";
}

async function toggleReference() {
  if (referenceUrl) return clearReference();
  try {
    referenceUrl = await captureCurrent();
    const image = $("compare-before");
    image.src = referenceUrl;
    image.style.transform = $("stage-img").style.transform;
    image.style.width = state.imgW + "px";
    image.style.height = state.imgH + "px";
    image.hidden = false;
    $("compare-labels").hidden = false;
    $("compare-slider-wrap").hidden = false;
    $("compare-pin").lastChild.textContent = "Remover";
    updateSplit();
  } catch (error) {
    showToast(error.message, true);
  }
}

function updateSplit() {
  const split = Number($("compare-slider").value);
  $("compare-slider-wrap").style.setProperty("--split", split + "%");
  $("viewport").style.setProperty("--compare-split", split + "%");
}

export function initComparison() {
  $("compare-pin").onclick = toggleReference;
  $("compare-status").onclick = toggleReference;
  $("compare-slider").oninput = updateSplit;
  document.addEventListener("keydown", (event) => {
    if (event.code === "Space" && !event.target.matches("input, textarea, select, button")) {
      event.preventDefault();
      const image = $("compare-before");
      if (!image.hidden) image.classList.toggle("compare-hidden");
    }
  });
}

export function updateReferenceTransform(transform) {
  if (referenceUrl) $("compare-before").style.transform = transform;
}
