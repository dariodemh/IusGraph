"""Prueba la app instalada en Windows como la usaría una persona: actualizar, abrir y pulsar los botones.

Uso: python probar_windows.py actualizar|botones CARPETA_DE_CAPTURAS
La página de la app se maneja por el puerto de depuración de WebView2; los clics son clics de verdad.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import websocket  # websocket-client
from PIL import ImageGrab

APP = next((p for b in (os.environ["LOCALAPPDATA"], os.environ["ProgramFiles"], os.environ["LOCALAPPDATA"] + r"\Programs")
            for p in Path(b, "IusGraph").glob("*.exe") if "uninst" not in p.name.lower() and "engine" not in p.name.lower()), None)
MOTOR = "http://127.0.0.1:8766/"


def ps(orden: str) -> str:
    return subprocess.run(["powershell", "-NoProfile", "-Command", orden], capture_output=True, text=True).stdout.strip()


def version() -> str:
    return ps(f"(Get-Item '{APP}').VersionInfo.ProductVersion")


def esperar(que: str, f, segundos: int = 120):
    fin = time.time() + segundos
    ultimo = None
    while time.time() < fin:
        try:
            if r := f():
                print("OK", que, flush=True)
                return r
        except Exception as e:  # noqa: BLE001 — todavía no está listo
            ultimo = e
        time.sleep(1)
    captura(Path(sys.argv[2]), "windows-falla")
    print(ps("Get-CimInstance Win32_Process -Filter \"Name like '%webview2%' or Name like 'iusgraph%'\" | % { $_.CommandLine.Substring(0, [Math]::Min(700, $_.CommandLine.Length)) }"))
    raise SystemExit(f"FALLA: {que} ({ultimo})")


def abrir() -> None:
    opciones = "--remote-debugging-port=9222 --remote-allow-origins=*"
    # Con una sesión de administrador, WebView2 solo atiende la política del equipo; la variable vale para las demás
    ps(r"$k='HKLM:\SOFTWARE\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments'; New-Item $k -Force | Out-Null; "
       f"Set-ItemProperty $k '{APP.name}' '{opciones}'")
    subprocess.Popen([str(APP)], env={**os.environ, "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": opciones})


def cerrar() -> None:
    subprocess.run(["taskkill", "/IM", APP.name, "/F"], capture_output=True)
    esperar("el motor se cierra con la app", lambda: not motor_vivo(), 30)


def motor_vivo() -> bool:
    try:
        return urllib.request.urlopen(MOTOR, timeout=3).status == 200
    except OSError:
        return False


def spij_vivo() -> bool:
    try:
        return urllib.request.urlopen("http://127.0.0.1:3000/health", timeout=3).status == 200
    except OSError:
        return False


class Pagina:
    def __init__(self) -> None:
        t = esperar("la ventana cargó", lambda: next((x for x in json.load(urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=3))
                                                      if x["type"] == "page" and "tauri" in x["url"]), None))
        self.ws, self.n = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=60), 0

    def pedir(self, metodo: str, **p):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": metodo, "params": p}))
        while True:
            r = json.loads(self.ws.recv())
            if r.get("id") == self.n:
                return r.get("result", {})

    def js(self, codigo: str):
        return self.pedir("Runtime.evaluate", expression=codigo, awaitPromise=True, returnByValue=True).get("result", {}).get("value")

    def clic(self, selector: str) -> None:
        s = json.dumps(selector)
        r = esperar(f"se ve {selector}", lambda: self.js(
            f"(()=>{{const e=document.querySelector({s}); if(!e||!e.offsetParent) return null; e.scrollIntoView({{block:'center'}}); "
            "const r=e.getBoundingClientRect(); return [r.x+r.width/2, r.y+r.height/2]})()"), 60)
        for tipo in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.pedir("Input.dispatchMouseEvent", type=tipo, x=r[0], y=r[1], button="left" if tipo != "mouseMoved" else "none", clickCount=1)


def captura(carpeta: Path, nombre: str) -> None:
    carpeta.mkdir(parents=True, exist_ok=True)
    ImageGrab.grab().save(carpeta / f"{nombre}.png")


def main() -> None:
    que, carpeta = sys.argv[1], Path(sys.argv[2])
    if not APP:
        raise SystemExit("FALLA: la app no quedó instalada")
    antes = version()
    print("Instalada:", APP, antes, flush=True)
    abrir()
    esperar("el motor responde", motor_vivo)
    p = Pagina()
    time.sleep(8)
    captura(carpeta, f"windows-{antes}-abierta")
    if que == "actualizar":
        p.clic("#btn-update-app")
        esperar("se instaló la versión nueva", lambda: version() != antes, 240)
        esperar("la app volvió a abrirse sola", lambda: APP.name.lower() in ps("Get-Process | % { $_.Name + '.exe' }").lower() and motor_vivo())
        time.sleep(8)
        print("Actualizada:", antes, "->", version(), flush=True)
        captura(carpeta, f"windows-{antes}-a-{version()}")
    else:
        p.clic("[data-view=connect]")
        direccion = p.js("document.getElementById('connect-url').textContent")
        for boton, pagina in (("claude", "claude.ai/settings/connectors"), ("chatgpt", "chatgpt.com/#settings")):
            ps("Set-Clipboard 'nada'")
            if os.environ.get("CI"):  # con Edge ya abierto, el proceso que lleva la dirección dura un instante y no se alcanza a ver
                subprocess.run(["taskkill", "/IM", "msedge.exe", "/F"], capture_output=True)
                time.sleep(2)
            p.pedir("Page.bringToFront")
            p.clic(f"[data-conectar={boton}]")
            esperar(f"«{boton}» abre {pagina}", lambda: pagina in ps("Get-CimInstance Win32_Process | % { $_.CommandLine }"), 40)
            copiado = ps("Get-Clipboard")
            print("Copiado:", copiado, flush=True)
            if copiado != direccion:
                raise SystemExit(f"FALLA: «{boton}» no copió la dirección ({copiado!r})")
            time.sleep(3)
            captura(carpeta, f"windows-{antes}-{boton}")
        if p.js("!!document.getElementById('btn-spij-activar')"):  # desde la 1.5.1
            p.clic("#btn-spij-activar")
            esperar("el SPIJ se instala y se enciende", lambda: p.js("document.getElementById('spij-estado').textContent") == "Encendido", 180)
            print("Dirección del SPIJ:", "/u/" in p.js("document.getElementById('spij-url').textContent"), flush=True)
            time.sleep(1)
            captura(carpeta, f"windows-{antes}-spij")
            p.clic("[data-view=participa]")
            esperar("Participa muestra el tablero", lambda: "Cargando" not in p.js("document.getElementById('p-obras').textContent"), 30)
            captura(carpeta, f"windows-{antes}-participa")
    cerrar()
    esperar("el SPIJ se apaga con la app", lambda: not spij_vivo(), 20)


main()
