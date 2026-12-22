#!/bin/bash
# Instala el .dmg como lo haría una persona (abrirlo y arrastrar a Aplicaciones), abre la app y comprueba el motor.
# Uso: probar_mac.sh ARCHIVO.dmg NOMBRE CARPETA
set -euo pipefail
dmg="$1"; nombre="$2"; carpeta="$3"; mkdir -p "$carpeta"
punto=$(hdiutil attach -nobrowse "$dmg" | awk -F'\t' '/\/Volumes\//{print $NF}')
rm -rf /Applications/IusGraph.app; cp -R "$punto/IusGraph.app" /Applications/; hdiutil detach "$punto" >/dev/null
echo "Instalada: $(defaults read /Applications/IusGraph.app/Contents/Info CFBundleShortVersionString) $(lipo -archs /Applications/IusGraph.app/Contents/MacOS/* | tr '\n' ' ')"
open /Applications/IusGraph.app
for i in $(seq 1 90); do curl -sf -o /dev/null http://127.0.0.1:8766/ && break; sleep 1; done
curl -sf -o /dev/null http://127.0.0.1:8766/ && echo "OK el motor responde" || { echo "FALLA: el motor no responde"; exit 1; }
sleep 10
screencapture -x "$carpeta/mac-$nombre.png" || echo "sin captura"
osascript -e 'tell application "System Events" to get {name, size} of windows of (first process whose bundle identifier is "com.dariomorales.iusgraph")' || echo "sin acceso a la ventana"
osascript -e 'tell application "IusGraph" to quit' || true
for i in $(seq 1 20); do curl -sf -o /dev/null http://127.0.0.1:8766/ || { echo "OK el motor se cierra con la app"; exit 0; }; sleep 1; done
echo "FALLA: el motor quedó suelto"; exit 1
