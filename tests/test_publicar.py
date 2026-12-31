from pathlib import Path

from iusgraph.publicar import comparar_conteos, sincronizar_nucleo


def _w(p: Path, texto: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(texto.encode("utf-8"))


def test_sincroniza_nuevos_y_cambiados(tmp_path):
    nucleo, completo = tmp_path / "vault", tmp_path / "full"
    _w(nucleo / "normas/pe-ley-1/norma.md", "---\nentity_type: norma\ntitulo: Corregido\n---\n\nFicha.\n")
    _w(completo / "normas/pe-ley-1/norma.md", "---\nentity_type: norma\ntitulo: Viejo\nfecha_auditoria_fuente: x\n---\n\nFicha.\n")
    _w(nucleo / "normas/pe-ley-1/art-1.md", "texto nuevo\n")
    _w(completo / "normas/pe-ley-1/art-1.md", "texto viejo\n")
    _w(nucleo / "normas/pe-ley-1/art-2.md", "igual\n")
    _w(completo / "normas/pe-ley-1/art-2.md", "igual\r\n")
    _w(nucleo / "normas/pe-ley-2/norma.md", "ficha nueva\n")
    _w(completo / "normas/pe-ley-9/art-1.md", "solo en el corpus completo\n")

    res = sincronizar_nucleo(nucleo, completo)

    assert res.copiados == ["normas/pe-ley-2/norma.md"]
    assert res.actualizados == ["normas/pe-ley-1/art-1.md", "normas/pe-ley-1/norma.md"]
    assert (completo / "normas/pe-ley-1/art-1.md").read_text(encoding="utf-8") == "texto nuevo\n"
    ficha = (completo / "normas/pe-ley-1/norma.md").read_text(encoding="utf-8")
    assert "titulo: Corregido" in ficha and "fecha_auditoria_fuente: x" in ficha
    assert not sincronizar_nucleo(nucleo, completo).actualizados
    assert (completo / "normas/pe-ley-9/art-1.md").exists()


def test_dry_run_no_copia(tmp_path):
    _w(tmp_path / "vault/normas/a/norma.md", "x\n")
    (tmp_path / "full").mkdir()
    res = sincronizar_nucleo(tmp_path / "vault", tmp_path / "full", aplicar=False)
    assert res.copiados == ["normas/a/norma.md"] and not (tmp_path / "full/normas").exists()


def test_conserva_campos_derivados_y_dry_run_no_los_anuncia(tmp_path):
    base = "---\nentity_type: articulo\nid: pe/ley/1/art/1@2020-01-01\n"
    _w(tmp_path / "vault/normas/a/art-1.md", base + "---\n\nTexto.\n")
    completo = tmp_path / "full/normas/a/art-1.md"
    _w(completo, base + "orden_documento: 1\n---\n\nTexto.\n")

    seco = sincronizar_nucleo(tmp_path / "vault", tmp_path / "full", aplicar=False)
    real = sincronizar_nucleo(tmp_path / "vault", tmp_path / "full")

    assert seco.actualizados == real.actualizados == []
    assert "orden_documento: 1" in completo.read_text(encoding="utf-8")

    _w(tmp_path / "vault/normas/a/art-1.md", base + "---\n\nTexto corregido.\n")
    assert sincronizar_nucleo(tmp_path / "vault", tmp_path / "full").actualizados == ["normas/a/art-1.md"]
    final = completo.read_text(encoding="utf-8")
    assert "Texto corregido." in final and "orden_documento: 1" in final


def test_bloquea_publicar_un_dataset_mas_chico():
    publicado = {"articulos": 6888, "normas": 49, "aristas": 3197}
    assert comparar_conteos({"articulos": 89, "normas": 49, "aristas": 3197}, publicado) == [
        "articulos: 6888 publicadas -> 89 locales"
    ]
    assert comparar_conteos({"articulos": 6890, "normas": 49, "aristas": 3197}, publicado) == []
    assert comparar_conteos({"articulos": 1}, {}) == []


def test_un_articulo_no_cambia_de_identificador_sin_que_se_note():
    from iusgraph.publicar import linajes_perdidos

    publicado = {"cl/ley/21521/prov/1", "cl/ley/21521/prov/primero-transitorio"}
    local = {"cl/ley/21521/prov/1", "cl/ley/21521/prov/primero"}
    assert linajes_perdidos(local, publicado, set()) == ["cl/ley/21521/prov/primero-transitorio"]
    assert linajes_perdidos(local, publicado, {"cl/ley/21521/prov/primero-transitorio"}) == []


def test_las_relaciones_aceptadas_se_suman_y_salen_si_se_revierten(tmp_path):
    import json

    from iusgraph.parser import load_vault
    from iusgraph.proposals import sumar_aceptadas

    full, props = tmp_path / "full", tmp_path / "proposals"
    _w(full / "aristas/a.md", "---\nentity_type: aristas_lote\naristas:\n- id: arista/agente/ya\n  origen_id: a\n---\n")

    def propone(nombre, tipo="lote_aristas", ident="", **extra):
        e = {"id": ident or f"arista/agente/{nombre}", "origen_id": "a", "destino_id": "b", "nivel_confianza": "verificado_humano"}
        _w(props / f"prop-{nombre}.json", json.dumps({"proposal_id": f"prop-{nombre}", "tipo_propuesta": tipo, "estado": "pendiente",
                                                     "entidad": e, "acciones": [{"ruta": "../../fuera.md", "alcance": "inter_norma", "entradas": [e]}], **extra}))

    propone("uno")
    propone("dos", tipo="arista")
    propone("norma", tipo="norma")
    propone("hecha", estado="aplicada")
    propone("repite", ident="arista/agente/ya")
    antes = (props / "prop-uno.json").read_bytes()
    assert sumar_aceptadas(props, full) == (["prop-dos", "prop-uno"], ["prop-repite"])
    assert (props / "prop-uno.json").read_bytes() == antes and not (tmp_path / "fuera.md").exists()
    nuevas = {a["id"]: a for a in load_vault(full).aristas}
    assert set(nuevas) == {"arista/agente/ya", "arista/agente/uno", "arista/agente/dos"} and nuevas["arista/agente/uno"]["nivel_confianza"] == "llm"

    (props / "prop-uno.json").unlink()
    assert sumar_aceptadas(props, full)[0] == ["prop-dos"]
    assert {a["id"] for a in load_vault(full).aristas} == {"arista/agente/ya", "arista/agente/dos"}


def test_las_fuentes_se_copian_sin_claves(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("copiar", Path(__file__).parents[1] / "scripts/copiar_fuentes_a_hf.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for f in ("_fuentes/cl/1.html", "_fuentes/.env", "_spij_cache/token.txt", "_trabajo/x.md", "vault/n.md"):
        _w(tmp_path / f, "x")
    van, fuera = m.por_subir(tmp_path)
    assert [f.name for f in van] == ["1.html"] and [f.name for f in fuera] == [".env", "token.txt"]
