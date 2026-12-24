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
