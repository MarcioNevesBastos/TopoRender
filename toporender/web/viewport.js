import { $, state } from "./state.js";
import { beginGroup, endGroup } from "./history.js";
import { navigate, usesMap } from "./vector-view.js";
import { updateReferenceTransform } from "./compare.js";
/* ---------------- Viewport Zoom & Pan + Cloud Brush ---------------- */

function applyTransform() {
  const img = $("stage-img");
  const transform = "translate(" + state.panX + "px, " + state.panY + "px) scale(" + state.zoom + ")";
  img.style.transform = transform;
  updateReferenceTransform(transform);
  img.style.imageRendering = state.zoom >= 3.5 ? "pixelated" : "auto";
  $("zoom-readout").textContent = `${Math.round(state.zoom * 100)}%`;
  $("status-zoom").textContent = `Zoom ${Math.round(state.zoom * 100)}%`;
}

let autoFit = null;

export function keepFrame() {
  autoFit = null;
}

function fitViewport(fill = false) {
  autoFit = fill;
  const vp = $("viewport");
  if (!state.imgW || !state.imgH) return;
  const pad = 4;
  const width = (vp.clientWidth - pad * 2) / state.imgW;
  const height = (vp.clientHeight - pad * 2) / state.imgH;
  const fit = Math.min(width, height);
  const s = Math.min(10, fill ? Math.min(fit * 1.2, Math.max(width, height)) : fit);
  state.zoom = Math.max(0.1, s);
  state.panX = (vp.clientWidth - state.imgW * state.zoom) * 0.5;
  state.panY = (vp.clientHeight - state.imgH * state.zoom) * 0.5;
  applyTransform();
}

function zoomAt(factor, cx, cy) {
  keepFrame();
  const next = Math.max(0.15, Math.min(10.0, state.zoom * factor));
  const ratio = next / state.zoom;
  state.panX = cx - (cx - state.panX) * ratio;
  state.panY = cy - (cy - state.panY) * ratio;
  state.zoom = next;
  applyTransform();
}

function zoomStep(vp, step) {
  if (usesMap(state)) return navigate(step);
  zoomAt(1.3 ** step, vp.clientWidth / 2, vp.clientHeight / 2);
}

function initViewport(schedulePreview, uploadDemFile) {
  const vp = $("viewport");
  bindPointer(vp, schedulePreview);
  vp.addEventListener("wheel", (e) => {
    e.preventDefault();
    const rect = vp.getBoundingClientRect();
    const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
    zoomAt(factor, e.clientX - rect.left, e.clientY - rect.top);
  }, { passive: false });

  $("zoom-in").onclick = () => zoomStep(vp, 1);
  $("zoom-out").onclick = () => zoomStep(vp, -1);
  $("zoom-fit").onclick = () => usesMap(state) ? navigate("fit") : fitViewport();
  $("zoom-100").onclick = () => {
    keepFrame();
    state.zoom = 1.0;
    state.panX = (vp.clientWidth - state.imgW) * 0.5;
    state.panY = (vp.clientHeight - state.imgH) * 0.5;
    applyTransform();
  };

  const resize = () => {
    if (autoFit !== null) fitViewport(autoFit);
  };
  if (window.ResizeObserver) new ResizeObserver(resize).observe(vp);
  else window.addEventListener("resize", resize);

  const stage = $("stage");
  stage.addEventListener("dragover", (e) => { e.preventDefault(); $("drop-hint").hidden = false; });
  stage.addEventListener("dragleave", (e) => { if (e.target === stage) $("drop-hint").hidden = true; });
  stage.addEventListener("drop", async (e) => {
    e.preventDefault();
    $("drop-hint").hidden = true;
    const file = e.dataTransfer?.files?.[0];
    if (file) await uploadDemFile(file);
  });
}

function bindPointer(vp, schedulePreview) {
  let dragging = false;
  let sx = 0, sy = 0, ox = 0, oy = 0;
  let painting = false;
  let strokeBatch = [];

  function addPaintPoint(clientX, clientY) {
    if (!state.imgW || !state.imgH) return;
    const rect = vp.getBoundingClientRect();
    const ix = (clientX - rect.left - state.panX) / state.zoom;
    const iy = (clientY - rect.top - state.panY) / state.zoom;
    const nx = ix / state.imgW;
    const ny = iy / state.imgH;
    if (nx < 0 || nx > 1 || ny < 0 || ny > 1) return;
    const strength = state.brushMode === "add" ? 0.95 : -0.95;
    const pt = [Number(nx.toFixed(4)), Number(ny.toFixed(4)), state.brushRadius, strength];
    strokeBatch.push(pt);
    state.clouds.paint.push(pt);
    schedulePreview(40);
  }

  vp.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    vp.setPointerCapture(e.pointerId);
    if (state.brushMode !== "off") {
      painting = true;
      beginGroup();
      strokeBatch = [];
      addPaintPoint(e.clientX, e.clientY);
      return;
    }
    keepFrame();
    dragging = true;
    sx = e.clientX; sy = e.clientY;
    ox = state.panX; oy = state.panY;
    vp.classList.add("is-panning");
  });

  vp.addEventListener("pointermove", (e) => {
    if (painting) {
      addPaintPoint(e.clientX, e.clientY);
    } else if (dragging) {
      state.panX = ox + (e.clientX - sx);
      state.panY = oy + (e.clientY - sy);
      applyTransform();
    }
  });

  function stopPointer() {
    if (painting && strokeBatch.length) {
      state.paintHistory.push(strokeBatch.length);
      strokeBatch = [];
    }
    painting = false;
    endGroup();
    dragging = false;
    vp.classList.remove("is-panning");
  }
  vp.addEventListener("pointerup", stopPointer);
  vp.addEventListener("pointercancel", stopPointer);
}

export { initViewport, fitViewport, applyTransform };
