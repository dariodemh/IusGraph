"""Corre en tu computadora la misma validación que GitHub. Sirve en Windows, macOS y Linux, con Python 3.11 o posterior.

    python scripts/comprobar.py             # todo, como en GitHub
    python scripts/comprobar.py --rapido    # sin las pruebas del código; basta si solo cambiaste leyes o wiki

La primera vez crea la carpeta .venv e instala ahí lo necesario (requiere internet). Después la reutiliza.
La base se compila en una carpeta temporal: no toca la que tengas en dist/. GitHub llama a este mismo archivo
(.github/workflows/ci_and_publish.yml), así que un paso nuevo se agrega aquí y vale para los dos.
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
VENV = RAIZ / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
EXTRAS = ".[dev,mcp,hf]"


def correr(*args, **kw):
    """Corre Python del entorno del repositorio y devuelve su código de salida."""
    return subprocess.run([str(PYTHON), *map(str, args)], cwd=RAIZ, env={**os.environ, "PYTHONUTF8": "1"}, **kw).returncode


def preparar_entorno():
    """Crea .venv si falta e instala las dependencias si pyproject.toml cambió desde la última vez."""
    huella = hashlib.sha256((RAIZ / "pyproject.toml").read_bytes() + str(RAIZ).encode()).hexdigest()
    marca = VENV / "iusgraph-instalado"
    if PYTHON.exists() and marca.exists() and marca.read_text() == huella:
        return True
    if not PYTHON.exists():
        print("Creo el entorno en .venv (solo la primera vez)…", flush=True)
        nuevo = not VENV.exists()
        if subprocess.run([sys.executable, "-m", "venv", str(VENV)]).returncode:
            if nuevo:
                shutil.rmtree(VENV, ignore_errors=True)
            print("No se pudo crear .venv. En Debian o Ubuntu instala antes el paquete python3-venv.", file=sys.stderr)
            return False
    print("Instalo las dependencias…", flush=True)
    if correr("-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-e", EXTRAS):
        print("No se pudieron instalar las dependencias. Revisa tu conexión y vuelve a intentar.", file=sys.stderr)
        return False
    marca.write_text(huella)
    return True


def sin_observaciones_locales(dist):
    """Las observaciones privadas de quien compila no deben llegar a lo que se publica."""
    conn = sqlite3.connect(dist / "iusgraph.db")
    n = conn.execute("SELECT count(*) FROM observaciones WHERE visibilidad = 'local'").fetchone()[0]
    conn.close()
    fugas = [f.name for f in (dist / "dataset").glob("*.jsonl") if '"visibilidad": "local"' in f.read_text(encoding="utf-8")]
    if n or fugas:
        print(f"Observaciones locales en la base compilada: {n} en SQLite, archivos: {fugas}")
        return 1
    print("Sin observaciones locales.")
    return 0


def paginas_por_revisar(db):
    """Resume `iusgraph wiki check`: una línea por página. Es informativo, no hace fallar la validación."""
    r = subprocess.run([str(PYTHON), "-m", "iusgraph.cli", "wiki", "check", "--db", str(db)], cwd=RAIZ, capture_output=True,
                       encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
    try:
        paginas = json.loads(r.stdout)
    except ValueError:
        print(f"No se pudo leer el estado de la wiki.\n{r.stderr}")
        return
    for pg in paginas:
        if pg["estado_calculado"] == "requiere_revision":
            print(f"{pg['id']}: {len(pg['alertas'])} avisos")
    print("Detalle: iusgraph wiki check, después de iusgraph compile. No impide enviar.")


def main(argv=None):
    for salida in (sys.stdout, sys.stderr):
        salida.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--rapido", action="store_true", help="no corre las pruebas del código")
    a = p.parse_args(argv)
    if sys.version_info < (3, 11):
        print(f"Hace falta Python 3.11 o posterior; este es {sys.version.split()[0]}. Descárgalo de https://www.python.org/downloads/", file=sys.stderr)
        return 1
    if not preparar_entorno():
        return 1

    with tempfile.TemporaryDirectory(prefix="iusgraph-", ignore_cleanup_errors=True) as tmp:
        dist = Path(tmp) / "dist"
        cli = ("-m", "iusgraph.cli")
        pasos = [("Leyes, relaciones y wiki (vault/)", lambda: correr(*cli, "validate"))]
        if not a.rapido:
            pasos.append(("Pruebas del código", lambda: correr("-m", "pytest", "-n", "auto", "--dist", "loadfile")))
        pasos += [
            ("Compilar la base", lambda: correr(*cli, "compile", "--dist", dist)),
            ("Privacidad de la base", lambda: sin_observaciones_locales(dist)),
        ]
        fallo = None
        for nombre, paso in pasos:
            print(f"\n== {nombre}", flush=True)
            inicio = time.monotonic()
            if paso():
                fallo = nombre
                break
            print(f"   Bien ({time.monotonic() - inicio:.0f} s)", flush=True)
        if not fallo:
            print("\n== Páginas de wiki por revisar (informativo)", flush=True)
            paginas_por_revisar(dist / "iusgraph.db")

    if fallo:
        print(f"\nFalló: {fallo}. El detalle está arriba.")
        return 1
    print("\nTodo bien." + (" Faltan las pruebas del código: corre sin --rapido antes de enviar cambios en src/." if a.rapido else " GitHub correrá esto mismo cuando envíes el cambio."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
