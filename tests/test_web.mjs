import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setImmediate as flush } from "node:timers/promises";
import { $, state, buildSpec } from "../web/state.js";
import { schedulePreview, runHighResDownload, updatePaletteRangeFromError } from "../web/preview.js";

function element() {
  const classes = new Set();
  return {
    clientWidth: 800, clientHeight: 600, width:640, height:280, naturalWidth:384, naturalHeight:300,
    style: {setProperty(k,v){this[k]=v;}}, dataset: {}, lastChild: {}, children: [],
    classList: {add(name) {classes.add(name);}, remove(name) {classes.delete(name);},
      toggle(name, force) {if (force ?? !classes.has(name)) classes.add(name); else classes.delete(name);},
      contains(name){return classes.has(name);}},
    addEventListener(name, callback) { this["on"+name] = callback; },
    appendChild(node) { this.children.push(node); },
    append(...nodes) { this.children.push(...nodes); },
    remove() {},
    replaceChildren(...nodes) { this.children = nodes; },
    setAttribute(name,value) { this[name]=value; },
    dispatchEvent(event) { this["on"+event.type]?.(event); },
    getBoundingClientRect() { return {left:0, top:0, width:100, height:100}; },
    getContext() { return {drawImage(){drawImageCalls++;},clearRect(){},fillRect(){},strokeRect(){},beginPath(){},
      moveTo(){},lineTo(){},stroke(){},save(){},restore(){},setLineDash(){},}; },
    toBlob(callback) { callback(new Blob([new Uint8Array([1,2,3])])); },
    setPointerCapture() {}, click() { this.onclick?.(); },
  };
}

const html = readFileSync("web/index.html", "utf8");
const ids = new Map([...html.matchAll(/ id="([^"]+)"/g)].map(m => [m[1], element()]));
for (const match of html.matchAll(/<[^>]*\sid="([^"]+)"[^>]*>/g)) {
  const accept = match[0].match(/\saccept="([^"]*)"/);
  if (accept) ids.get(match[1]).accept = accept[1];
  const value = match[0].match(/\svalue="([^"]*)"/);
  if (value) ids.get(match[1]).value = value[1];
}
const layout = ids.get("layout");
ids.get("panel-resize").parentElement = layout;
ids.get("inspector-resize").parentElement = layout;
const created = [];
const groups = [element(), element()];
const tabPanes = [element()];
groups[0].textContent = "Sombra intensidade";
groups[1].textContent = "Paleta terreno";
for (const group of groups) group.className = "group";
globalThis.document = {
  getElementById: id => {
    if (!ids.has(id)) ids.set(id, created.find(node => node.id === id) || element());
    return ids.get(id);
  },
  querySelectorAll: selector => selector === ".sidebar-body .group" ? groups
    : selector === ".tab-pane" ? tabPanes : created.filter(node => selector === "[data-favorite-id]"
      ? node.dataset.favoriteId : node.className?.split(" ").includes(selector.slice(1))),
  querySelector: selector => created.find(node => selector.includes(node.dataset?.id)) || null,
  createElement: () => {const node=element();created.push(node);return node;},
  addEventListener(name, callback) {
    const previous = this["on"+name];
    this["on"+name] = event => { previous?.(event); callback(event); };
  },
  dispatchEvent(event) { this["on"+event.type]?.(event); },
  documentElement: {requestFullscreen: async()=>{},}, fullscreenElement: null,
  exitFullscreen: async()=>{},
};
globalThis.window = element();
const local = new Map();
globalThis.localStorage = {getItem:k=>local.get(k)||null, setItem:(k,v)=>local.set(k,v), removeItem:k=>local.delete(k)};
globalThis.Image = class {
  naturalWidth = 384;
  naturalHeight = 300;
  complete = false;
  constructor() { tileImages.push(this); }
  set src(value) { this.url = value; }
  get src() { return this.url; }
  async decode() {}
};

const catalog = {
  presets: [{id: "clay_cycles", swatches: [], style: {}, floor: {}}],
  places: [{name: "Demo"}], palettes: [{id: "clay_cycles"}, {id: "custom", name: "Personalizada", stops: []}],
  aspect_ratios: [{id:"free"}], cloud_types: [{id:"none"}],
};
const requests = [];
const exports = [];
const estimates = [];
const tileImages = [];
let estimateBytes = null;
let estimateDownloadable = true;
let estimateFails = false;
let drawImageCalls = 0;
let recentRows = [];
let failProjectSave = false;
let failProjectOpen = false;
let failProjectList = false;
let failRecentDownload = false;
let failValidate = false;
let failStatus = false;
let failStatusError = false;
let failVectorUpload = false;
function reply(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {status, headers: {"X-Render-Ms":"42", ...headers}});
}

function renderResponse(url, options) {
  if (url.endsWith("/tiles/estimate")) {
    estimates.push(JSON.parse(options.body));
    if (estimateFails) return reply({error:"offline"},503);
    return reply({zoom:8,tile_count:4,estimated_bytes:estimateBytes,downloadable:estimateDownloadable});
  }
  if (url.endsWith("preview")) {
    const size = JSON.parse(options.body).render.long_side;
    return new Promise(resolve => requests.push({size, resolve, signal: options.signal}));
  }
  if (url.endsWith("/render")) {
    const format = JSON.parse(options.body).output_format;
    exports.push({body: options.body});
    return reply({url:`/api/files/render.${format === "geotiff" ? "tif" : "png"}`,
      filename:`render.${format === "geotiff" ? "tif" : "png"}`,format,
      width:192,height:160,total_ms:32});
  }
}

function projectResponse(url) {
  if (url.endsWith("catalog")) return reply(catalog);
  if (url.endsWith("projects") ) return failProjectList ? reply([],503) : reply(recentRows);
  if (url.endsWith("validate")) return failValidate ? reply({error:"Arquivo ausente"},400) : reply({ok:true});
  if (url.endsWith("projects/save")) return failProjectSave ? reply({error:"Falha de gravação"},400)
    : reply({id:"a1",name:"Mapa de teste",filename:"cena.toporender",url:"/api/projects/a1"});
  if (url.endsWith("projects/open")) return failProjectOpen ? reply({error:"Projeto corrompido"},400)
    : reply({id:"a2",name:"Imported",spec:{render:{long_side:768,quality:"fast"},
      cartography:{contours_enabled:true,contour_interval_m:25}},
      ui:{previewRes:768,zoom:2.5,panX:12,panY:14}});
}

function statusResponse(url) {
  if (url.endsWith("status")) {
    if (failStatusError) throw new Error("offline");
    return failStatus ? reply({},503) : reply({cpu_percent:0,ram_mib:200});
  }
  if (url.startsWith("/api/projects/")) return failRecentDownload
    ? reply({error:"Projeto recente indisponível"},404)
    : new Response(new Blob([new Uint8Array([1,2,3])]));
}

function assetResponse(url) {
  if (url.endsWith("vector/upload")) return failVectorUpload
    ? reply({error:"GeoJSON inválido"},400)
    : reply({path:"district.geojson", name:"district.geojson", counts:{polygon:2}, feature_count:2, source_crs:"EPSG:4326"});
  if (url.endsWith("upload")) return reply({path:"uploaded", width:16, height:16});
  if (url.endsWith("storage")) return reply({tiles:1048576});
  if (url.includes("/jobs/")) return reply({stage:"Luz", percent:33, eta:2});
}

globalThis.fetch = async (url, options) => {
  return renderResponse(url, options) || projectResponse(url) || statusResponse(url)
    || assetResponse(url) || reply({width:192, height:160, total_ms:32});
};

test("test_preview_order_and_progress", async t => {
  t.mock.timers.enable({apis:["setTimeout", "setInterval"]});
  await import("../web/app.js");
  await flush();
  for (let i=0; i<20; i++) schedulePreview();
  t.mock.timers.tick(40);
  assert.equal(requests.length, 1);
  state.previewRes = 1536;
  schedulePreview();
  t.mock.timers.tick(40);
  assert.ok(requests[0].signal.aborted);
  t.mock.timers.tick(450);
  await flush();
  assert.match($("job-status").textContent, /Luz/);
  requests[1].resolve(reply({}));
  await flush();
  assert.deepEqual(requests.map(r=>r.size), [384,384,1024]);
  const image = $("stage-img").src;
  assert.ok(image);
  requests[0].resolve(reply({}));
  await flush();
  assert.equal($("stage-img").src, image);
  assert.equal($("job").hidden, false);
  requests[2].resolve(reply({}));
  await flush();
  t.mock.timers.tick(600);
  assert.equal(requests[3].size, 1536);
  $("cancel").click();
  requests[3].resolve(reply({}));
  await flush();
  assert.ok(requests[3].signal.aborted && $("job").hidden);
  $("export-res").value = "2048";
  await runHighResDownload();
  assert.match($("toast").textContent, /PNG 192/);
});

test("test_export_format_tracks_georeference_and_requests_geotiff", async t => {
  t.mock.timers.enable({apis:["setTimeout", "setInterval"]});
  state.previewRes = 384;
  const {setPendingFrame} = await import("../web/preview.js");
  setPendingFrame({zoom:0.75, panX:15, panY:25, frameWidth:768});
  schedulePreview();
  t.mock.timers.tick(40);
  const request = requests.at(-1);
  request.resolve(reply({}, 200, {"X-Georeferenced":"true", "X-Elevation-Min-M":"-200", "X-Elevation-Max-M":"3614"}));
  await flush();
  assert.equal(state.zoom * state.imgW, 576);
  assert.deepEqual([state.panX, state.panY], [15,25]);
  assert.equal($("export-geotiff").disabled, false);
  assert.deepEqual(state.dem.elevation_range_m, [-200, 3614]);
  $("export-format").value = "geotiff";
  $("export-format").onchange();
  assert.match($("download-btn").textContent, /GeoTIFF/);
  $("export-res").value = "2048";
  await runHighResDownload();
  assert.equal(JSON.parse(exports.at(-1).body).output_format, "geotiff");
  assert.match($("toast").textContent, /GeoTIFF/);
});

test("test_controls_and_storage", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  $("storage").open = true;
  $("storage").ontoggle();
  await flush();
  assert.match($("usage").textContent, /1.00 MiB/);
  globalThis.confirm = () => true;
  $("clear-tiles").click();
  $("preset-grid").children[0].click();
  $("place-list").children[0].click();
  $("cloud-type-grid").children[0].click();
  $("src-demo").click();
  $("bbox-w").value = "1";
  $("bbox-e").value = "0";
  $("src-bbox").click();
  await flush();
  $("apply-bbox").click();
  assert.match($("toast").textContent, /inválidas/);
  for (const id of ["bbox-e","bbox-n"]) $(id).value = 1;
  for (const id of ["bbox-w","bbox-s"]) $(id).value = 0;
  for (const id of ["bbox-w","bbox-s","bbox-e","bbox-n"]) $(id).oninput({target:$(id)});
  t.mock.timers.tick(260);
  await flush();
  $("apply-bbox").click();
  assert.deepEqual(state.dem.bbox,[0,0,1,1]);
  const activeScene = structuredClone(state.dem);
  state.tileEstimate = {downloadable:false};
  $("apply-bbox").click();
  assert.deepEqual(state.dem, activeScene);
  assert.match($("toast").textContent, /reduza a área/);
  for (const id of ["dem-file-input","overlay-file-input"]) {
    $(id).onchange({target:{files:[{name:"a.png"}]}});
  }
  await flush();
  assert.equal(state.dem.path, "uploaded");
  assert.equal(state.style.overlay_path, "uploaded");
  $("overlay-clear-btn").click();
  assert.equal(state.style.overlay_path, null);
  $("sl-relief").oninput({target:{value:"20"}});
  assert.equal(state.terrain.relief,0.2);
  $("chk-cast-shadows").onchange({target:{checked:false}});
  assert.ok($("shadow-sliders").hidden);
  $("btn-cloud-seed").click();
});

test("test_vector_upload_failure_preserves_layer_and_native_controls", async t => {
  t.mock.timers.enable({apis:["setTimeout", "setInterval"]});
  const previous = {path:"old.geojson", enabled:true, clip:true, name:"old.geojson"};
  state.vector = structuredClone(previous);
  let pickerOpened = false;
  $("vector-file-input").onclick = () => { pickerOpened = true; };
  $("vector-upload-btn").click();
  assert.equal(pickerOpened, true);
  $("vector-file-input").onchange({target:{files:[]}});
  failVectorUpload = true;
  $("vector-file-input").onchange({target:{files:[{name:"invalid.geojson"}]}});
  await flush();
  assert.deepEqual(state.vector, previous);
  assert.match($("toast").textContent, /GeoJSON inválido/);

  failVectorUpload = false;
  $("vector-file-input").onchange({target:{files:[{name:"district.geojson"}]}});
  await flush();
  assert.equal(state.layers[0].path, "district.geojson");
  assert.equal(state.layers[1].path, previous.path);
  assert.equal(state.layers[1].clip, true);
  changeLayer("visible", false);
  assert.equal(state.layers[0].visible, false);
  changeLayer("visible", true);
  changeLayer("clip", true);
  assert.deepEqual(state.layers.map(layer => layer.clip), [true, false]);
  changeLayer("clip", false);
  assert.equal(state.layers[0].clip, false);
  layerControl("remove").click();
  assert.equal(state.layers.length, 1);
  layerControl("remove").click();
  assert.equal(state.layers.length, 0);
});

test("test_cartography_controls_update_the_render_spec", t => {
  t.mock.timers.enable({apis:["setTimeout"]});
  const previous = structuredClone(state.cartography);
  $("cart-contours").onchange({target:{checked:true}});
  $("cart-contour-interval").onchange({target:{value:"25"}});
  $("cart-scale-anchor").onchange({target:{value:"top-left"}});
  $("cart-grid").onchange({target:{checked:true}});
  $("cart-grid-crs").onchange({target:{value:"EPSG:32610"}});
  $("cart-line-color").onchange({target:{value:"#12ab34"}});
  const spec = buildSpec(768,"fast");
  assert.equal(spec.cartography.contours_enabled,true);
  assert.equal(spec.cartography.contour_interval_m,25);
  assert.equal(spec.cartography.scale_anchor,"top-left");
  assert.equal(spec.cartography.grid_crs,"EPSG:32610");
  assert.equal(spec.cartography.line_color,"#12ab34");
  assert.match(html,/Elementos cartográficos/);
  Object.assign(state.cartography,previous);
});

test("test_map_area_selection_updates_bbox_without_changing_active_scene", async t => {
  t.mock.timers.enable({apis:["setTimeout", "setInterval"]});
  const map = await import("../web/map.js").catch(() => ({}));
  assert.equal(typeof map.initTerrariumMap, "function");

  const previousScene = structuredClone(state.dem);
  $("src-bbox").click();
  await flush();
  const previewImages = tileImages.filter(image => image.src?.startsWith("/api/tiles/preview/"));
  previewImages.forEach(image => { image.complete = true; image.naturalWidth = 256; });
  previewImages[0]?.onload();
  assert.ok(drawImageCalls > 0);
  previewImages.at(-1)?.onerror();
  assert.match($("map-status").textContent, /cena atual foi preservada/);

  const canvas = $("terrarium-map");
  canvas.onpointerdown({button:0,pointerId:1,clientX:40,clientY:40,preventDefault(){}});
  canvas.onpointermove({pointerId:1,clientX:45,clientY:45});
  canvas.onpointerup({pointerId:1,clientX:45,clientY:45});
  canvas.onkeydown({key:"ArrowLeft",preventDefault(){}});
  canvas.onkeydown({key:"+",preventDefault(){}});
  canvas.onkeydown({key:"-",preventDefault(){}});
  $("map-zoom-in").click();
  $("map-zoom-out").click();

  $("map-select-toggle").click();
  canvas.onpointerdown({button:0,pointerId:1,clientX:20,clientY:20,preventDefault(){}});
  canvas.onpointermove({pointerId:1,clientX:80,clientY:80});
  canvas.onpointerup({pointerId:1,clientX:80,clientY:80});
  await flush();

  const west = Number($("bbox-w").value), south = Number($("bbox-s").value);
  const east = Number($("bbox-e").value), north = Number($("bbox-n").value);
  assert.ok(west < east && south < north);
  assert.deepEqual(state.dem, previousScene);
  assert.ok(estimates.length > 0);

  state.dem.source = "terrarium";
  const activeScene = structuredClone(state.dem);
  estimateBytes = 3 * 1024 * 1024;
  await map.refreshTileEstimate();
  assert.match($("bbox-estimate").textContent, /3.0 MiB/);
  estimateDownloadable = false;
  await map.refreshTileEstimate();
  assert.equal($("apply-bbox").disabled, true);
  assert.equal($("download-btn").disabled, true);
  const previousExports = exports.length;
  await runHighResDownload();
  assert.equal(exports.length, previousExports);
  assert.match($("toast").textContent, /reduza a área/);
  estimateFails = true;
  await map.refreshTileEstimate();
  assert.match($("map-status").textContent, /cena atual foi preservada/);
  assert.deepEqual(state.dem, activeScene);
  Object.assign(state.dem, previousScene);
  estimateFails = false;
  estimateDownloadable = true;
  estimateBytes = null;
  await map.refreshTileEstimate();
});

test("test_viewport", t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  const event = {button:0,clientX:400,clientY:300,preventDefault(){}};
  const view = $("viewport");
  $("zoom-in").click();
  $("zoom-out").click();
  $("zoom-100").click();
  view.onwheel(event);
  $("zoom-fit").click();
  const originalZoom = state.zoom;
  $("viewport").clientHeight = 200;
  window.onresize();
  assert.ok(state.zoom < originalZoom);
  $("zoom-in").click();
  const manualZoom = state.zoom;
  $("viewport").clientHeight = 600;
  window.onresize();
  assert.equal(state.zoom, manualZoom);
  $("zoom-fit").click();
  for (const id of ["sun-compass","viewport"]) {
    $(id).onpointerdown(event);
    $(id).onpointermove(event);
    $(id).onpointerup();
  }
  $("brush-add").click();
  view.onpointerdown(event);
  view.onpointermove(event);
  view.onpointerup();
  assert.equal(state.clouds.paint.length,2);
  $("undo").click();
  assert.equal(state.clouds.paint.length,0);
  $("redo").click();
  assert.equal(state.clouds.paint.length,2);
  $("brush-undo").click();
  assert.equal(state.clouds.paint.length,0);
  $("brush-clear").click();
});

test("test_history_and_recovery", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  const {record} = await import("../web/history.js");
  const initial = state.light.exposure;
  state.light.exposure = initial + 0.1;
  record();
  state.light.exposure = initial + 0.2;
  record();
  assert.equal($("undo").disabled,false);
  $("undo").click();
  assert.equal(state.light.exposure,initial);
  $("redo").click();
  assert.equal(state.light.exposure,initial + 0.2);
  $("project-name").value = "Recover me";
  $("project-name").oninput();
  window.onpagehide();
  await flush();
  const recovery = JSON.parse(localStorage.getItem("toporender.recovery.v1"));
  assert.equal(recovery.ui.name,"Recover me");
  let prevented = false;
  document.onkeydown({ctrlKey:true,metaKey:false,altKey:false,key:"z",target:{matches:()=>true},preventDefault(){prevented=true;}});
  assert.equal(prevented,false);
  document.onkeydown({ctrlKey:true,metaKey:false,altKey:false,key:"z",target:{matches:()=>false},preventDefault(){prevented=true;}});
  assert.equal(state.light.exposure,initial);
  document.onkeydown({ctrlKey:true,metaKey:false,altKey:false,key:"y",target:{matches:()=>false},preventDefault(){}});
  assert.equal(state.light.exposure,initial + 0.2);
  $("project-name").value = "Other";
  $("recover").click();
  await flush();
  assert.equal($("project-name").value,"Recover me");
});

test("test_projects_search_favorites_and_panels", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  $("move-map").click();
  $("paint-map").click();
  assert.equal(state.brushMode,"add");
  $("move-map").click();
  assert.equal(state.brushMode,"off");
  $("erase-map").click();
  assert.equal(state.brushMode,"erase");
  $("move-map").click();
  $("nav-open").click();
  globalThis.prompt = () => "Cópia";
  $("nav-copy").click();
  await flush();
  assert.equal($("project-name").value,"Cópia");
  delete globalThis.prompt;
  $("project-name").value = "Mapa de teste";
  await $("project-save").onclick();
  assert.match($("toast").textContent,/salvo/);
  const file = Object.assign(new Blob([new Uint8Array([1])]), {name:"scene.toporender"});
  await $("project-file").onchange({target:{files:[file],value:"scene"}});
  await flush();
  assert.equal($("project-name").value,"Imported");
  failProjectList = true;
  $("recent-toggle").click();
  await flush();
  failProjectList = false;
  assert.ok($("recent-projects").children.length > 0);
  $("recent-projects").children[0].click();
  await flush();
  assert.equal($("project-name").value,"Imported");
  assert.equal(state.zoom,2.5);
  assert.equal(state.panX,12);
  assert.equal(state.panY,14);
  assert.equal(state.cartography.contours_enabled,true);
  assert.equal(state.cartography.contour_interval_m,25);
  failRecentDownload = true;
  $("recent-projects").children[0].click();
  await flush();
  assert.match($("toast").textContent,/indisponível/);
  failRecentDownload = false;
  $("settings-search").oninput({target:{value:"sombra"}});
  assert.equal(groups[0].classList.contains("filtered"),false);
  assert.equal(groups[1].classList.contains("filtered"),true);
  $("settings-search").oninput({target:{value:"inexistente"}});
  assert.equal($("search-empty").hidden,false);
  const {toggleFavorite} = await import("../web/settings.js");
  toggleFavorite("presets","clay_cycles");
  assert.equal($("favorites-list").children.length,1);
  toggleFavorite("presets","clay_cycles");
  assert.equal($("favorites-list").children.length,0);
  toggleFavorite("palettes","clay_cycles");
  $("favorites-list").children[0].click();
  assert.equal(state.style.palette,"clay_cycles");
  $("favorite-palette").click();
  assert.equal($("favorite-palette").textContent,"★ Paleta atual");
  const separator = $("panel-resize");
  separator.onpointerdown({clientX:100,pointerId:1});
  separator.onpointermove({clientX:120,pointerId:1});
  separator.onpointerup();
  separator.onkeydown({key:"ArrowRight",preventDefault(){}});
  const inspectorSeparator = $("inspector-resize");
  inspectorSeparator.onpointerdown({clientX:100,pointerId:2});
  inspectorSeparator.onpointermove({clientX:110,pointerId:2});
  inspectorSeparator.onpointerup();
  inspectorSeparator.onkeydown({key:"ArrowLeft",preventDefault(){}});
  const tab = element();
  tab.className = "tab";
  tab.dataset.tab = "terrain";
  created.push(tab);
  window.matchMedia = () => ({matches:true});
  $("pane-terrain").scrollIntoView = () => {};
  const settings = await import("../web/settings.js");
  settings.initSettings(catalog);
  tab.click();
  assert.equal($("pane-terrain").open,true);
  assert.ok(layout.classList.contains("show-inspector"));
  $("panel-toggle").click();
  $("inspector-toggle").click();
  $("fullscreen").click();
  document.fullscreenElement = {};
  await $("fullscreen").onclick();
  $("compare-pin").click();
  await flush();
  assert.equal($("compare-before").hidden,false);
  assert.equal($("compare-before").style.transform,$("stage-img").style.transform);
  $("zoom-in").click();
  assert.equal($("compare-before").style.transform,$("stage-img").style.transform);
  $("compare-slider").value = "20";
  $("compare-slider").oninput();
  assert.equal($("viewport").style["--compare-split"],"20%");
  document.onkeydown({code:"Space",target:{matches:()=>false},preventDefault(){}});
  assert.equal($("compare-before").classList.contains("compare-hidden"),true);
  $("compare-pin").click();
  assert.equal($("compare-before").hidden,true);
  $("stage-img").naturalWidth = 0;
  $("compare-pin").click();
  await flush();
  assert.match($("toast").textContent,/Aguarde o preview/);
  $("stage-img").naturalWidth = 384;
  failProjectSave = true;
  await $("project-save").onclick();
  assert.match($("toast").textContent,/Falha de gravação/);
  failProjectSave = false;
  failProjectOpen = true;
  await $("project-file").onchange({target:{files:[file],value:"scene"}});
  await flush();
  assert.match($("toast").textContent,/corrompido/);
  failProjectOpen = false;
  failValidate = true;
  local.set("toporender.recovery.v1", JSON.stringify({spec:{render:{long_side:768,quality:"fast"}},ui:{name:"Saved"}}));
  $("recover").click();
  await flush();
  assert.match($("recovery-note").textContent,/ausente/);
  failValidate = false;
  $("dismiss-recovery").click();
  local.set("toporender.recovery.v1", JSON.stringify({spec:{},ui:{}}));
  failValidate = true;
  const {initProjects} = await import("../web/projects.js");
  initProjects();
  await flush();
  assert.match($("recovery-note").textContent,/arquivo ausente/);
  failValidate = false;
  local.set("toporender.recovery.v1", "{");
  initProjects();
  assert.match($("recovery-note").textContent,/corrompida/);
  $("dismiss-recovery").click();
  failStatus = true;
  const {initSettings} = await import("../web/settings.js");
  local.set("toporender.favorites.v1", "{");
  initSettings(catalog);
  await flush();
  failStatus = false;
  failStatusError = true;
  initSettings(catalog);
  await flush();
  failStatusError = false;
});

test("test_custom_palette_editor_adds_edits_and_removes_altitudes", async t => {
  t.mock.timers.enable({apis:["setTimeout", "setInterval"]});
  const settings = await import("../web/settings.js");
  const controls = await import("../web/controls.js");
  controls.bindControls();
  state.dem.elevation_range_m = [-200, 1800];
  state.style.palette = "clay_cycles";
  state.style.custom_palette = [];
  $("sel-palette").onchange({target:{value:"custom"}});
  assert.deepEqual(state.style.custom_palette, [[-200, "#31572c"], [1800, "#fff3b0"]]);
  assert.deepEqual(buildSpec(384, "fast").style.custom_palette, state.style.custom_palette);
  settings.initSettings(catalog);
  assert.equal($("custom-palette-editor").hidden, false);
  assert.match($("palette-range").textContent, /-200.0 a 1800.0 m/);
  assert.equal($("palette-stops").children.length, 2);

  $("palette-add-stop").click();
  assert.equal(state.style.custom_palette.length, 3);
  assert.equal(state.style.custom_palette[1][0], 800);
  const altitude = $("palette-stops").children[1].children[0].children[0];
  const color = $("palette-stops").children[1].children[1].children[0];
  color.value = "#16a34a";
  color.onchange({target:color});
  assert.equal(state.style.custom_palette[1][1], "#16a34a");
  altitude.value = "900";
  altitude.onchange({target:altitude});
  assert.equal(state.style.custom_palette[1][0], 900);
  assert.match($("palette-error").textContent, /^$/);
  $("palette-stops").children[1].children[2].click();
  assert.equal(state.style.custom_palette.length, 2);
});

test("test_custom_palette_range_error_updates_the_editor", () => {
  state.style.palette = "custom";
  const updated = updatePaletteRangeFromError("Paleta inválida. Faixa do DEM: -50 até 1200 m");
  assert.equal(updated, true);
  assert.deepEqual(state.dem.elevation_range_m, [-50, 1200]);
  assert.match($("palette-range").textContent, /-50.0 a 1200.0 m/);
  assert.equal(updatePaletteRangeFromError("Erro sem faixa"), false);
  assert.equal(updatePaletteRangeFromError("Faixa do DEM: 1200 até -50 m"), false);
});

test("test_custom_palette_uses_safe_bounds_for_float32_dem_ranges", async t => {
  t.mock.timers.enable({apis:["setTimeout", "setInterval"]});
  const {editableAltitudeRange, formatAltitudeRange} = await import("../web/altitude.js");
  const settings = await import("../web/settings.js");
  const controls = await import("../web/controls.js");
  state.dem.elevation_range_m = [1000.0010986328125, 3105.138427734375];
  state.style.palette = "clay_cycles";
  state.style.custom_palette = [];
  controls.bindControls();
  assert.deepEqual(editableAltitudeRange(state.dem.elevation_range_m), [1000.0011, 3105.1384]);
  assert.equal(formatAltitudeRange(state.dem.elevation_range_m), "1000.0011 a 3105.1384");
  assert.equal(editableAltitudeRange(null), null);
  assert.deepEqual(editableAltitudeRange([1.00001, 1.00002]), [1.00001, 1.00002]);
  assert.equal(formatAltitudeRange([-200, 1800]), "-200.0 a 1800.0");
  const selector = $("sel-palette");
  selector.value = "custom";
  selector.onchange({target: selector});
  settings.initSettings(catalog);

  assert.deepEqual(state.style.custom_palette, [[1000.0011, "#31572c"], [3105.1384, "#fff3b0"]]);
  assert.equal($("palette-range").textContent, "Faixa do DEM: 1000.0011 a 3105.1384 m");
  assert.equal(updatePaletteRangeFromError(
    "Paleta fora da faixa do DEM: Faixa do DEM: 1000.0010986328125 até 3105.138427734375 m"), true);
  assert.deepEqual(state.dem.elevation_range_m, [1000.0010986328125, 3105.138427734375]);
  assert.equal($("palette-range").textContent, "Faixa do DEM: 1000.0011 a 3105.1384 m");
});

test("test_solar_controls_roundtrip_without_changing_manual_light", async t => {
  t.mock.timers.enable({apis:["setTimeout", "setInterval"]});
  const controls = await import("../web/controls.js");
  controls.bindControls();
  state.light.azimuth = 222;
  state.light.elevation = 31;
  state.light.sun_intensity = 1.8;
  state.light.cast_shadows = false;
  $("solar-date").value = "2024-11-03";
  $("solar-time").value = "01:30";
  $("solar-timezone").value = "America/Denver";
  $("solar-latitude").value = "39.7";
  $("solar-longitude").value = "-105";
  $("solar-calculate").click();
  assert.deepEqual(state.solar, {
    enabled: true, latitude: 39.7, longitude: -105, local_date: "2024-11-03",
    local_time: "01:30", timezone: "America/Denver",
  });
  assert.deepEqual(buildSpec(384, "fast").solar, state.solar);
  assert.deepEqual([state.light.azimuth,state.light.elevation,state.light.sun_intensity,state.light.cast_shadows],
    [222,31,1.8,false]);

  state.solarPosition = {azimuth_deg:98.3,elevation_deg:47.3,is_above_horizon:true,
    ambiguous_local_time:true,utc_offset_minutes:-360};
  document.dispatchEvent(new Event("toporender:solar-position"));
  assert.match($("solar-status").textContent, /primeira ocorrência \(UTC−06:00\)/);
  assert.equal($("sl-el").disabled, true);
  $("chk-solar-enabled").checked = false;
  $("chk-solar-enabled").onchange({target:$("chk-solar-enabled")});
  assert.equal(state.solar.enabled, false);
  assert.equal($("sl-el").disabled, false);
  assert.equal(state.light.azimuth, 222);
  assert.equal(state.light.elevation, 31);
  assert.equal($("out-az").textContent, "222°");
  assert.equal($("out-el").textContent, "31°");
});

test("testShapefileSelection", async () => {
  const {prepareVectorFiles} = await import("../web/vector-files.js");
  const parts = ["A.dbf", "a.SHP", "a.shx"].map(name => new File(["xx"], name));
  const {file, headers} = prepareVectorFiles(parts);
  assert.equal(file.size, 6);
  assert.deepEqual(JSON.parse(headers["X-Shape-Parts"]), {".dbf":2,".shp":2,".shx":2});
  for (const files of [parts.slice(1), [...parts, parts[0]], [...parts, new File(["x"], "b.prj")],
    [{name:"x.kml",size:110000000}], [...parts, new File(["x"],"a.exe")]]) {
    assert.throws(() => prepareVectorFiles(files));
  }
});

test("testGpkgLayerCancelAndSelection", async t => {
  const {importFiles} = await import("../web/vector-files.js");
  const {uploadVectorFile} = await import("../web/controls.js");
  const file = new File(["sample"], "area.GPKG");
  const original = state.layers;
  const choose = mockImportDialog(t);
  const layers = ["one","two"];
  globalThis.fetch = async (url, opts) => ({ok:true, json:async () =>
    url.endsWith("/layers") ? {layers} : {choice:opts.headers["X-Vector-Layer"]}});
  await uploadVectorFile(file);
  assert.equal(state.layers, original);
  choose(1);
  assert.equal((await importFiles([file]))[0].choice, "1");
  layers.pop();
  assert.equal((await importFiles([file]))[0].choice, "0");
  globalThis.fetch = async () => ({ok:false, json:async () => ({error:"Inválido"})});
  await uploadVectorFile(file);
  assert.equal(state.layers, original);
});

function mockImportDialog(t) {
  const saved = {body:document.body, option:globalThis.Option, fetch:globalThis.fetch};
  t.after(() => {
    document.body = saved.body;
    globalThis.Option = saved.option;
    globalThis.fetch = saved.fetch;
  });
  let choice = null;
  globalThis.Option = class {constructor(name, index){ this.textContent = name; this.index = index; }};
  document.body = {append(dialog) {
    dialog.showModal = () => {
      const field = dialog.children[0].children[1];
      field.value = String(choice);
      if (field.className === "layer-options") {
        const selected = [choice].flat();
        field.children.forEach((label, i) => { label.children[0].checked = selected.includes(i); });
        field.onchange();
      }
      dialog.returnValue = choice !== null ? "ok" : "";
      dialog.onclose();
    };
  }};
  return value => { choice = value; };
}

async function testOpenFiles(...names) {
  const target = {files:names.map(name => new File(["data"], name)), value:"selected"};
  await $("project-file").onchange({target});
  assert.equal(target.value, "");
}

test("testUniversalOpen", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  const choose = mockImportDialog(t);
  const {initProjects} = await import("../web/projects.js");
  initProjects();
  const calls = [];
  globalThis.fetch = async url => {
    calls.push(url);
    return {ok:true, json:async () => ({layers:["area"], name:"area", path:url, counts:{point:1}})};
  };
  assert.match(html, /id="project-file"[^>]*multiple/);
  const formats = $("project-file").accept.split(",");
  for (const ext of ["zip","geojson","json","kml","kmz","gpkg","jpg","jpeg","webp"]) {
    assert.ok(formats.includes("." + ext));
    await testOpenFiles("area." + ext.toUpperCase());
    const kind = ["jpg","jpeg","webp"].includes(ext) ? "overlay" : "vector";
    assert.equal(calls.at(-1), "/api/" + kind + "/upload");
  }
  await testOpenFiles("area.dbf","area.shx","area.SHP","area.prj","area.cpg");
  assert.equal(state.layers[0].source, "area.SHP");
  for (const ext of ["tif","tiff","png"]) {
    assert.ok(formats.includes("." + ext));
    for (const choice of [0,1]) {
      choose(choice);
      await testOpenFiles("map." + ext);
      assert.equal(calls.at(-1), choice ? "/api/overlay/upload" : "/api/dem/upload");
    }
  }
  choose(null);
  calls.length = 0;
  await testOpenFiles();
  await testOpenFiles("map.PNG");
  await testOpenFiles("map.exe");
  assert.match($("toast").textContent, /não suportado/);
  await testOpenFiles("area.shp");
  await testOpenFiles("map.jpg", "scene.toporender");
  assert.deepEqual(calls, []);
});

function layerControl(key, index = 0) {
  const queue = [$("layer-list").children[index]];
  while (queue.length) {
    const node = queue.shift();
    if (node.dataset?.control === key) return node;
    queue.push(...(node.children || []));
  }
  throw Error("Controle ausente " + key);
}

function changeLayer(key, value, index = 0) {
  const input = layerControl(key, index);
  input[typeof value === "boolean" ? "checked" : "value"] = value;
  input.onchange();
}

test("testLayerEditingAndOrdering", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  const choose = mockImportDialog(t);
  state.layers = [];
  choose([0, 2]);
  globalThis.fetch = async (url, opts) => {
    if (url.endsWith("/layers")) return reply({layers:["ea", "ua", "uc"]});
    const index = opts.headers["X-Vector-Layer"];
    return reply({path:index, counts:index === "0" ? {point:1} : {polygon:1}});
  };
  await testOpenFiles("area.gpkg");
  assert.deepEqual(state.layers.map(l => l.name), ["ea","uc"]);
  layerControl("edit").click();
  changeLayer("name", "  Ponto  ");
  changeLayer("radius", "9");
  changeLayer("opacity", "40");
  changeLayer("color", "#123456");
  changeLayer("width", "5", 1);
  layerControl("down").click();
  let [polygon, point] = buildSpec(384, "fast").layers;
  assert.equal(polygon.width, 5);
  assert.deepEqual([point.name, point.color, point.radius, point.opacity], ["Ponto","#123456",9,40]);
  layerControl("up", 1).click();
  assert.equal(state.layers[0].name, "Ponto");
  globalThis.fetch = async () => reply({path:"mixed",counts:{point:14,polygon:1}});
  await testOpenFiles("mixed.kml");
  assert.deepEqual(state.layers.slice(0,2).map(l => [l.kind,l.count]), [["point",14],["polygon",1]]);
  changeLayer("visible", false);
  assert.equal(state.layers[1].visible, true);
  assert.equal(state.layers.length, 4);
  changeLayer("name", " ");
  assert.ok(state.layers[0].name.trim());
  state.layers = Array(64).fill(point);
  await testOpenFiles("full.kml");
  assert.equal(state.layers.length, 64);
  assert.match($("toast").textContent, /64/);
  state.layers = [];
});

test("testEmptyGpkgAndLegacyPoints", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  const {syncVectorControls} = await import("../web/layers.js");
  const choose = mockImportDialog(t);
  state.layers = [];
  state.vector = {path:"old.geojson", counts:{point:2,polygon:0}, enabled:true, clip:true};
  syncVectorControls();
  assert.equal(state.layers[0].kind, "point");
  assert.equal(state.layers[0].clip, false);
  globalThis.fetch = async () => reply({layers:["ua"], empty:[0]});
  await testOpenFiles("empty.gpkg");
  assert.match($("toast").textContent, /vazias/);
  assert.equal(state.layers.length, 1);
  choose([0,1]);
  globalThis.fetch = async url => url.endsWith("/layers")
    ? reply({layers:["ua","ea"], empty:[0]}) : reply({path:"ea",counts:{point:1}});
  await testOpenFiles("points.gpkg");
  assert.deepEqual(state.layers.map(item => item.path), ["ea","old.geojson"]);
  state.layers = [];
});

test("testLayerStyleKeepsEditorAndHistory", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  const {initHistory,undo,redo} = await import("../web/history.js");
  const {syncVectorControls} = await import("../web/layers.js");
  state.layers = [];
  initHistory(syncVectorControls, () => {}, () => {});
  await testOpenFiles("test.geojson");
  layerControl("edit").click();
  const color = layerControl("color");
  changeLayer("name", "Área de estudo");
  assert.equal(layerControl("color"), color);
  changeLayer("width", "99");
  assert.equal(state.layers[0].width, 16);
  changeLayer("opacity", "");
  assert.equal(state.layers[0].opacity, 100);
  undo();
  assert.equal(state.layers.length, 0);
  redo();
  assert.equal(state.layers[0].name, "Área de estudo");
  state.layers = [];
});

test("testAutoVectorView", async () => {
  const {usesMap} = await import("../web/vector-view.js");
  const layers = [{path:"a"}];
  for (const source of ["demo","file"]) {
    assert.equal(usesMap({layers,dem:{source}}), true);
    assert.equal(usesMap({layers:[],dem:{source}}), false);
  }
  assert.equal(usesMap({layers,dem:{source:"file",georeferenced:true}}), false);
  assert.equal(usesMap({layers,dem:{source:"terrarium"}}), false);
  assert.equal(usesMap({layers,dem:{source:"terrarium",vectorView:true}}), true);
});

function leafletFixture(t) {
  const seen = {shapes:[], fits:[], requests:[], zoom:3};
  const saved = {fetch:globalThis.fetch, observer:globalThis.ResizeObserver, L:window.L};
  t.after(() => {
    globalThis.fetch = saved.fetch;
    globalThis.ResizeObserver = saved.observer;
    window.L = saved.L;
    state.layers = [];
    state.dem.vectorView = false;
  });
  const add = {addTo(){return this;}};
  const bounds = {isValid:()=>true, getWest:()=>-44, getEast:()=>-43, getNorth:()=>-18, getSouth:()=>-20};
  const map = {setView(){},on(){},invalidateSize(){},getCenter:()=>({lat:-19,lng:-43}),
    getZoom:()=>seen.zoom, setZoom:n=>{seen.zoom=n;}, getBounds:()=>bounds,
    fitBounds:b=>seen.fits.push(b)};
  globalThis.ResizeObserver = class { constructor(fn){this.fn=fn;} observe(){this.fn();} };
  window.L = {map:()=>map, control:{attribution:()=>add}, canvas:()=>({}),
    featureGroup:()=>({...add,clearLayers(){seen.shapes=[];},getBounds:()=>bounds}),
    circleMarker:(_,style)=>style,
    geoJSON:(shapes,options)=>({getBounds:()=>bounds,addTo(){
      for (const geometry of shapes) seen.shapes.push({
        ...options.style({geometry}), radius:options.pointToLayer().radius,
      });
    }}),
    tileLayer:url=>({...add,remove(){seen.removed=true;},once(_,fn){seen.error=fn;seen.url=url;}})};
  globalThis.fetch = async (url,opts) => {
    seen.requests.push(url);
    if (JSON.parse(opts.body).path === "missing") return reply({error:"Ausente"},400);
    return reply([{type:"Point"}, {type:"MultiPolygon"}]);
  };
  return seen;
}

test("testOfflineVectorInteraction", async t => {
  t.mock.timers.enable({apis:["setTimeout","setInterval"]});
  const seen = leafletFixture(t);
  const {syncView,zoomTo,downloadView} = await import("../web/vector-view.js");
  const {navigate,mapArea} = await import("../web/vector-map.js");
  const points = {path:"mixed",kind:"point",visible:true,radius:8,opacity:75,color:"#ff0000"};
  state.layers = [points, {...points,kind:"polygon",width:3,color:"#00ff00"}];
  state.dem = {source:"demo"};
  assert.equal(syncView(schedulePreview), true);
  await flush();
  assert.deepEqual(seen.requests, ["/api/vector/geometry"]);
  assert.deepEqual(seen.shapes.map(x=>x.color), ["#00ff00","#ff0000"]);
  assert.equal(seen.shapes[1].fillOpacity, .75);
  assert.equal(seen.shapes[1].radius, 8);
  assert.equal(seen.shapes[0].weight, 3);
  assert.equal(seen.fits.length, 1);
  assert.equal(seen.url, undefined);
  points.visible = false;
  syncView(schedulePreview);
  await flush();
  assert.equal(seen.shapes.length, 1);
  zoomTo(points, schedulePreview);
  await flush();
  assert.equal(points.visible, true);
  assert.equal(seen.fits.length, 2);
  assert.equal(seen.requests.length, 1);
  $("fit-layers").click();
  navigate(1);
  assert.equal(seen.zoom, 4);
  assert.deepEqual(mapArea(),[-44,-20,-43,-18]);
  t.mock.method($("src-bbox"), "click", () => { seen.opened = true; });
  $("dem-source").scrollIntoView = () => {};
  $("area-terrain").click();
  assert.equal(seen.opened, true);
  assert.deepEqual(["w","s","e","n"].map(k => Number($("bbox-"+k).value)), mapArea());
  $("vector-map").querySelectorAll = () => [element()];
  downloadView();
  $("mode-osm").click();
  assert.match(seen.url, /tile.openstreetmap.org/);
  seen.error();
  assert.equal(seen.removed, true);
  assert.match($("toast").textContent,/indisponível/);
  state.layers = [{...points,path:"missing"}];
  syncView(schedulePreview);
  await flush();
  assert.equal($("toast").textContent,"Ausente");
  state.dem = {source:"file",georeferenced:true};
  $("mode-terrain").click();
  assert.equal($("vector-map").hidden, true);
});
