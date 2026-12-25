from iusgraph import fuentes_vivo as f
from iusgraph.consultas import sugerencia_spij


def test_archivo_senado():
    assert f.archivo_senado("ley", "1340", 2009) == "ley_1340_2009"
    assert f.archivo_senado("Ley", 115, 1994) == "ley_0115_1994"
    assert f.archivo_senado("decreto ley", "2153", 1992) == "decreto_2153_1992"
    assert f.archivo_senado("acto legislativo", 1, 2023) == "acto_legislativo_01_2023"
    assert f.archivo_senado(nombre="Constitución") == "constitucion_politica_1991"
    assert f.archivo_senado(nombre="código de comercio") == "codigo_comercio"


def test_norma_id_co():
    assert f._norma_id_co("ley_0115_1994") == "co/ley/115-1994"
    assert f._norma_id_co("constitucion_politica_1991") == "co/const/1991"
    assert f._norma_id_co("acto_legislativo_01_2023") == "co/acto-legislativo/1-2023"


def test_sin_rotulo_final():
    t = "Tres decisiones constituyen doctrina probable.\n\nREGIMEN SANCIONATORIO."
    assert f._sin_rotulo_final(t) == "Tres decisiones constituyen doctrina probable."
    assert f._sin_rotulo_final("Texto.\n\nPARÁGRAFO. El plazo será de diez días hábiles contados desde la notificación de la decisión.") .endswith("decisión.")


def test_fecha_actualizacion():
    html = "<p>&Uacute;ltima actualizaci&oacute;n: 30 de noviembre de 2026 - (Diario Oficial)</p>"
    assert f._fecha_actualizacion(html) == "2026-11-30"


def test_sugerencias_externas():
    s = sugerencia_spij("co/ley/964-2005")
    assert s["tool"] == "obtener_norma_externa"
    assert s["args"] == {"pais": "co", "tipo": "ley", "numero": "964", "anio": 2005}
    assert sugerencia_spij("co/const/1991")["args"]["nombre"] == "constitucion"
    assert "API-KEY" in sugerencia_spij("cl/dl/211")["nota"]
    assert f.obtener_norma_externa("cl")["disponible"] is False


def test_chile_sin_clave_y_parseo(monkeypatch):
    monkeypatch.delenv("IUSGRAPH_BCN_API_KEY", raising=False)
    assert f.obtener_norma_externa("cl", id_norma="236106")["disponible"] is False
    assert f._norma_id_cl("Decreto Ley", "211") == "cl/dl/211"
    assert f._norma_id_cl("Ley", "19496") == "cl/ley/19496"
    assert f._fecha_dmy("07-MAR-1997") == "1997-03-07"
    assert f._texto_bcn("    Esta ley regula\nlos procedimientos.\n\n  Inciso dos\nsigue.") == "Esta ley regula los procedimientos.\n\nInciso dos sigue."


def test_chile_xml(monkeypatch):
    xml = (b'<?xml version="1.0" encoding="UTF-8"?><Norma xmlns="http://www.leychile.cl/esquemas" normaId="1" '
           b'fechaVersion="2023-08-17" derogado="no derogado"><Identificador fechaPublicacion="1973-12-22"><TiposNumeros><TipoNumero><Tipo>Decreto Ley</Tipo>'
           b'<Numero>211</Numero></TipoNumero></TiposNumeros></Identificador><Metadatos><TituloNorma>T</TituloNorma></Metadatos>'
           b'<EstructurasFuncionales><EstructuraFuncional tipoParte="Art\xc3\xadculo" transitorio="no transitorio" derogado="no derogado" fechaVersion="2005-03-07" idParte="9">'
           b'<Texto>Art\xc3\xadculo \xc3\xbanico.- F\xc3\xadjase el texto</Texto><Metadatos><NombreParte>UNICO</NombreParte></Metadatos><EstructurasFuncionales>'
           b'<EstructuraFuncional tipoParte="Art\xc3\xadculo" transitorio="no transitorio" derogado="no derogado" fechaVersion="2023-08-17" idParte="10">'
           b'<Texto>    Art\xc3\xadculo 3\xc2\xba.- El que ejecute\no celebre.</Texto><Metadatos><NombreParte>3 </NombreParte></Metadatos></EstructuraFuncional>'
           b'<EstructuraFuncional tipoParte="Art\xc3\xadculo" transitorio="transitorio" derogado="derogado" fechaVersion="2010-01-01" idParte="11">'
           b'<Texto>Art\xc3\xadculo 1.- DEROGADO</Texto><Metadatos><NombreParte>1</NombreParte></Metadatos></EstructuraFuncional>'
           b'</EstructurasFuncionales></EstructuraFuncional></EstructurasFuncionales></Norma>')
    monkeypatch.setenv("IUSGRAPH_BCN_API_KEY", "x")
    monkeypatch.setattr(f, "_get_bcn", lambda params: xml)
    r = f.obtener_norma_externa("cl", id_norma="1")
    assert r["norma_id_sugerido"] == "cl/dl/211" and r["version_a"] == "2023-08-17" and r["fecha_publicacion"] == "1973-12-22"
    assert [(a["numero"], a["estado"]) for a in r["articulos"]] == [("3", "VIGENTE"), ("1 transitorio", "DEROGADO")]
    assert r["articulos"][0]["texto"] == "El que ejecute o celebre."
    assert r["articulos"][0]["articulo_id_sugerido"] == "cl/dl/211/art/3"


def test_chile_clave_por_parametro(monkeypatch):
    """La clave pasada en bcn_api_key se usa solo durante esa consulta y no se filtra a la siguiente."""
    import iusgraph.fuentes_vivo as f
    monkeypatch.delenv("IUSGRAPH_BCN_API_KEY", raising=False)
    vistas = []

    def falso_get(params):
        vistas.append(f._bcn_key())
        return b'<Normas total="0"></Normas>'

    monkeypatch.setattr(f, "_get_bcn", falso_get)
    r = f.buscar_norma_externa("cl", nombre="consumidor", bcn_api_key="  clave-usuario ")
    assert r["resultados"] == [] and vistas == ["clave-usuario"]
    assert f._bcn_key() == ""
    assert f.buscar_norma_externa("cl", nombre="consumidor", bcn_api_key=None)["disponible"] is False


def test_chile_usa_api_v1_con_parametro_secret(monkeypatch):
    """Las peticiones a BCN usan API v1 (/servicio/61/ y /servicio/7/) con query param `secret` y sin Authorization."""
    import urllib.request

    peticiones = []

    class _Resp:
        def __init__(self, body: bytes):
            self._body = body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return self._body

    def falso_urlopen(req, timeout=60):
        peticiones.append((req.full_url, dict(req.header_items())))
        if "/servicio/61/" in req.full_url:
            return _Resp(b'<Normas total="0"></Normas>')
        return _Resp(b"")

    monkeypatch.setattr(urllib.request, "urlopen", falso_urlopen)
    r1 = f.buscar_norma_externa("cl", tipo="ley", numero="19496", bcn_api_key="mi-clave+1")
    assert r1["resultados"] == []
    r2 = f.obtener_norma_externa("cl", id_norma="999999", fecha="2021-04-20", bcn_api_key="mi-clave+1")
    assert r2["encontrada"] is False

    url61, hdr61 = peticiones[0]
    assert url61.startswith("https://www.bcn.cl/leychile/api/v1/servicio/61/?")
    assert "cadena=ley+19496" in url61 and "secret=mi-clave%2B1" in url61
    assert "Authorization" not in hdr61

    url7, hdr7 = peticiones[1]
    assert url7.startswith("https://www.bcn.cl/leychile/api/v1/servicio/7/?")
    assert "idNorma=999999" in url7 and "idVersion=2021-04-20" in url7 and "secret=mi-clave%2B1" in url7
    assert "Authorization" not in hdr7


def test_chile_oculta_clave_en_error_de_red(monkeypatch):
    import urllib.error
    import urllib.request
    import pytest

    def fallo(req, timeout=60):
        raise urllib.error.URLError(f"fallo conectando a {req.full_url}")

    monkeypatch.setattr(urllib.request, "urlopen", fallo)
    with pytest.raises(f.FuenteNoDisponible) as exc:
        f.buscar_norma_externa("cl", nombre="consumidor", bcn_api_key="SECRETO_12345")
    assert "SECRETO_12345" not in str(exc.value)


_PAGINA_CO = """<p>&Uacute;ltima actualizaci&oacute;n: 15 de diciembre de 2026 - (Diario Oficial No. 53.711 - 3 de diciembre de 2026)</p>
<p class="centrado">LEY ESTATUTARIA 1266 DE 2008</p><p class="centrado">(diciembre 31)</p><p>Diario Oficial No. 47.219 de 31 de diciembre de 2008</p>
<p class="centrado">Por la cual se regula el h&aacute;beas data.</p>"""


def test_fecha_de_publicacion_es_la_de_la_ley_y_no_la_de_la_pagina():
    assert f._fecha_publicacion(_PAGINA_CO) == "2008-12-31"
    assert f._fecha_publicacion("Diario Oficial No. 43.673, de 21 de agosto de 1999") == "1999-08-21"
    # Lo que citan las notas de los artículos es de otras leyes
    assert f._fecha_publicacion("<p>ARTÍCULO 1o. OBJETO.</p> publicada en el Diario Oficial No. 51.842 de 29 de octubre de 2021") is None


def test_lo_que_trae_el_senado_rige_desde_que_se_publico_la_ley(tmp_path, monkeypatch):
    from iusgraph.conectores.oficiales import SenadoColombia
    from iusgraph.ingesta_externa import escribir_norma

    arts = [{"numero": n, "titulo": "Objeto", "estado": "VIGENTE", "modificado": m, "notas": ["Artículo modificado por la Ley 2157 de 2021."] if m else [], "texto": "Texto de la ley.", "slug": n.lower()}
            for n, m in (("1", False), ("13", True), ("19A", False))]
    monkeypatch.setattr(f, "_get", lambda url, timeout=25: (404, b"") if "_pr0" in url else (200, _PAGINA_CO.encode("cp1252")))
    monkeypatch.setattr(f, "segmentar_senado_co", lambda paginas: arts)
    n = next(iter(SenadoColombia().obtener(tipo="ley", numero=1266, anio=2008)))
    escribir_norma(tmp_path, n, materias=["materia/general"])
    carpeta = tmp_path / "normas" / "co-ley-1266-2008"
    ficha = (carpeta / "norma.md").read_text(encoding="utf-8")
    assert "vigente_desde: '2008-12-31'" in ficha and "nombre_corto: Ley estatutaria 1266 de 2008\n" in ficha and "LEY_ESTATUTARIA" in ficha
    # Del artículo modificado no se sabe desde cuándo rige su texto de hoy: no se le inventa la fecha de la ley
    assert sorted(x.name for x in carpeta.glob("art-*")) == ["art-1-2008-12-31.md", "art-13-2026-12-15.md", "art-19a-2008-12-31.md"]
    assert "Artículo 19A.- Objeto" in (carpeta / "art-19a-2008-12-31.md").read_text(encoding="utf-8")


def _norma_cl(idn, tipo, num, titulo, pub, version):
    return (f"<Norma><IdNorma>{idn}</IdNorma><TiposNumeros><TipoNumero><Descripcion>{tipo}</Descripcion><Numero>{num}</Numero></TipoNumero></TiposNumeros>"
            f"<TituloNorma>{titulo}</TituloNorma><FechaPublicacion>{pub}</FechaPublicacion><InicioDeVigencia>{version}</InicioDeVigencia><Url>https://www.leychile.cl/Navegar?idNorma={idn}</Url></Norma>")


def _leychile_con_refundido(monkeypatch):
    """La Ley 19.496 como la da LeyChile: «no derogado» y detenida en 2021, con el DFL que la refundió aparte."""
    vieja = _norma_cl(61438, "Ley", "19496", "ESTABLECE NORMAS SOBRE PROTECCION DE LOS DERECHOS DE LOS CONSUMIDORES", "07-MAR-1997", "2021-04-20")
    nueva = _norma_cl(1160403, "Decreto Con Fuerza De Ley", "3", "FIJA TEXTO REFUNDIDO, COORDINADO Y SISTEMATIZADO DE LA LEY N° 19.496, QUE ESTABLECE NORMAS", "31-MAY-2021", "2025-07-11")
    texto = ('<Norma xmlns="http://www.leychile.cl/esquemas" normaId="61438" fechaVersion="2021-04-20" derogado="no derogado"><Identificador fechaPublicacion="1997-03-07"><TiposNumeros><TipoNumero>'
             "<Tipo>Ley</Tipo><Numero>19496</Numero></TipoNumero></TiposNumeros></Identificador><Metadatos><TituloNorma>T</TituloNorma></Metadatos><EstructurasFuncionales>"
             '<EstructuraFuncional tipoParte="Artículo" transitorio="no transitorio" derogado="no derogado" fechaVersion="1997-03-07" idParte="9"><Texto>Artículo 1.- Uno.</Texto>'
             "<Metadatos><NombreParte>1</NombreParte></Metadatos></EstructuraFuncional></EstructurasFuncionales></Norma>").encode()
    monkeypatch.setenv("IUSGRAPH_BCN_API_KEY", "x")
    f.olvidar_respuestas()
    monkeypatch.setattr(f, "_get_bcn", lambda q: texto if "servicio/7/" in q else f"<Normas total='1'>{nueva if 'refundido' in q else vieja}</Normas>".encode())


def test_leychile_avisa_si_un_texto_refundido_reemplazo_la_ley(monkeypatch):
    import pytest

    from iusgraph.conectores import conector

    _leychile_con_refundido(monkeypatch)
    x = f.buscar_norma_externa("cl", tipo="ley", numero="19496")["resultados"][0]
    assert x["texto_refundido"]["norma_id_sugerido"] == "cl/dfl/3-2021" and "no es el texto vigente" in x["aviso"]
    r = f.obtener_norma_externa("cl", id_norma="61438")
    assert r["norma_reemplazada"] and r["articulos"][0]["estado"] == "SUSTITUIDO" and "id_norma=1160403" in r["aviso"]
    # Con una fecha se pide a propósito el texto de entonces: se entrega, y la norma queda como ya no vigente
    assert f.obtener_norma_externa("cl", id_norma="61438", fecha="2010-01-01")["articulos"][0]["estado"] == "VIGENTE"
    with pytest.raises(f.FuenteNoDisponible, match="texto refundido"):
        list(conector("bcn_cl").obtener(id_norma="61438"))
    assert next(iter(conector("bcn_cl").obtener(id_norma="61438", fecha="2010-01-01"))).derogada


def test_no_se_propone_una_ley_chilena_ya_refundida(monkeypatch, tmp_path):
    import sqlite3

    from iusgraph.herramientas import reemplazadas_por_refundido

    _leychile_con_refundido(monkeypatch)
    db = tmp_path / "b.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE normas (id TEXT, titulo TEXT, jurisdiccion TEXT)")
    c.commit()
    pedida = [{"pais": "cl", "norma_id": "cl/ley/19496"}]
    assert "id_norma=1160403" in reemplazadas_por_refundido(db, pedida)[0]  # lo dice LeyChile
    c.execute("INSERT INTO normas VALUES ('cl/dfl/3-2021', 'DFL Nº 3 (2021) — Fija texto refundido, coordinado y sistematizado de la Ley Nº 19.496', 'cl')")
    c.commit()
    c.close()
    assert "ya está en la base" in reemplazadas_por_refundido(db, pedida)[0]
    assert reemplazadas_por_refundido(db, [{"pais": "cl", "norma_id": "cl/ley/19496", "fecha": "2010-01-01"}]) == []


def test_que_titulos_refunden_una_ley():
    dfl = "FIJA EL TEXTO REFUNDIDO, COORDINADO Y SISTEMATIZADO DE LA LEY "
    assert f.refunde(dfl + "Nº 18.695, ORGANICA CONSTITUCIONAL DE MUNICIPALIDADES", "Ley", "18695")
    assert f.refunde(dfl + "DE TRÁNSITO", "Ley", "18290", "LEY DE TRANSITO") and not f.refunde(dfl + "DE TRÁNSITO", "Ley", "18290", "LEY DE BANCOS Y OTROS")
    assert f.refunde("FIJA EL TEXTO REFUNDIDO DEL DECRETO LEY Nº 211, DE 1973", "Decreto Ley", "211", anio="1973")
    assert not f.refunde("FIJA EL TEXTO REFUNDIDO DEL DECRETO LEY Nº 211, DE 1973", "Decreto Ley", "211", anio="1925")  # los decretos leyes repiten número
    assert not f.refunde("FIJA EL TEXTO REFUNDIDO DEL DECRETO LEY Nº 211, DE 1973", "Ley", "211")
    assert not f.refunde("MODIFICA EL DFL 3, QUE FIJA TEXTO REFUNDIDO DE LA LEY N° 19.496", "Ley", "19496")
    assert not f.refunde(dfl + "Nº20.370 CON LAS NORMAS NO DEROGADAS DEL DECRETO LEY Nº 1", "Decreto Ley", "1")
