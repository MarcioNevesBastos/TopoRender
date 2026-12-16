import { $, state } from "./state.js";

const LIMIT = 100;
let entries = [];
let index = -1;
let group;
let lastChange = 0;
let refresh = () => {};
let render = () => {};
let autosave = () => {};

function snapshot() {
  const {catalog, brushMode, brushRadius, paintHistory, previewRes, zoom,
    panX, panY, imgW, imgH, fittedOnce, ...scene} = state;
  return JSON.stringify(scene);
}

function setState(value) {
  const next = JSON.parse(value);
  for (const key of Object.keys(next)) state[key] = next[key];
  refresh();
  render();
  autosave();
  paintButtons();
}

export function initHistory(sync, schedule, saveRecovery) {
  refresh = sync;
  render = schedule;
  autosave = saveRecovery;
  resetHistory();
  document.addEventListener("keydown", (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    if (event.target.matches("input, textarea, select, [contenteditable='true']")) return;
    if (event.key.toLowerCase() === "z") {
      event.preventDefault();
      event.shiftKey ? redo() : undo();
    } else if (event.key.toLowerCase() === "y") {
      event.preventDefault();
      redo();
    }
  });
  $("undo").onclick = undo;
  $("redo").onclick = redo;
}

export function record() {
  if (group) return;
  const value = snapshot();
  if (entries[index] === value) return;
  if (Date.now() - lastChange < 350 && entries.length > 1 && index === entries.length - 1) entries[index] = value;
  else {
    entries = entries.slice(0, index + 1);
    entries.push(value);
    if (entries.length > LIMIT) entries.shift();
    index = entries.length - 1;
  }
  lastChange = Date.now();
  autosave();
  paintButtons();
}

export function beginGroup() {
  if (!group) group = snapshot();
}

export function endGroup() {
  if (!group) return;
  const before = group;
  group = null;
  if (before !== snapshot()) {
    entries = entries.slice(0, index + 1);
    entries.push(before);
    entries.push(snapshot());
    index = entries.length - 1;
    autosave();
    paintButtons();
  }
}

export function undo() {
  if (index <= 0) return;
  index--;
  setState(entries[index]);
}

export function redo() {
  if (index >= entries.length - 1) return;
  index++;
  setState(entries[index]);
}

export function resetHistory() {
  entries = [snapshot()];
  index = 0;
  group = null;
  paintButtons();
}

function paintButtons() {
  const undoButton = $("undo");
  const redoButton = $("redo");
  if (!undoButton || !redoButton) return;
  undoButton.disabled = index <= 0;
  redoButton.disabled = index >= entries.length - 1;
}
