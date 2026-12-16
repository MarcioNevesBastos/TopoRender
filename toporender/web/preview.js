import { $, state, showToast, buildSpec } from "./state.js";
import { applyTransform, fitViewport, keepFrame } from "./viewport.js";
import { record } from "./history.js";

const client = crypto.randomUUID();
let generation = 0;
let timers = [];
let pendingSize;
let lastUrl;
let active;
let exporting;
let pendingFrame;

export function setPendingFrame(frame) {
  pendingFrame = frame;
}

function updateActivity() {
  const current = exporting || active;
  $("perf-dot").classList.toggle("is-busy", Boolean(current));
  $("job").hidden = !current;
  if (!current || $("job").dataset.id === current.id) return;
  $("job").dataset.id = current.id;
  $("job-status").textContent = "Na fila";
  $("job-progress").value = 0;
  $("cancel").onclick = () => {
    if (current === active) invalidate();
    else cancel(current);
  };
}

async function progress(job) {
  if (job !== (exporting || active)) return;
  try {
    const response = await fetch("/api/jobs/" + job.id);
    const data = await response.json();
    if (!data.stage || job !== (exporting || active)) return;
    const eta = data.eta ? " · ~" + data.eta + " s" : "";
    $("job-status").textContent = data.stage + " · " + data.percent + "%" + eta;
    $("job-progress").value = data.percent;
  } catch {
    // A transient polling failure must not interrupt the main request.
  }
}

function cancel(job) {
  if (!job) return;
  job.controller.abort();
  fetch("/api/cancel/" + job.id, {method: "POST"}).catch(() => showToast("Falha ao cancelar", true));
}

function invalidate() {
  generation++;
  pendingSize = null;
  timers.forEach(clearTimeout);
  timers = [];
  cancel(active);
  active = null;
  updateActivity();
}

export function schedulePreview(delay = 35) {
  record();
  invalidate();
  const version = generation;
  const sizes = new Map([[384, delay]]);
  if (state.previewRes > 384) sizes.set(Math.min(1024, state.previewRes), 300);
  if (state.previewRes > 1024) sizes.set(state.previewRes, 1000);
  for (const [size, wait] of sizes) {
    timers.push(setTimeout(() => {
      if (version !== generation) return;
      if (active) pendingSize = size;
      else run(false, size);
    }, wait));
  }
}

async function display(response, job) {
  const blob = await response.blob();
  if (active !== job) return;
  const url = URL.createObjectURL(blob);
  const image = new Image();
  image.src = url;
  try {
    await image.decode();
    if (active !== job) return;
    const previousWidth = state.imgW;
    state.imgW = image.naturalWidth;
    state.imgH = image.naturalHeight;
    $("compare-before").style.width = state.imgW + "px";
    $("compare-before").style.height = state.imgH + "px";
    $("stage-img").src = url;
    if (pendingFrame) {
      keepFrame();
      ({zoom: state.zoom, panX: state.panX, panY: state.panY} = pendingFrame);
      pendingFrame = null;
      applyTransform();
    } else if (!state.fittedOnce) fitViewport(state.dem.source === "demo");
    else {
      state.zoom *= previousWidth / state.imgW;
      applyTransform();
    }
    state.fittedOnce = true;
    if (lastUrl) URL.revokeObjectURL(lastUrl);
    lastUrl = url;
    const ms = response.headers.get("X-Render-Ms");
    const cache = response.headers.get("X-Render-Hits") ? " · cache" : "";
    const ex = response.headers.get("X-Render-Exag");
    $("perf-text").textContent = ms + " ms · " + state.imgW + "×" + state.imgH + " · " + ex + "×" + cache;
    $("status-resolution").textContent = state.imgW + " × " + state.imgH;
    $("status-zoom").textContent = "Zoom " + Math.round(state.zoom * 100) + "%";
    $("status-time").textContent = "Tempo " + ms + " ms";
  } finally {
    if (url !== lastUrl) URL.revokeObjectURL(url);
  }
}

async function download(response, job) {
  const data = await response.json();
  if (job.controller.signal.aborted) return;
  const link = document.createElement("a");
  link.href = data.url;
  link.download = data.filename;
  link.click();
  showToast("PNG " + data.width + "×" + data.height + " pronto em " + data.total_ms + " ms");
}

function request(job, output, size) {
  const quality = output ? (size >= 4096 ? "high" : "ultra") : (size >= 1536 ? "high" : "fast");
  return fetch(output ? "/api/render" : "/api/preview", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Job": job.id, "X-Client": client},
    signal: job.controller.signal,
    body: JSON.stringify(buildSpec(size, quality, output ? Number($("export-bits").value) : 8)),
  });
}

async function run(output, size) {
  const job = {id: crypto.randomUUID(), controller: new AbortController()};
  if (output) exporting = job;
  else {
    cancel(active);
    active = job;
  }
  updateActivity();
  const timer = setInterval(() => progress(job), 400);
  try {
    const response = await request(job, output, size);
    if (!response.ok) throw new Error((await response.json()).error);
    await (output ? download : display)(response, job);
  } catch (err) {
    if (!job.controller.signal.aborted) showToast(err.message, true);
  } finally {
    clearInterval(timer);
    finish(job);
  }
}

export async function runHighResDownload() {
  const btn = $("download-btn");
  btn.disabled = true;
  try {
    await run(true, Number($("export-res").value));
  } finally {
    btn.disabled = false;
  }
}


function finish(job) {
  if (job === exporting) exporting = null;
  else if (job === active) {
    active = null;
    if (pendingSize) {
      const size = pendingSize;
      pendingSize = null;
      run(false, size);
      return;
    }
  } else return;
  updateActivity();
}
