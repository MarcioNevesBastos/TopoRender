import { $, showToast } from "./state.js";

async function uploadRawFile(file, endpoint = "/api/upload", headers = {}) {
  const resp = await fetch(endpoint, {
    method: "POST",
    headers: { ...headers, "X-Filename": encodeURIComponent(file.name) },
    body: file,
  });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || "Erro no upload");
  return data;
}

export { uploadRawFile };

async function storage(clear) {
  try {
    const response = clear
      ? await fetch("/api/tiles/clear", {method: "POST", headers: {"X-Confirm": "tiles"}})
      : await fetch("/api/storage");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    const names = {uploads: "Uploads", outputs: "Exportações", tiles: "Tiles", numba: "Numba"};
    $("usage").textContent = Object.entries(data)
      .map(([k, bytes]) => names[k] + " · " + (bytes / 1048576).toFixed(2) + " MiB").join("\n");
  } catch (err) {
    showToast(err.message, true);
  }
}

export function initStorage() {
  $("storage").ontoggle = () => {
    if ($("storage").open) storage(false);
  };
  $("clear-tiles").onclick = () => {
    if (confirm("Remover o cache de tiles? Os mapas poderão exigir novo download.")) storage(true);
  };
}
