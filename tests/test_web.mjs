import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setImmediate as flush } from "node:timers/promises";
import { $, state } from "../web/state.js";
import { schedulePreview, runHighResDownload } from "../web/preview.js";

function element() {
  return {
    clientWidth: 800, clientHeight: 600, style: {}, dataset: {}, children: [],
    classList: {add() {}, remove() {}, toggle() {}},
    addEventListener(name, callback) { this["on"+name] = callback; },
    appendChild(node) { this.children.push(node); },
    getBoundingClientRect() { return {left:0, top:0, width:100, height:100}; },
    setPointerCapture() {}, click() { this.onclick?.(); },
  };
}

const html = readFileSync("web/index.html", "utf8");
const ids = new Map([...html.matchAll(/ id="([^"]+)"/g)].map(m => [m[1], element()]));
globalThis.document = {getElementById: id => ids.get(id), querySelectorAll: () => [], createElement: element};
globalThis.window = element();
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
function reply(data) {
  return new Response(JSON.stringify(data), {headers: {"X-Render-Ms":"42"}});
}

globalThis.fetch = async (url, options) => {
  if (url.endsWith("preview")) {
    const size = JSON.parse(options.body).render.long_side;
    return new Promise(resolve => requests.push({size, resolve, signal: options.signal}));
  }
  if (url.endsWith("catalog")) return reply(catalog);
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
  $("brush-undo").click();
  assert.equal(state.clouds.paint.length,0);
  $("brush-clear").click();
});
