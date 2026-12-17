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
  if (/\.gpkg$/i.test(file.name)) {
    const {layers} = await uploadRawFile(file, "/api/vector/layers");
    const index = layers.length === 1 ? 0 : await chooseLayer(layers);
    if (index === null) return null;
    headers["X-Vector-Layer"] = String(index);
  }
  return uploadRawFile(file, "/api/vector/upload", headers);
}

function chooseLayer(layers) {
  const dialog = document.createElement("dialog");
  dialog.className = "vector-layer";
  dialog.setAttribute("aria-label", "Camada do GeoPackage");
  const form = document.createElement("form");
  form.method = "dialog";
  const select = document.createElement("select");
  select.setAttribute("aria-label", "Camada vetorial");
  layers.forEach((name, index) => select.append(new Option(name, index)));
  const ok = document.createElement("button");
  ok.textContent = "Importar";
  ok.className = "btn btn-primary";
  ok.value = "ok";
  const cancel = document.createElement("button");
  cancel.className = "btn btn-secondary";
  cancel.textContent = "Cancelar";
  form.append("Camada do GeoPackage ", select, ok, cancel);
  dialog.append(form);
  document.body.append(dialog);
  return new Promise(resolve => {
    dialog.onclose = () => {
      dialog.remove();
      resolve(dialog.returnValue === "ok" ? Number(select.value) : null);
    };
    dialog.showModal();
  });
}
