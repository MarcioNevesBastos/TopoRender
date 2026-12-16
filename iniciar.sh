#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker compose up -d --build --wait studio
url=http://127.0.0.1:8765
printf 'Studio pronto em %s\n' "$url"
if command -v xdg-open >/dev/null && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    xdg-open "$url" || printf 'Abra o endereço acima no navegador.\n'
fi
