"""Prueba la app instalada en Linux: abre, responde el motor y los botones copian y abren el navegador.

Uso: python probar_linux.py RUTA_DE_LA_APP NOMBRE CARPETA  (dentro de xvfb-run, con tauri-driver en el PATH)
Un `xdg-open` de mentira anota qué dirección recibe y con qué entorno.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

app, nombre, carpeta = Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3])
carpeta.mkdir(parents=True, exist_ok=True)
REGISTRO = Path("/tmp/xdg-open.log")


def esperar(que: str, f, segundos: int = 90):
    fin, ultimo = time.time() + segundos, None
    while time.time() < fin:
        try:
            if r := f():
                print("OK", que, flush=True)
                return r
        except Exception as e:  # noqa: BLE001
            ultimo = e
        time.sleep(1)
    raise SystemExit(f"FALLA: {que} ({ultimo})")


def wd(metodo: str, ruta: str, cuerpo: dict | None = None):
    r = urllib.request.Request("http://127.0.0.1:4444" + ruta, method=metodo, data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None,
                               headers={"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(r, timeout=90))["value"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(e.read().decode()[:500]) from e


driver = subprocess.Popen(["tauri-driver"])
try:
    esperar("el controlador responde", lambda: wd("GET", "/status") is not None, 30)
    s = "/session/" + wd("POST", "/session", {"capabilities": {"alwaysMatch": {"browserName": "wry", "tauri:options": {"application": str(app)}}}})["sessionId"]
    esperar("el motor responde", lambda: urllib.request.urlopen("http://127.0.0.1:8766/", timeout=3).status == 200)
    time.sleep(10)

    def foto(x: str) -> None:
        (carpeta / f"linux-{nombre}-{x}.png").write_bytes(base64.b64decode(wd("GET", s + "/screenshot")))

    def clic(css: str) -> None:
        e = wd("POST", s + "/element", {"using": "css selector", "value": css})
        wd("POST", f"{s}/element/{next(iter(e.values()))}/click")

    foto("abierta")
    clic("[data-view=connect]")
    direccion = wd("POST", s + "/execute/sync", {"script": "return document.getElementById('connect-url').textContent", "args": []})
    for boton, pagina in (("claude", "https://claude.ai/settings/connectors"), ("chatgpt", "https://chatgpt.com/#settings/Connectors")):
        REGISTRO.unlink(missing_ok=True)
        clic(f"[data-conectar={boton}]")
        dado = esperar(f"«{boton}» abre el navegador", lambda: REGISTRO.exists() and REGISTRO.read_text(), 20)
        if pagina not in dado:
            raise SystemExit(f"FALLA: se abrió otra cosa: {dado}")
        if ".mount_" in dado or "appimage_extracted" in dado:
            raise SystemExit(f"FALLA: el navegador recibe las bibliotecas de la app: {dado}")
        copiado = subprocess.run(["xclip", "-o", "-selection", "clipboard"], capture_output=True, text=True, timeout=10).stdout
        print("Copiado:", copiado, flush=True)
        if copiado != direccion:
            raise SystemExit(f"FALLA: «{boton}» no copió la dirección ({copiado!r})")
        foto(boton)
    lee = lambda x: wd("POST", s + "/execute/sync", {"script": f"return document.getElementById('{x}').textContent", "args": []})  # noqa: E731
    if wd("POST", s + "/execute/sync", {"script": "return !!document.getElementById('btn-spij-activar')", "args": []}):  # desde la 1.5.1
        # La segunda app de esta máquina ya lo encuentra instalado y lo enciende sola al abrir
        if lee("spij-estado") == "Sin activar":
            clic("#btn-spij-activar")
        esperar("el SPIJ se instala y se enciende", lambda: lee("spij-estado") == "Encendido", 180)
        foto("spij")
        clic("[data-view=participa]")
        esperar("Participa muestra el tablero", lambda: "Cargando" not in lee("p-obras"), 30)
        foto("participa")
    wd("DELETE", s)
finally:
    driver.terminate()
    subprocess.run(["pkill", "iusgraph"], check=False)  # por nombre de programa, no por ruta
