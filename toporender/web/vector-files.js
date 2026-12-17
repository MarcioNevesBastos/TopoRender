import { uploadRawFile } from "./api.js";

const required = [".shp", ".shx", ".dbf"];
const extensions = [...required, ".prj", ".cpg"];

function splitName(file) {
  const name = file.name.toLowerCase();
  const dot = name.lastIndexOf(".");
  return [name.slice(0, dot), name.slice(dot)];
}

export function prepareVectorFiles(files) {
  if (files.reduce((sum, file) => sum + file.size, 0) > 100 * 1024 ** 2) {
    throw new Error("O vetor excede 100 MiB.");
  }
  const [base, ext] = splitName(files[0]);
  if (files.length === 1 && !extensions.includes(ext)) return {file:files[0], headers:{}};
  const sizes = {};
  for (const file of files) {
    const [stem, suffix] = splitName(file);
    if (!base || stem !== base || !extensions.includes(suffix) || suffix in sizes) {
      throw new Error("Selecione um único Shapefile com componentes de mesmo nome.");
    }
    sizes[suffix] = file.size;
  }
  if (required.some(key => !sizes[key])) throw new Error("Selecione .shp, .shx e .dbf juntos.");
  return {file:new File(files, base + ".shp"), headers:{"X-Shape-Parts":JSON.stringify(sizes)}};
}

export async function importFiles(files) {
  const {file, headers} = prepareVectorFiles(files);
  if (!/\.gpkg$/i.test(file.name)) return [await uploadRawFile(file, "/api/vector/upload", headers)];
  const {layers, empty = []} = await uploadRawFile(file, "/api/vector/layers");
  if (empty.length === layers.length) throw new Error("Todas as camadas estão vazias.");
  const indices = layers.length === 1 ? [0] : await chooseLayers(layers, empty);
  if (!indices) return null;
  if (indices.length > 64) throw new Error("Selecione até 64 camadas.");
  const results = [];
  for (const index of indices) {
    const data = await uploadRawFile(file, "/api/vector/upload", {"X-Vector-Layer":String(index)});
    results.push({...data, table:layers[index]});
  }
  return results;
}

export function chooseOption(label, options) {
  const select = document.createElement("select");
  select.setAttribute("aria-label", label);
  options.forEach((name, index) => select.append(new Option(name, index)));
  return promptSelection(label, select, () => Number(select.value));
}

function chooseLayers(options, empty) {
  const first = options.findIndex((_, i) => !empty.includes(i));
  const list = document.createElement("div");
  list.className = "layer-options";
  const inputs = options.map((name, index) => {
    const label = document.createElement("label");
    label.className = "check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.disabled = empty.includes(index);
    input.checked = index === first;
    label.append(input, input.disabled ? name + " (vazia)" : name);
    list.append(label);
    return input;
  });
  return promptSelection("Camadas do GeoPackage", list,
    () => inputs.flatMap((input, index) => input.checked && !input.disabled ? [index] : []));
}

function promptSelection(label, field, read) {
  const dialog = document.createElement("dialog");
  dialog.className = "vector-layer";
  dialog.setAttribute("aria-label", label);
  const form = document.createElement("form");
  form.method = "dialog";
  const ok = document.createElement("button");
  ok.textContent = "Importar";
  ok.className = "btn btn-primary";
  ok.value = "ok";
  const cancel = document.createElement("button");
  cancel.className = "btn btn-secondary";
  cancel.textContent = "Cancelar";
  if (field.className === "layer-options") field.onchange = () => { ok.disabled = !read().length; };
  form.append(label, field, ok, cancel);
  dialog.append(form);
  document.body.append(dialog);
  return new Promise(resolve => {
    dialog.onclose = () => {
      dialog.remove();
      resolve(dialog.returnValue === "ok" ? read() : null);
    };
    dialog.showModal();
  });
}
