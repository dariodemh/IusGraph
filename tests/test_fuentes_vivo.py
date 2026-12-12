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
           b'fechaVersion="2023-08-17" derogado="no derogado"><Identificador><TiposNumeros><TipoNumero><Tipo>Decreto Ley</Tipo>'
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
    assert r["norma_id_sugerido"] == "cl/dl/211" and r["version_a"] == "2023-08-17"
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
