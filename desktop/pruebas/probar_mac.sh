#!/bin/bash
# Prueba la app en macOS como la usaría una persona.
# Uso: probar_mac.sh actualizar|botones ARCHIVO.dmg NOMBRE CARPETA
set -euo pipefail
que="$1"; dmg="$2"; nombre="$3"; carpeta="$4"; mkdir -p "$carpeta"; aqui="$(cd "$(dirname "$0")" && pwd)"
falla() { echo "FALLA: $1"; screencapture -x "$carpeta/mac-$nombre-falla.png" || true; exit 1; }
vivo() { curl -sf -m 3 -o /dev/null http://127.0.0.1:8766/; }
espera() { local que="$1" n="$2"; shift 2; for _ in $(seq 1 "$n"); do "$@" && { echo "OK $que"; return 0; }; sleep 1; done; falla "$que"; }
version() { defaults read /Applications/IusGraph.app/Contents/Info CFBundleShortVersionString; }
clic() { osascript -l JavaScript "$aqui/clic_mac.js" "$1" || falla "botón $1"; }
muerto() { ! vivo; }

punto=$(hdiutil attach -nobrowse "$dmg" | awk -F'\t' '/\/Volumes\//{print $NF}')
rm -rf /Applications/IusGraph.app; cp -R "$punto/IusGraph.app" /Applications/; hdiutil detach "$punto" >/dev/null
antes=$(version); echo "Instalada: $antes"
open /Applications/IusGraph.app
espera "el motor responde" 90 vivo
sleep 10; screencapture -x "$carpeta/mac-$nombre.png"
avisos=$(osascript -e 'tell application "System Events" to get name of every process whose name contains "UserNotificationCenter"' 2>&1 || true)
echo "Avisos del sistema: ${avisos:-ninguno}"
[ "$que" = actualizar ] || [ -z "$avisos" ] || falla "la app pide un permiso al abrirse"
if [ "$que" = actualizar ]; then
  clic "Actualizar a v"
  cambio() { [ "$(version 2>/dev/null || echo "$antes")" != "$antes" ]; }
  espera "se instaló la versión nueva" 180 cambio
  sleep 10; espera "la app volvió a abrirse sola" 90 vivo
  echo "Actualizada: $antes -> $(version)"; screencapture -x "$carpeta/mac-$nombre-actualizada.png"
else
  clic "Conectar mi IA"; sleep 2
  for par in "Claude|claude.ai" "ChatGPT|chatgpt.com"; do
    printf nada | pbcopy
    clic "abrir ${par%|*}"; sleep 6
    [ "$(pbpaste)" = "https://mcp.iusgraph.dariomorales.com/mcp" ] || falla "«${par%|*}» no copió la dirección: $(pbpaste)"
    url=$(osascript -e 'tell application "Safari" to get URL of front document' 2>&1 || true)
    echo "Copiado: $(pbpaste) · Navegador: $url"
    pgrep -x Safari >/dev/null || falla "«${par%|*}» no abrió el navegador"
    screencapture -x "$carpeta/mac-$nombre-${par%|*}.png"
  done
  clic "Activar el SPIJ"
  spij() { curl -sf -m 3 http://127.0.0.1:3000/ui/api/estado | grep -q '"relayEstado":"conectado"'; }
  espera "el SPIJ se instala y se enciende" 180 spij
  sleep 3; screencapture -x "$carpeta/mac-$nombre-spij.png"
fi
osascript -e 'tell application "IusGraph" to quit' || true
espera "el motor se cierra con la app" 20 muerto
sin_spij() { ! curl -sf -m 3 -o /dev/null http://127.0.0.1:3000/health; }
espera "el SPIJ se apaga con la app" 20 sin_spij
