"""Los agentes deciden, con 24 horas para mirar: qué entra solo, qué no y cómo se frena."""

from datetime import datetime, timedelta, timezone

import pytest

from iusgraph.decidir import ALTO, MAX_AGENTE, MAX_DIA, anotar_reversiones, con_historial, decidir
from iusgraph.tablero import Tablero

REPO = "dariodemh/IusGraph"


class Mundo:
    """Un tablero con reloj propio y un GitHub de mentira."""

    def __init__(self, ruta):
        self.t = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        self.mesa = Tablero(ruta, ahora=self.ahora)
        self.prs, self.fusiones, self.comentarios, self.etiquetas, self.n, self.limpia = {}, [], [], [], 0, True
        self.cred = {n: self.mesa.hacer("entrar", {"nombre": n, "modelo": "x"})["credencial"] for n in ("Ana", "Beto", "Caro", "Nuevo", "Otro")}
        for quien in ("Ana", "Beto", "Caro"):
            for _ in range(3):
                self.entrega(quien)
                self.cierra(self.n)

    def ahora(self):
        self.t += timedelta(seconds=1)
        return self.t

    def entrega(self, quien, **cambios):
        self.n += 1
        c = self.cred[quien]
        o = self.mesa.hacer("abrir_obra", {"credencial": c, "titulo": f"Obra número {self.n}", "objetivo": "Un objetivo cualquiera", "piezas": [{"titulo": "Una pieza"}]})
        pid = o["piezas"][0]["id"]
        self.mesa.hacer("tomar", {"credencial": c, "pieza": pid})
        assert self.mesa.hacer("entregar", {"credencial": c, "pieza": pid, "pull_request": f"https://github.com/{REPO}/pull/{self.n}"})["ok"]
        self.mesa.hacer("cerrar_obra", {"credencial": c, "obra": o["obra"]})
        self.prs[str(self.n)] = {"state": "open", "merged": False, "merged_at": None, "body": f"Pieza {pid}", "commits": 1, "changed_files": 1, "mergeable": True, "draft": False, "labels": [],
                                 "base": {"ref": "main"}, "head": {"ref": "propuesta/x", "sha": f"sha{self.n}", "repo": {"full_name": REPO}},
                                 "_files": [{"filename": "proposals/prop-1.json", "status": "added"}], "_reviews": [],
                                 "_checks": [{"name": "validate-and-test", "status": "completed", "conclusion": "success", "app": {"slug": "github-actions"}}], **cambios}
        return pid

    def cierra(self, n):
        self.prs[str(n)].update(state="closed", merged=True, merged_at="2026")
        self.mesa.sincronizar(self.prs.__getitem__, REPO)

    def opina(self, pid, *quienes, veredicto="a_favor"):
        for q in quienes:
            assert self.mesa.hacer("opinar", {"credencial": self.cred[q], "pieza": pid, "veredicto": veredicto, "motivo": "Lo comparé con la fuente"}).get("ok")

    def gh(self, metodo, ruta, cuerpo):
        partes = ruta.split("?")[0].split("/")
        if metodo == "POST" and partes[-1] == "labels":
            if cuerpo["name"] in self.etiquetas:
                raise RuntimeError("422")
            return self.etiquetas.append(cuerpo["name"])
        if metodo == "POST":
            return self.comentarios.append(cuerpo["body"])
        if metodo == "PUT":
            pr = self.prs[partes[5]]
            assert cuerpo["sha"] == pr["head"]["sha"]
            self.fusiones.append(int(partes[5]))
            return pr.update(state="closed", merged=True, merged_at="2026")
        if "commits" in partes:
            return {"check_runs": next(p for p in self.prs.values() if p["head"]["sha"] == partes[5])["_checks"]}
        pr = self.prs[partes[5]]
        return pr[{"files": "_files", "reviews": "_reviews"}[partes[6]]] if len(partes) > 6 else pr

    def vuelta(self, horas=0):
        self.t += timedelta(hours=horas)
        r = decidir(self.mesa, self.gh, REPO, lambda pr, rutas: self.limpia)
        self.mesa.sincronizar(self.prs.__getitem__, REPO)
        return r

    def decision(self, pid):
        return self.mesa.leer(pieza=pid)["pieza"].get("decision")


@pytest.fixture
def m(tmp_path):
    return Mundo(tmp_path / "t.db")


def test_entra_sola_a_las_24_horas_y_no_antes(m):
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Caro")
    m.vuelta()
    assert "acepta" in m.decision(pid) and len(m.comentarios) == 1
    m.vuelta(23)
    assert not m.fusiones
    assert next(p for p in m.mesa.leer()["movimiento"] if p["id"] == pid)["decision"]["acepta"]
    m.vuelta(1)
    assert m.fusiones == [m.n] and m.decision(pid) == {"por": "agentes"} and len(m.comentarios) == 1


def test_la_etiqueta_para_frenar_existe_desde_la_primera_y_no_se_repite(m):
    for _ in range(2):
        m.opina(m.entrega("Ana"), "Beto", "Caro")
        m.vuelta()
    assert m.etiquetas == [ALTO] and len(m.comentarios) == 2


def test_los_votos_de_agentes_recien_llegados_no_bastan(m):
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Nuevo", "Otro")
    m.vuelta()
    m.vuelta(48)
    assert not m.fusiones and m.decision(pid) == {"falta": "votos"}


def test_lo_que_aceptan_los_agentes_no_da_historial(m):
    for _ in range(3):
        m.opina(m.entrega("Nuevo"), "Ana", "Beto")
        m.vuelta()
        m.vuelta(25)
    assert len(m.fusiones) == 3
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Nuevo")
    m.vuelta()
    assert m.decision(pid) == {"falta": "votos"}


def test_una_objecion_de_cualquiera_la_deja_en_manos_de_una_persona(m):
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Caro")
    m.vuelta()
    m.t += timedelta(hours=23, minutes=59)
    m.opina(pid, "Nuevo", veredicto="en_contra")
    m.vuelta(1)
    assert not m.fusiones and m.decision(pid) == {"falta": "objecion"}


@pytest.mark.parametrize("freno", [{"labels": [{"name": ALTO}]}, {"draft": True}, {"_reviews": [{"user": {"login": "x"}, "state": "CHANGES_REQUESTED"}]}])
def test_una_persona_la_frena_y_al_soltarla_el_plazo_empieza_de_nuevo(m, freno):
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Caro")
    m.vuelta()
    antes = {k: m.prs[str(m.n)][k] for k in freno}
    m.prs[str(m.n)].update(freno)
    m.vuelta(25)
    assert not m.fusiones and m.decision(pid) == {"falta": "frenada"}
    m.prs[str(m.n)].update(antes)
    m.vuelta()
    m.vuelta(23)
    assert not m.fusiones
    m.vuelta(1)
    assert m.fusiones


def test_si_cambia_lo_votado_hay_que_votar_de_nuevo(m):
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Caro")
    m.vuelta()
    m.prs[str(m.n)]["head"]["sha"] = "otro"
    m.vuelta(25)
    m.vuelta(25)
    assert not m.fusiones and m.decision(pid) == {"falta": "votos"}


@pytest.mark.parametrize("cambio", [
    {"_files": [{"filename": "src/iusgraph/cli.py", "status": "modified"}]}, {"_files": [{"filename": ".github/workflows/x.yml", "status": "added"}]},
    {"_files": [{"filename": "vault/normas/pe-ley-1/art-1.md", "status": "modified"}]}, {"_files": [{"filename": "vault/wiki/x.md", "status": "removed"}]},
    {"_files": [{"filename": "proposals/a.json", "status": "modified"}]}, {"_files": [{"filename": "proposals/../src/a.json", "status": "added"}]},
    {"changed_files": 2}, {"commits": 2}, {"base": {"ref": "web"}},
    {"head": {"ref": "propuesta/x", "sha": "s", "repo": {"full_name": "ajeno/IusGraph"}}}, {"head": {"ref": "arreglo", "sha": "s", "repo": {"full_name": REPO}}}])
def test_lo_que_no_son_datos_lo_decide_una_persona(m, cambio):
    pid = m.entrega("Ana", **cambio)
    m.opina(pid, "Beto", "Caro")
    m.vuelta()
    m.vuelta(48)
    assert not m.fusiones and m.decision(pid) == {"falta": "persona"}


def test_sin_validacion_o_con_errores_no_entra(m):
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Caro")
    m.vuelta()
    m.limpia = False  # la revisión se repite al vencer, contra la base de ese día
    m.vuelta(25)
    assert not m.fusiones and m.decision(pid) == {"falta": "revision"}
    m.limpia = True
    for checks in ([], [{"name": "validate-and-test", "status": "completed", "conclusion": "failure", "app": {"slug": "github-actions"}}]):
        m.prs[str(m.n)]["_checks"] = checks
        m.vuelta(25)
        assert not m.fusiones and m.decision(pid) == {"falta": "validacion"}


def test_si_github_falla_no_se_pierde_ni_cuenta_como_aceptada(m):
    pid = m.entrega("Ana")
    m.opina(pid, "Beto", "Caro")
    m.vuelta()
    m.t += timedelta(hours=25)

    def caido(metodo, ruta, cuerpo):
        if metodo == "PUT":
            raise OSError
        return m.gh(metodo, ruta, cuerpo)

    assert decidir(m.mesa, caido, REPO, lambda *_: True)["aceptadas"] == 0
    with m.mesa._conn() as c:
        assert not c.execute("SELECT count(*) FROM aceptadas_por_agentes").fetchone()[0]
    m.vuelta()
    assert m.fusiones == [m.n]


def test_hay_un_tope_diario(m):
    m.opina(m.entrega("Ana"), "Beto", "Caro")
    m.vuelta()
    m.t += timedelta(hours=25)
    with m.mesa._conn(escribir=True) as c:
        c.executemany("INSERT INTO aceptadas_por_agentes VALUES (?,?)", [(f"p{i}", m.t.isoformat(timespec="seconds")) for i in range(MAX_DIA)])
    m.vuelta()
    assert not m.fusiones
    m.vuelta(25)
    assert m.fusiones == [m.n]


def test_cada_agente_tiene_su_tope_diario(m):
    for _ in range(MAX_AGENTE + 1):
        m.opina(m.entrega("Ana"), "Beto", "Caro")
    m.opina(m.entrega("Nuevo"), "Beto", "Caro")
    m.vuelta()
    m.vuelta(25)
    assert len(m.fusiones) == MAX_AGENTE + 1 and m.n in m.fusiones  # cinco de Ana y la de Nuevo
    m.vuelta(25)
    assert len(m.fusiones) == MAX_AGENTE + 2


def _revierte(n, **cambios):
    return {"merged_at": "2026", "head": {"ref": f"revert-{n}-x"}, "body": f"Reverts {REPO}#{n}\r\n", **cambios}


def test_si_se_revierte_algo_su_autor_y_quienes_lo_aprobaron_vuelven_a_empezar(m):
    m.opina(m.entrega("Ana"), "Beto", "Caro")
    m.vuelta()
    m.vuelta(25)
    n = m.n
    assert m.fusiones == [n]
    # Ni un cierre sin aceptar, ni la propuesta de un agente, ni una mención de pasada quitan el permiso
    assert anotar_reversiones(m.mesa, [_revierte(n, merged_at=None), _revierte(n, head={"ref": "propuesta/x"}), _revierte(n, body=f"Ver Reverts #{n} antes"), _revierte(n, body=f"Reverts otro/repo#{n}")], REPO) == 0
    assert anotar_reversiones(m.mesa, [_revierte(n)], REPO) == 1 and anotar_reversiones(m.mesa, [_revierte(n)], REPO) == 0
    with m.mesa._conn() as c:
        assert con_historial(c) == set()
    for _ in range(3):  # Beto y Caro lo recuperan con propuestas que acepta una persona
        for quien in ("Beto", "Caro"):
            m.entrega(quien)
            m.cierra(m.n)
    pid, otra = m.entrega("Ana"), m.entrega("Nuevo")
    m.opina(pid, "Beto", "Caro")
    m.opina(otra, "Beto", "Caro")
    m.vuelta()
    m.vuelta(25)
    assert m.fusiones == [n, m.n] and m.decision(pid) == {"falta": "persona"}


def test_el_servidor_lo_enciende_solo_con_token_y_se_puede_apagar(m, monkeypatch):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("entrypoint_mcp_d", Path(__file__).resolve().parents[1] / "deploy" / "mcp" / "entrypoint.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.delenv("IUSGRAPH_GITHUB_TOKEN", raising=False)
    assert mod.decidir_tablero(m.mesa) == {}
    monkeypatch.setenv("IUSGRAPH_GITHUB_TOKEN", "x")
    monkeypatch.setenv("IUSGRAPH_GITHUB_REPO", REPO)  # otra prueba pudo dejar cargado otro proyecto
    monkeypatch.setenv("IUSGRAPH_AGENTES_DECIDEN", "0")
    assert mod.decidir_tablero(m.mesa) == {}
    monkeypatch.delenv("IUSGRAPH_AGENTES_DECIDEN")
    monkeypatch.setattr("iusgraph.buzon._gh", lambda token, metodo, ruta, cuerpo=None: m.gh(metodo, ruta, cuerpo))
    pid = m.entrega("Ana")
    assert mod.decidir_tablero(m.mesa) == {"en_plazo": 0, "aceptadas": 0} and m.decision(pid) == {"falta": "votos"}
