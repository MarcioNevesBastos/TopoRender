import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setImmediate as flush } from "node:timers/promises";
import { $, state } from "../web/state.js";
import { schedulePreview, runHighResDownload } from "../web/preview.js";

function element() {
  const classes = new Set();
  return {
    clientWidth: 800, clientHeight: 600, naturalWidth:384, naturalHeight:300,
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
    getBoundingClientRect() { return {left:0, top:0, width:100, height:100}; },
    getContext() { return {drawImage(){}}; },
    toBlob(callback) { callback(new Blob([new Uint8Array([1,2,3])])); },
    setPointerCapture() {}, click() { this.onclick?.(); },
  };
}

const html = readFileSync("web/index.html", "utf8");
const ids = new Map([...html.matchAll(/ id="([^"]+)"/g)].map(m => [m[1], element()]));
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
  getElementById: id => { if (!ids.has(id)) ids.set(id, element()); return ids.get(id); },
  querySelectorAll: selector => selector === ".sidebar-body .group" ? groups
    : selector === ".tab-pane" ? tabPanes : created.filter(node => selector === "[data-favorite-id]"
      ? node.dataset.favoriteId : node.className?.split(" ").includes(selector.slice(1))),
  querySelector: selector => created.find(node => selector.includes(node.dataset?.id)) || null,
  createElement: () => {const node=element();created.push(node);return node;},
  addEventListener(name, callback) {
    const previous = this["on"+name];
    this["on"+name] = event => { previous?.(event); callback(event); };
  },
  documentElement: {requestFullscreen: async()=>{},}, fullscreenElement: null,
  exitFullscreen: async()=>{},
};
globalThis.window = element();
const local = new Map();
globalThis.localStorage = {getItem:k=>local.get(k)||null, setItem:(k,v)=>local.set(k,v), removeItem:k=>local.delete(k)};
globalThis.Image = class {
  naturalWidth = 384;
  naturalHeight = 300;
  async decode() {}
};

const catalog = {
  presets: [{id: "clay_cycles", swatches: [], style: {}, floor: {}}],
  places: [{name: "Demo"}], palettes: [{id: "clay_cycles"}],
  aspect_ratios: [{id:"free"}], cloud_types: [{id:"none"}],
};
const requests = [];
let recentRows = [];
let failProjectSave = false;
let failProjectOpen = false;
let failProjectList = false;
let failRecentDownload = false;
let failValidate = false;
let failStatus = false;
let failStatusError = false;
function reply(data, status = 200) {
  return new Response(JSON.stringify(data), {status, headers: {"X-Render-Ms":"42"}});
}

globalThis.fetch = async (url, options) => {
  if (url.endsWith("preview")) {
    const size = JSON.parse(options.body).render.long_side;
    return new Promise(resolve => requests.push({size, resolve, signal: options.signal}));
  }
  if (url.endsWith("catalog")) return reply(catalog);
  if (url.endsWith("projects") ) return failProjectList ? reply([],503) : reply(recentRows);
  if (url.endsWith("validate")) return failValidate ? reply({error:"Arquivo ausente"},400) : reply({ok:true});
  if (url.endsWith("projects/save")) return failProjectSave ? reply({error:"Falha de gravação"},400)
    : reply({id:"a1",name:"Mapa de teste",filename:"cena.toporender",url:"/api/projects/a1"});
  if (url.endsWith("projects/open")) return failProjectOpen ? reply({error:"Projeto corrompido"},400)
    : reply({id:"a2",name:"Imported",spec:{render:{long_side:768,quality:"fast"}},
      ui:{previewRes:768,zoom:2.5,panX:12,panY:14}});
  if (url.endsWith("status")) {
    if (failStatusError) throw new Error("offline");
    return failStatus ? reply({},503) : reply({cpu_percent:0,ram_mib:200});
  }
  if (url.startsWith("/api/projects/")) return failRecentDownload
    ? reply({error:"Projeto recente indisponível"},404)
    : new Response(new Blob([new Uint8Array([1,2,3])]));
  if (url.endsWith("upload")) return reply({path:"uploaded", width:16, height:16});
  if (url.endsWith("storage")) return reply({tiles:1048576});
  if (url.includes("/jobs/")) return reply({stage:"Luz", percent:33, eta:2});
  return reply({width:192, height:160, total_ms:32});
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
  $("src-bbox").click();
  $("apply-bbox").click();
  assert.match($("toast").textContent, /inválidas/);
  for (const id of ["bbox-e","bbox-n"]) $(id).value = 1;
  for (const id of ["bbox-w","bbox-s"]) $(id).value = 0;
  $("apply-bbox").click();
  assert.deepEqual(state.dem.bbox,[0,0,1,1]);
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
