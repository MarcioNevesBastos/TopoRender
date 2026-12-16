import { $, state, showToast } from "./state.js";
import { initViewport } from "./viewport.js";
import { schedulePreview } from "./preview.js";
import { bindControls, initCompass, uploadDemFile, setActiveSourceBtn, applyPreset, syncInputsFromState } from "./controls.js";
import { initStorage } from "./api.js";
import { initProjects } from "./projects.js";
import { initHistory } from "./history.js";
import { initSettings, toggleFavorite, updateStars, refreshPaletteEditor } from "./settings.js";
import { initComparison } from "./compare.js";
import { syncSceneUI } from "./scene.js";

async function init() {
  initStorage();
  initViewport(schedulePreview, uploadDemFile);
  initCompass();
  bindControls();

  const resp = await fetch("/api/catalog");
  const cat = await resp.json();
  state.catalog = cat;

  fillOptions(cat);
  fillPlaces(cat);
  syncInputsFromState();
  const saveRecovery = initProjects();
  initHistory(syncSceneUI, schedulePreview, saveRecovery);
  initSettings(cat);
  initComparison();
  schedulePreview(10);
}

function fillOptions(cat) {
  // Aspect ratios
  const selAr = $("sel-aspect");
  cat.aspect_ratios.forEach((ar) => {
    const opt = document.createElement("option");
    opt.value = ar.id;
    opt.textContent = ar.name;
    selAr.appendChild(opt);
  });

  // Palettes
  const selPal = $("sel-palette");
  cat.palettes.forEach((p) => {
    const opt = document.createElement("option");
    if (p.id === "custom") opt.id = "palette-custom";
    opt.value = p.id;
    opt.textContent = p.name;
    selPal.appendChild(opt);
  });

  // Presets
  const pg = $("preset-grid");
  cat.presets.forEach((p) => {
    const option = document.createElement("div");
    option.className = "preset-option";
    const card = document.createElement("button");
    card.type = "button";
    card.className = `preset-card${p.id === state.preset ? " is-active" : ""}`;
    card.dataset.id = p.id;
    const sw = p.swatches.map((c) => `<span style="background:${c}"></span>`).join("");
    card.innerHTML = `<div class="preset-swatches">${sw}</div><strong>${p.name}</strong><small>${p.desc}</small>`;
    card.onclick = () => applyPreset(p.id);
    const favorite = document.createElement("button");
    favorite.type = "button";
    favorite.className = "preset-favorite";
    favorite.dataset.favoriteKind = "presets";
    favorite.dataset.favoriteId = p.id;
    favorite.title = "Adicionar ou remover favorito";
    favorite.setAttribute("aria-label", "Favorito " + p.name);
    favorite.onclick = (event) => { event.stopPropagation(); toggleFavorite("presets", p.id); };
    option.append(card, favorite);
    pg.appendChild(option);
  });
  updateStars();

}

function fillPlaces(cat) {
  // Places
  const pl = $("place-list");
  cat.places.forEach((place) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "place-btn";
    btn.innerHTML = `<strong>${place.name}</strong><span>${place.tag}</span>`;
    btn.onclick = () => {
      document.querySelectorAll(".place-btn").forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      setActiveSourceBtn("");
      state.dem = { source: "terrarium", path: null, bbox: place.bbox, label: place.name, elevation_range_m: null };
      refreshPaletteEditor();
      $("dem-status").textContent = `Terrarium: ${place.name} (${place.tag})`;
      state.fittedOnce = false;
      schedulePreview(10);
    };
    pl.appendChild(btn);
  });

  // Cloud Types
  const cg = $("cloud-type-grid");
  cat.cloud_types.forEach((ct) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `btn btn-chip cloud-type-btn${ct.id === state.clouds.type ? " is-active" : ""}`;
    btn.dataset.id = ct.id;
    btn.textContent = ct.name;
    btn.onclick = () => {
      state.clouds.type = ct.id;
      syncInputsFromState();
      schedulePreview(20);
    };
    cg.appendChild(btn);
  });

}

init().catch((err) => showToast(err.message, true));
