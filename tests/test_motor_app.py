"""El motor de la app se cierra solo si la app desaparece."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def test_el_motor_termina_cuando_la_app_muere():
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    guion = (f"import sys, time; sys.path.insert(0, {str(RAIZ / 'desktop' / 'sidecar')!r}); import entrypoint, threading, os; "
             "threading.Thread(target=entrypoint._vigilar_app, args=(int(os.environ['IUSGRAPH_PADRE']),), daemon=True).start(); "
             "print('listo', flush=True); time.sleep(40); sys.exit(7)")
    motor = subprocess.Popen([sys.executable, "-c", guion], env={**os.environ, "IUSGRAPH_PADRE": str(app.pid)}, stdout=subprocess.PIPE, text=True)
    try:
        assert motor.stdout is not None and motor.stdout.readline().strip() == "listo"
        assert motor.poll() is None
        app.kill()
        app.wait(10)
        assert motor.wait(15) == 0
    finally:
        for p in (app, motor):
            if p.poll() is None:
                p.kill()
