#!/usr/bin/env python3
"""Construye `corpus_full/` (ignorado por Git) con los artículos COMPLETOS del SPIJ + núcleo curado de `vault/`,
valida integridad, compila a `dist/` (Parquet + SQLite FTS5) y deja listo para publicar en Hugging Face Hub.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iusgraph.compiler import compile_vault  # noqa: E402
from iusgraph.textos_modificatorios import integrar as integrar_reformas_anotadas
from iusgraph.consolidacion import Version, consolidar  # noqa: E402
from iusgraph.fuentes_externas import (  # noqa: E402
    descargar_url_oficial,
    segmentar_html_compilacion_co,
    segmentar_texto_plano,
)
from iusgraph.regenerar import ARCHIVOS, cargar, copias_recientes, regenerar  # noqa: E402
from iusgraph.models import normalizar_texto, separar_notas_editoriales  # noqa: E402
from iusgraph.spij_ingest import ARTICULO_RE, slugify  # noqa: E402
from iusgraph.validator import dice_derogado, validate_vault  # noqa: E402


def segmentar_todos_articulos_spij(texto_limpio: str) -> list[dict[str, str]]:
    """Segmenta todos los artículos de un texto SPIJ completo (incluso con índice inicial o DS aprobatorio + anexo)."""
    matches = list(ARTICULO_RE.finditer(texto_limpio))
    out: list[dict[str, str]] = []
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(texto_limpio)
        body = texto_limpio[start:end].strip()
        # Ignorar líneas de índice (tienen menos de 45 chars o solo encabezado sin cuerpo)
        if "\n" not in body and len(body) < 80:
            continue
        numero = re.sub(r"\s+", " ", m.group(1).strip())
        out.append(
            {
                "numero_articulo": numero,
                "slug_articulo": slugify(numero),
                "titulo_articulo": m.group(2).strip().rstrip(".-"),
                "contenido": body,
            }
        )
    return out

SPIJ_SERVER = Path(r"C:\Users\D\Documents\GitHub\spijmcp\src\server.js")
CACHE_DIR = ROOT / "corpus_full" / "_spij_cache"
CORPUS_DIR = ROOT / "corpus_full" / "vault"
AUDIT_DATE = date.today().isoformat()

# Normas peruanas cuyo texto completo se consolida determinísticamente desde SPIJ (ver iusgraph.consolidacion).
# Campos: folder, norma_id, spij_id, vigencia_original, materias, y opcionales:
#   marcador_cuerpo (inicio del cuerpo principal), marcador_fin (fin del texto articulado, p. ej. el primer ANEXO), cerrar_en (fecha de derogación de la norma: cierra versiones), no_derogados (artículos que la derogación dejó en vigor),
#   tuo_de (norma base que el TUO sistematiza), tuo_previo (folder del TUO anterior, para CONTINUA_EN).
FULL_PE_NORMS: list[dict] = [
    dict(folder="pe-const-1993", norma_id="pe/const/1993", spij="H682678", vig="1993-12-31", materias=["materia/constitucional", "materia/constitucional/regimen-economico"], marcador_fin=r"^DECLARACI[OÓ]N\s*$",
         # El capítulo XIV (descentralización) es el de la Ley 27680; el texto de 1993 no consta en la fuente
         vigencia_por_articulo={str(n): ("2002-03-08", "Capítulo XIV sustituido por la Ley N° 27680, publicada el 07-03-2002.", "Ley N° 27680") for n in range(188, 200)}),
    dict(folder="pe-ley-27444", norma_id="pe/ley/27444", spij="H805476", vig="2001-10-11", materias=["materia/administrativo", "materia/administrativo/procedimiento-sancionador"]),
    dict(folder="pe-ds-004-2019-jus", norma_id="pe/ds/004-2019-jus", spij="H1226958", vig="2019-01-26", materias=["materia/administrativo", "materia/administrativo/procedimiento-sancionador"], cerrar_en="2026-04-30", tuo_de="pe/ley/27444"),
    dict(folder="pe-ds-006-2026-jus", norma_id="pe/ds/006-2026-jus", spij="H1437910", vig="2026-05-01", materias=["materia/administrativo", "materia/administrativo/procedimiento-sancionador"], tuo_de="pe/ley/27444"),
    dict(folder="pe-dl-861", norma_id="pe/dl/861", spij="H772545", vig="1996-12-06", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia", "materia/administrativo/procedimiento-sancionador"],
         vigencia_por_articulo={"16-b": ("2013-06-27", "Artículo incorporado por el artículo 8 de la Ley 30050, publicada el 26-06-2013, según la nota de la fuente.", "Ley N° 30050"),
                                "dt-5": ("1996-10-23", "Vigésima Disposición Final: la Quinta Disposición Transitoria rige desde el día siguiente de la publicación (22-10-1996).")}),
    dict(folder="pe-ds-020-2023-ef", norma_id="pe/ds/020-2023-ef", spij="H1340226", vig="2023-02-11", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia"], tuo_de="pe/dl/861"),
    dict(folder="pe-ley-26702", norma_id="pe/ley/26702", spij="H773064", vig="1996-12-10", materias=["materia/financiero/sistema-financiero"]),
    dict(folder="pe-ley-29571", norma_id="pe/ley/29571", spij="H682697", vig="2010-10-02", materias=["materia/consumidor"],
         vigencia_por_articulo={
             **{n: ("2011-03-31", "Cuarta DCF: los artículos 36 y 37 rigen a los 180 días calendario de la entrada en vigencia del Código (02-10-2010).") for n in ("36", "37")},
             **{n: ("2010-12-01", "Cuarta DCF: el procedimiento sumarísimo rige a los 60 días calendario de la entrada en vigencia del Código (02-10-2010).") for n in ("124", "125", "126", "127")},
             "dcf-5": ("2010-09-03", "La propia disposición: rige desde el día siguiente de la publicación del Código (02-09-2010)."),
         }),
    dict(folder="pe-ley-28587", norma_id="pe/ley/28587", spij="H896572", vig="2005-08-20", materias=["materia/consumidor/financiero", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-ley-26887", norma_id="pe/ley/26887", spij="H777285", vig="1998-01-01", materias=["materia/societario"]),
    dict(folder="pe-ley-29733", norma_id="pe/ley/29733", spij="H1034642", vig="2013-05-08", materias=["materia/datos-personales"],
         vigencia_por_articulo={
             **{n: ("2011-07-04", "Duodécima DCF, numeral 1: rige desde el día siguiente de la publicación de la Ley (03-07-2011).")
                for n in ("13", "14", "15", "16", "17", "dcf-1", "dcf-2", "dcf-3", "dcf-4", "dcf-9", "dcf-10")},
             "32": ("2011-07-04", "Duodécima DCF: su primer párrafo rige desde el 04-07-2011; el resto, desde el 08-05-2013 (30 días hábiles después de publicado el reglamento, DS 003-2013-JUS)."),
         }),
    dict(folder="pe-ds-016-2024-jus", norma_id="pe/ds/016-2024-jus", spij="H1390746", vig="2025-03-30", materias=["materia/datos-personales"]),
    dict(folder="pe-res-sbs-789-2018", norma_id="pe/res-sbs/789-2018", spij="H1201862", vig="2018-03-15", materias=["materia/financiero/lavado-activos"], marcador_fin=r"^Artículo 2\s*\.\s*- Los sujetos obligados en el marco de la norma aprobada"),
    # --- v0.3.1: Código Civil, libre competencia y competencia desleal
    dict(folder="pe-dl-295", norma_id="pe/dl/295", spij="H682684", vig="1984-11-14", materias=["materia/civil"], marcador_cuerpo=r"^T[IÍ]TULO PRELIMINAR\s*$", marcador_fin=r"^Art\.$"),
    dict(folder="pe-dl-1034", norma_id="pe/dl/1034", spij="H967427", vig="2008-07-25", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"]),
    dict(folder="pe-ds-030-2019-pcm", norma_id="pe/ds/030-2019-pcm", spij="H1228943", vig="2019-02-20", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"], cerrar_en="2024-10-12", tuo_de="pe/dl/1034",
         reformas_anunciadas=[
             ("39", "2023-06-08", "Ley N° 31775", [
                 ("diez (10) días hábiles contados desde su expedición.", "diez (10) días hábiles contados desde su expedición.\n\n"
                  '39.4. El Instituto Nacional de Defensa de la Competencia y de la Protección de la Propiedad Intelectual (Indecopi) y el Organismo Supervisor de Inversión Privada en Telecomunicaciones (Osiptel) en el plazo máximo de 5 días hábiles contados a partir de la emisión de la resolución firme sobre la existencia de un acuerdo o práctica anticompetitiva sujeto a una prohibición absoluta establecida en el Decreto Legislativo 1034, Decreto Legislativo que aprueba la Ley de Represión de Conductas Anticompetitivas, o norma que lo sustituya, pone en conocimiento del Ministerio Público, bajo responsabilidad institucional, dicha resolución así como la calidad de la identidad del delator.'),
             ], "El 39.4 es el párrafo 36.4 que la Ley 31775 (art. 2), publicada el 07-06-2023, incorporó al Decreto Legislativo 1034; el SPIJ lo anota en este TUO sin copiarlo."),
         ]),
    dict(folder="pe-ds-111-2024-pcm", norma_id="pe/ds/111-2024-pcm", spij="H1388506", vig="2024-10-13", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"], tuo_de="pe/dl/1034", tuo_previo="pe-ds-030-2019-pcm",
         # El SPIJ avisa de estas reformas en el TUO, pero solo copia el texto nuevo en el Decreto Legislativo 1034
         reformas_anunciadas=[
             ("30", "2026-02-13", "Decreto Legislativo N° 1728", [
                 (" Los costos de aquellos que sean ordenados por la autoridad podrán ser distribuidos entre el imputado y quien haya presentado la denuncia de parte, de ser el caso, al finalizar el procedimiento y dependiendo de su resultado.", ""),
             ], "Texto del numeral 28.4 del Decreto Legislativo 1034, que aquí es el 30.4, según el Decreto Legislativo 1728 (art. 3), publicado el 12-02-2026; el SPIJ lo anota en este TUO sin copiarlo."),
         ]),
    dict(folder="pe-dl-1044", norma_id="pe/dl/1044", spij="H967537", vig="2008-07-27", materias=["materia/competencia-desleal"]),
    dict(folder="pe-dl-1075", norma_id="pe/dl/1075", spij="H967717", vig="2009-02-01", materias=["materia/propiedad-intelectual", "materia/propiedad-intelectual/propiedad-industrial"]),
    # --- v0.3.3: piloto de agentes (encabezados y fundamentos verificados contra el SPIJ; ver corpus_full/_piloto_swarm)
    dict(folder="pe-ds-011-2011-pcm", norma_id="pe/ds/011-2011-pcm", spij="H1025769", vig="2011-02-20", materias=["materia/consumidor"]),
    dict(folder="pe-res-sbs-3274-2017", norma_id="pe/res-sbs/3274-2017", spij="H1187362", vig="2017-11-01", materias=["materia/consumidor/financiero", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-dl-1033", norma_id="pe/dl/1033", spij="H967426", vig="2008-08-24", materias=["materia/administrativo", "materia/libre-competencia", "materia/competencia-desleal", "materia/consumidor", "materia/propiedad-intelectual"],
         vigencia_por_articulo={n: ("2008-06-26", "Tercera Disposición Final: rige desde el día siguiente de la publicación (25-06-2008).") for n in ("dc-1", "dt-2", "dt-3")}),
    dict(folder="pe-ley-31112", norma_id="pe/ley/31112", spij="H1274329", vig="2021-06-14", materias=["materia/libre-competencia", "materia/libre-competencia/control-concentraciones"]),
    dict(folder="pe-ds-039-2021-pcm", norma_id="pe/ds/039-2021-pcm", spij="H1277995", vig="2021-06-14", materias=["materia/libre-competencia", "materia/libre-competencia/control-concentraciones"]),
    dict(folder="pe-ley-27693", norma_id="pe/ley/27693", spij="H824112", vig="2002-04-13", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-dl-1106", norma_id="pe/dl/1106", spij="H1053470", vig="2012-04-20", materias=["materia/financiero/lavado-activos"],
         vigencia_por_articulo={"dcm-4": ("2012-06-18", "Disposición de vigencia: la Cuarta DCM rige a los 60 días naturales de la publicación (19-04-2012).")}),
    dict(folder="pe-ley-30424", norma_id="pe/ley/30424", spij="H1151488", vig="2018-01-01", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-ds-002-2019-jus", norma_id="pe/ds/002-2019-jus", spij="H1225712", vig="2019-01-10", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-dl-822", norma_id="pe/dl/822", spij="H770838", vig="1996-05-24", materias=["materia/propiedad-intelectual"]),
    # --- v0.4.1: Títulos Valores, Registro de Sociedades (SUNARP) y Sistema Concursal (Ley 27809)
    dict(folder="pe-ley-27287", norma_id="pe/ley/27287", spij="H792056", vig="2000-10-17", materias=["materia/financiero/titulos-valores", "materia/financiero/sistema-financiero", "materia/consumidor/financiero"]),
    dict(folder="pe-res-sunarp-200-2001-sunarp-sn", norma_id="pe/res-sunarp/200-2001-sunarp-sn", spij="H811096", vig="2001-09-01", materias=["materia/societario"], marcador_cuerpo=r"^T[IÍ]TULO PRELIMINAR\s*$",
         vigencia_por_version={
             (n, "272-2026"): ("2027-01-01", "Res. 00272-2026-SUNARP/SN, artículo 4: regirá cuando la SUNARP implemente las funcionalidades informáticas; aún no hay fecha y no será antes del 01-01-2027.", True)
             for n in ("35", "35-a", "122")
         }),
    dict(folder="pe-ley-27809", norma_id="pe/ley/27809", spij="H830198", vig="2002-10-07", materias=["materia/concursal", "materia/societario"], marcador_cuerpo=r"^T[IÍ]TULO PRELIMINAR\s*$"),
    # --- v0.4.2: Fintech/Pagos, Mercado de Valores, Títulos Valores/Garantías e INDECOPI
    dict(folder="pe-ley-29440", norma_id="pe/ley/29440", spij="H997896", vig="2009-11-20", materias=["materia/financiero/sistemas-de-pago", "materia/mercado-valores", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0024-2022-bcrp", norma_id="pe/circular-bcrp/0024-2022-bcrp", spij="H1327503", vig="2022-10-08", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"],
         reformas_anunciadas=[
             ("2", "2026-09-13", "Circular N° 0017-2026-BCRP", [
                 ("Identificador debidamente validado que permite vincular el número de Cuenta de Fondos de los Usuarios con el número de celular, el Documento Nacional de Identidad (DNI), el Registro Único de Contribuyentes (RUC), entre otros.",
                  "Identificador debidamente validado que se vincula al número de Cuenta de Fondos de los Usuarios. Puede ser el número de celular, el Documento Nacional de Identidad (DNI), u otros identificadores aprobados por el Banco Central."),
             ], "Definición de «Alias» del artículo 2 de la Circular 0017-2026-BCRP, que la sustituyó aquí (Sexta Disposición Final), vigente a los 60 días de su publicación, el 15-07-2026."),
             *[(n, "2026-04-01", "Circular N° 0022-2025-BCRP", cambios, "Cambio de nombres dispuesto por la Quinta Disposición Final de la Circular 0022-2025-BCRP, vigente desde el 01-04-2026.") for n, cambios in (
                 ("14", [("Subgerencia de Sistemas de Pagos e Infraestructuras Financieras", "Subgerencia de Estrategia y Desarrollo de los Pagos Digitales Minoristas"),
                         ("Departamento de Análisis de Infraestructuras Financieras", "Departamento de Innovación y Promoción de Pagos Digitales")]),
                 ("15", [("Subgerencia de Sistemas de Pagos e Infraestructuras Financieras", "Subgerencia de Estrategia y Desarrollo de los Pagos Digitales Minoristas")]),
             )],
         ]),
    dict(folder="pe-ley-29985", norma_id="pe/ley/29985", spij="H1071370", vig="2013-01-18", materias=["materia/fintech", "materia/financiero/sistemas-de-pago", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-ds-090-2013-ef", norma_id="pe/ds/090-2013-ef", spij="H1078551", vig="2013-05-15", materias=["materia/fintech", "materia/financiero/sistemas-de-pago"]),
    dict(folder="pe-res-sbs-6283-2013", norma_id="pe/res-sbs/6283-2013", spij="H1088458", vig="2013-10-22", materias=["materia/fintech", "materia/financiero/sistemas-de-pago", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-du-013-2020", norma_id="pe/du/013-2020", spij="H1253513", vig="2020-01-24", materias=["materia/fintech", "materia/fintech/crowdfunding", "materia/mercado-valores", "materia/financiero/titulos-valores"],
         vigencia_por_articulo={
             **{str(n): ("2020-11-23", "Primera DCF: el Título I rige a los diez meses de la publicación (23-01-2020).") for n in range(4, 11)},
             **{str(n): ("2020-04-22", "Primera DCF: el Título IV rige a los noventa días de la publicación (23-01-2020).") for n in range(15, 38)},
             **{f"dcf-{n}": ("2020-11-23", "Primera DCF: rige con el Título I (factura y recibo por honorarios), del que depende.") for n in range(3, 10)},
             **{f"dcf-{n}": ("2020-04-22", "Primera DCF: rige con el Título IV (financiamiento participativo), del que depende.") for n in range(10, 16)},
             **{n: ("2020-04-22", "Primera DCF: rige con el Título IV (financiamiento participativo), del que depende.") for n in ("dct-1", "dcm-2", "dcm-3", "dcm-4")},
             "dcm-1": ("2020-11-23", "Primera DCF: rige con el Título I (factura y recibo por honorarios), del que depende."),
             **{n: ("2020-11-23", "Primera DCF: entra en vigencia «condicionada a la vigencia de las disposiciones contenidas en los Títulos I y IV». Rige desde el 22-04-2020 si depende del Título IV, o desde el 23-11-2020 si depende del Título I.", None, True) for n in ("dcm-5", "dcm-6")},
         }),
    dict(folder="pe-res-smv-045-2021-smv-02", norma_id="pe/res-smv/045-2021-smv-02", spij="H1282605", vig="2021-05-21", materias=["materia/fintech", "materia/fintech/crowdfunding", "materia/mercado-valores"], marcador_cuerpo=r"^TITULO I\s*$"),
    dict(folder="pe-res-sbs-2429-2021", norma_id="pe/res-sbs/2429-2021", spij="H1290117", vig="2022-02-01", materias=["materia/fintech", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-res-sbs-6523-2013", norma_id="pe/res-sbs/6523-2013", spij="H1089323", vig="2014-04-01", materias=["materia/financiero/sistemas-de-pago", "materia/consumidor/financiero", "materia/financiero/sistema-financiero"],
         vigencia_por_version={
             **{(n, "5570-2019"): ("2019-11-29", "Res. SBS 5570-2019, artículo décimo segundo: los cambios a los artículos 6, 9 y 14 rigen desde el día siguiente de su publicación (28-11-2019).", False) for n in ("6", "9", "14")},
             **{(n, "5570-2019"): ("2021-07-01", "Res. SBS 5570-2019, artículo décimo segundo, según la Res. SBS 1536-2020: los cambios a los artículos 15 y 18 rigen desde el 1 de julio de 2021.", False) for n in ("15", "18")},
         }),
    dict(folder="pe-dl-862", norma_id="pe/dl/862", spij="H772546", vig="1996-12-26", materias=["materia/mercado-valores"]),
    dict(folder="pe-res-smv-005-2014-smv-01", norma_id="pe/res-smv/005-2014-smv-01", spij="H1098297", vig="2014-07-01", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia"],
         vigencia_por_articulo={"dct-2": ("2014-03-21", "Artículo 4 de la resolución: rige desde el día siguiente de su publicación (20-03-2014).")}),
    dict(folder="pe-ley-30050", norma_id="pe/ley/30050", spij="H1081359", vig="2013-06-27", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia"],
         vigencia_por_articulo={
             "13": ("2013-07-01", "Primera DCF: rige desde el primer día del mes siguiente a la publicación (26-06-2013)."),
             **{n: ("2014-01-01", "Primera DCF: rige desde el 1 de enero de 2014.") for n in ("11", "12")},
         }),
    dict(folder="pe-ley-29623", norma_id="pe/ley/29623", spij="H1020961", vig="2011-06-05", materias=["materia/financiero/titulos-valores", "materia/fintech"]),
    dict(folder="pe-ds-208-2015-ef", norma_id="pe/ds/208-2015-ef", spij="H1133209", vig="2015-07-27", materias=["materia/financiero/titulos-valores", "materia/fintech"], marcador_fin=r"^[“\"]?\s*ANEXO$"),
    dict(folder="pe-dl-1400", norma_id="pe/dl/1400", spij="H1215889", vig="2025-03-03", materias=["materia/financiero/titulos-valores", "materia/civil"]),
    dict(folder="pe-dl-1256", norma_id="pe/dl/1256", spij="H1169388", vig="2016-12-09", materias=["materia/libre-competencia/barreras-burocraticas", "materia/libre-competencia", "materia/administrativo"]),
    dict(folder="pe-dl-807", norma_id="pe/dl/807", spij="H770734", vig="1996-04-19", materias=["materia/administrativo", "materia/libre-competencia", "materia/consumidor", "materia/competencia-desleal", "materia/propiedad-intelectual"]),
    # --- v0.4.3: Criptoactivos/PSAV, UIF, Pasarelas de Pagos/Aceptación/Tarjetas/QR/SNP, BaaS y Ciberseguridad (Perú)
    dict(folder="pe-ds-006-2023-jus", norma_id="pe/ds/006-2023-jus", spij="H1355049", vig="2023-07-28", materias=["materia/fintech/criptoactivos", "materia/fintech", "materia/financiero/lavado-activos"]),
    dict(folder="pe-res-sbs-02648-2024", norma_id="pe/res-sbs/02648-2024", spij="H1381946", vig="2024-08-02", materias=["materia/fintech/criptoactivos", "materia/fintech", "materia/financiero/lavado-activos"],
         vigencia_por_articulo={n: ("2029-01-01", "Capítulo VIII (Regla de Viaje): la Res. SBS 01917-2026 prorrogó su entrada en vigencia hasta el 1 de enero de 2029.") for n in ("24", "25")}),
    dict(folder="pe-ley-29038", norma_id="pe/ley/29038", spij="H944396", vig="2007-06-13", materias=["materia/financiero/lavado-activos", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-ds-020-2017-jus", norma_id="pe/ds/020-2017-jus", spij="H1190832", vig="2017-10-07", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-circular-bcrp-0026-2026-bcrp", norma_id="pe/circular-bcrp/0026-2026-bcrp", spij="H1453766", vig="2027-01-01", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0022-2025-bcrp", norma_id="pe/circular-bcrp/0022-2025-bcrp", spij="H1424013", vig="2026-04-01", materias=["materia/financiero/sistemas-de-pago", "materia/fintech", "materia/mercado-valores"],
         reformas_anunciadas=[("2", "2026-11-07", "Circular N° 0028-2026-BCRP", [
             ("la Billetera Digital escanea la información del código presentado por el Comercio, para que el Consumidor ordene el pago.",
              "la Billetera Digital lee la información del código presentado por el Beneficiario para que el Ordenante instruya el pago."),
         ], "Definición de «Billetera Digital» del artículo 2 de la Circular 0028-2026-BCRP, que la sustituyó aquí (Cuarta Disposición Final y Transitoria), publicada el 06-11-2026.")]),
    dict(folder="pe-circular-bcrp-0027-2022-bcrp", norma_id="pe/circular-bcrp/0027-2022-bcrp", spij="H1330231", vig="2023-01-01", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0028-2026-bcrp", norma_id="pe/circular-bcrp/0028-2026-bcrp", spij="H1456814", vig="2026-11-07", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0009-2024-bcrp", norma_id="pe/circular-bcrp/0009-2024-bcrp", spij="H1372843", vig="2024-03-27", marcador_fin=r"^EDUARDO TORRES LLOSA", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"],
         vigencia_por_articulo={"9-a": ("2026-03-01", "El propio artículo: «entrará en vigor el 1 de marzo de 2026».", "Circular N° 0005-2025-BCRP")}),
    dict(folder="pe-res-sbs-01747-2026", norma_id="pe/res-sbs/01747-2026", spij="H1444747", vig="2026-12-30", materias=["materia/fintech", "materia/financiero/sistema-financiero", "materia/financiero/sistemas-de-pago"]),
    dict(folder="pe-res-sbs-504-2021", norma_id="pe/res-sbs/504-2021", spij="H1277430", vig="2021-07-01", materias=["materia/fintech", "materia/financiero/sistema-financiero", "materia/financiero/sistemas-de-pago", "materia/datos-personales"], marcador_fin=r"^Artículo Segundo\.- Modificar el Reglamento de Auditoría Interna"),
    # --- v0.4.4: Cooperativas (COOPAC), autorización SBS/SMV y fondos de inversión (solicitudes PRs #75-#76)
    dict(folder="pe-ds-001-2026-produce", norma_id="pe/ds/001-2026-produce", spij="H1429143", vig="2026-01-25", materias=["materia/financiero/sistema-financiero"]),
    dict(folder="pe-res-sbs-211-2021", norma_id="pe/res-sbs/211-2021", spij="H1275511", vig="2021-02-01", materias=["materia/financiero/sistema-financiero"], marcador_fin=r"^Artículo Segundo\.- Sustituir los artículos 6"),
    dict(folder="pe-res-sbs-0480-2019", norma_id="pe/res-sbs/0480-2019", spij="H1228100", vig="2019-02-08", materias=["materia/financiero/sistema-financiero"], marcador_fin=r"^ANEXO 1$"),
    dict(folder="pe-res-sbs-4977-2018", norma_id="pe/res-sbs/4977-2018", spij="H1223849", vig="2019-01-01", materias=["materia/financiero/sistema-financiero"]),
    dict(folder="pe-res-smv-029-2014-smv-01", norma_id="pe/res-smv/029-2014-smv-01", spij="H1117744", vig="2015-01-01", materias=["materia/mercado-valores", "materia/financiero/sistema-financiero"], marcador_fin=r"^ANEXO A$"),
    dict(folder="pe-res-smv-107-2010", norma_id="pe/res-smv/107-2010", spij="H1018854", vig="2010-11-02", materias=["materia/mercado-valores", "materia/mercado-valores/integracion-mila"], marcador_cuerpo=r"^Título I\s*$", marcador_fin=r"^Artículo 2\.- Modificar el Reglamento del Registro"),
    dict(folder="pe-res-smv-039-2016-smv-01", norma_id="pe/res-smv/039-2016-smv-01", spij="H1169920", vig="2017-01-01", materias=["materia/mercado-valores", "materia/financiero/sistema-financiero"], marcador_fin=r"^ANEXO A$"),
    dict(folder="pe-ds-008-2025-jus", norma_id="pe/ds/008-2025-jus", spij="H1404332", vig="2025-05-14", materias=["materia/financiero/lavado-activos", "materia/mercado-valores", "materia/financiero/sistema-financiero"]),
    # --- v0.4.5: Beneficiario Final, Delito de Terrorismo (LA/FT) y modificatorias citadas de LMV y Libre Competencia
    dict(folder="pe-dl-1372", norma_id="pe/dl/1372", spij="H1212958", vig="2018-08-03", materias=["materia/financiero/lavado-activos", "materia/societario"]),
    dict(folder="pe-dley-25475", norma_id="pe/dley/25475", spij="H754495", vig="1992-05-07", materias=["materia/financiero/lavado-activos"],
         reformas_anunciadas=[("20", "2003-01-05", "Sentencia del Tribunal Constitucional, Expediente 010-2002-AI/TC", [
             (", con a islamiento celular continuo durante el primer año de su detención y, luego  con trabajo", ", con trabajo"),
             (" En ningún caso, y bajo responsabilidad del Director del establecimiento, los sentenciados podrán compartir sus celdas unipersonales, régimen disciplinario que estará vigente hasta su excarcelación.", "")],
             "El Tribunal Constitucional declaró inconstitucionales las frases «con aislamiento celular continuo durante el primer año de su detención y luego» y «En ningún caso, y bajo responsabilidad del Director del "
             "establecimiento, los sentenciados podrán compartir sus celdas unipersonales, régimen disciplinario que estará vigente hasta su excarcelación» (Expediente 010-2002-AI/TC, publicado el 4 de enero de 2003).")]),
    dict(folder="pe-ley-27649", norma_id="pe/ley/27649", spij="H820168", vig="2002-03-24", materias=["materia/mercado-valores"]),
    dict(folder="pe-dl-1061", norma_id="pe/dl/1061", spij="H967703", vig="2008-06-29", materias=["materia/mercado-valores"]),
    dict(folder="pe-dl-1205", norma_id="pe/dl/1205", spij="H1136860", vig="2015-09-24", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"]),
    # --- v0.9.2: Inteligencia Artificial, Transformación Digital, LOPE, Producción Legislativa y Barreras Burocráticas (PR #77)
    dict(folder="pe-ley-31814", norma_id="pe/ley/31814", spij="H1353263", vig="2023-07-06", materias=["materia/administrativo", "materia/transformacion-digital"]),
    dict(
        folder="pe-ds-115-2025-pcm",
        norma_id="pe/ds/115-2025-pcm",
        spij="H1415608",
        vig="2026-01-20",
        materias=["materia/administrativo", "materia/transformacion-digital"],
        vigencia_por_articulo={
            "dcf-1": ("2025-09-10", "Única DCF del DS 115-2025-PCM: entra en vigencia al día siguiente de su publicación (09-09-2025)."),
            "dcf-2": ("2025-09-10", "Única DCF del DS 115-2025-PCM: entra en vigencia al día siguiente de su publicación (09-09-2025)."),
            "dcf-4": ("2025-09-10", "Única DCF del DS 115-2025-PCM: entra en vigencia al día siguiente de su publicación (09-09-2025)."),
            "dcf-5": ("2025-09-10", "Única DCF del DS 115-2025-PCM: entra en vigencia al día siguiente de su publicación (09-09-2025)."),
        },
    ),
    dict(folder="pe-du-006-2020", norma_id="pe/du/006-2020", spij="H1252587", vig="2020-01-10", materias=["materia/administrativo", "materia/transformacion-digital"]),
    dict(folder="pe-ds-157-2021-pcm", norma_id="pe/ds/157-2021-pcm", spij="H1292991", vig="2021-09-26", materias=["materia/administrativo", "materia/transformacion-digital"]),
    dict(folder="pe-ley-29158", norma_id="pe/ley/29158", spij="H955918", vig="2007-12-21", materias=["materia/administrativo", "materia/constitucional"]),
    dict(folder="pe-ds-007-2022-jus", norma_id="pe/ds/007-2022-jus", spij="H1327260", vig="2022-10-07", materias=["materia/administrativo", "materia/constitucional"]),
    dict(folder="pe-ley-32587", norma_id="pe/ley/32587", spij="H1438510", vig="2026-05-09", materias=["materia/libre-competencia/barreras-burocraticas", "materia/libre-competencia", "materia/administrativo", "materia/competencia-desleal"]),
    # --- Normas que otras ya citan: municipalidades, INDECOPI, cooperativas (TUO anterior) y tributación municipal
    dict(folder="pe-ley-27972", norma_id="pe/ley/27972", spij="H845702", vig="2003-05-28", materias=["materia/administrativo"]),
    # DL 1033 (en vigor el 24-08-2008) derogó el Decreto Ley salvo los artículos 26 y 26BIS, que van como fichas en vault/
    dict(folder="pe-dley-25868", norma_id="pe/dley/25868", spij="H756799", vig="1992-11-25", cerrar_en="2008-08-23", no_derogados=["26", "26-bis"],
         materias=["materia/administrativo", "materia/libre-competencia", "materia/competencia-desleal", "materia/consumidor", "materia/propiedad-intelectual"]),
    # D.S. 001-2026-PRODUCE derogó este TUO salvo el numeral 3 del artículo 12 y el artículo 73, que van como fichas en vault/
    dict(folder="pe-ds-074-90-tr", norma_id="pe/ds/074-90-tr", spij="H749424", vig="1991-01-08", cerrar_en="2026-01-24", no_derogados=["12", "73"],
         materias=["materia/financiero/sistema-financiero", "materia/societario"], tuo_de="pe/dl/85",
         vigencia_por_articulo={str(n): ("1991-01-08", "El decreto (publicado el 07-01-1991) no fija desde cuándo rige. Se registra el día siguiente; "
                                "la Constitución de 1979, vigente entonces, preveía para las leyes el decimosexto día.", None, True) for n in range(1, 136)},
         # Solo las que cambian una parte del artículo: las que lo cambian entero las toma el lector de la propia ley
         reformas_anunciadas=[
             ("5", "2025-01-01", "Ley N° 32221", [
                 ('2.5 Estar integrada por un número variable de socios y tener capital variable e ilimitado, no menores a los mínimos que, de acuerdo con su tipo o grado, le corresponda según el Reglamento.',
                  '2.5. Estar integrada por un número variable de socios, sin necesidad de tener un capital mínimo, salvo que así lo exija la presente Ley, la ley especial o el estatuto de la cooperativa o central. El capital de la cooperativa, cuando no resulte exigible el capital mínimo y todo monto por encima de este, cuando resulte exigible, será variable e ilimitado.'),
             ], 'Ley 32221, publicada el 31-12-2024, sin cláusula de vigencia: rige desde el día siguiente. Modifica el Decreto Legislativo 85; el SPIJ la anota en este TUO sin integrarla.'),
             ("11", "2025-01-01", "Ley N° 32221", [
                 ('1. La constitución de la organización cooperativa será acordada por la asamblea general de fundación, en la cual se aprobará su estatuto, se suscribirá su capital inicial, si se tratare de cooperativa primaria o de central cooperativa, y se elegirá a los miembros de sus órganos directivos;',
                  '1.- La constitución de la organización cooperativa será acordada por la asamblea general de fundación, en la cual se aprobará su estatuto, se suscribirá su capital inicial de acuerdo con la Ley, la ley especial o el estatuto, y se elegirá a los miembros de sus órganos directivos;'),
             ], 'Ley 32221, publicada el 31-12-2024, sin cláusula de vigencia: rige desde el día siguiente. Modifica el Decreto Legislativo 85; el SPIJ la anota en este TUO sin integrarla.'),
             ("26", "2025-01-01", "Ley N° 32221", [
                 ('La asamblea o junta general es la autoridad suprema de la organización cooperativa. Sus acuerdos obligan a todos los socios presentes y ausentes, siempre que se hubieren tomado en conformidad con esta Ley y el estatuto.',
                  '26.1. La asamblea o junta general es la autoridad suprema de la organización cooperativa. Sus acuerdos obligan a todos los socios presentes y ausentes, siempre que se hubieren tomado en conformidad con esta Ley y el estatuto.\n\n26.2. Tanto las asambleas como las juntas generales podrán realizarse de forma presencial, no presencial y semipresencial, mediante la utilización de medios electrónicos, tecnológicos, telemáticos u otros de similar naturaleza, que permitan y garanticen la participación, el ejercicio de los derechos de voz y/o voto de los socios y el correcto y normal desarrollo de estas, salvo que exista una prohibición legal o estatutaria para hacerlo.\n\n26.3. Es posible la utilización de medios electrónicos, tecnológicos, telemáticos u otros de similar naturaleza, para la convocatoria a la asamblea o junta general, en tanto estos medios permitan la obtención de la constancia de recepción por parte de los socios.\n\n26.4. Las actas de las sesiones no presenciales y semipresenciales de la asamblea o junta general deben ser firmadas por escrito o digitalmente por los socios.\n\nLas disposiciones establecidas en este artículo serán de aplicación para las sesiones de distintos tipos que realicen los órganos señalados en el presente capítulo.'),
             ], 'Ley 32221, publicada el 31-12-2024, sin cláusula de vigencia: rige desde el día siguiente. Modifica el Decreto Legislativo 85; el SPIJ la anota en este TUO sin integrarla.'),
             ("33", "2025-01-01", "Ley N° 32221", [
                 ('7. Los miembros de los consejos y de los comités son respectiva y solidariamente responsables por las decisiones de estos órganos;',
                  '7.- Los miembros de los consejos y de los comités son respectiva y solidariamente responsables por las decisiones de estos órganos. El plazo para que la cooperativa ejerza la acción de responsabilidad en contra de aquellos que pudieran ser responsables, caduca a los dos años de la configuración de alguno de los supuestos de responsabilidad establecidos por la ley; sin embargo, este plazo no se aplica a los supuestos de responsabilidad penal en los que incurran, siendo de aplicación a estos casos los plazos establecidos en las normas correspondientes.'),
             ], 'Ley 32221, publicada el 31-12-2024, sin cláusula de vigencia: rige desde el día siguiente. Modifica el Decreto Legislativo 85; el SPIJ la anota en este TUO sin integrarla.'),
             ("36", "2025-01-01", "Ley N° 32221", [
                 ('9. El incumplimiento de la ley y las normas internas.',
                  '9. El incumplimiento de la ley y las normas internas.\n\nEl plazo para el ejercicio por parte de la cooperativa de la acción de responsabilidad en contra del gerente caduca a los dos años de la configuración de alguno de los supuestos de responsabilidad establecidos por ley. El plazo antes señalado no aplica para los supuestos de responsabilidad penal en los que incurra el gerente, cuyo plazo se rige por su respectiva ley.'),
             ], 'Ley 32221, publicada el 31-12-2024, sin cláusula de vigencia: rige desde el día siguiente. Modifica el Decreto Legislativo 85; el SPIJ la anota en este TUO sin integrarla.'),
             ("42", "2025-01-01", "Ley N° 32221", [
                 ('2.4 Finalmente, los excedentes para los socios, en proporción a las operaciones que hubieran efectuado con la cooperativa, si ésta fuere de usuarios, o a su participación en el trabajo común, cuando se trate de cooperativa de trabajadores.',
                  '2.4. No menos del cinco por ciento para actividades exclusivas de Educación Cooperativa, cuya aplicación requiere la aprobación del plan anual de actividades del Comité de Educación y deberá ser informada anualmente en Asamblea General, bajo responsabilidad del Consejo de Administración y del Comité de Educación.\n\n2.5. Finalmente, los excedentes para los socios, en proporción a las operaciones que hubieren efectuado con la cooperativa, si esta fuere de usuarios, o a su participación en el trabajo común, cuando se trate de cooperativa de trabajadores.'),
             ], 'Ley 32221, publicada el 31-12-2024, sin cláusula de vigencia: rige desde el día siguiente. Modifica el Decreto Legislativo 85; el SPIJ la anota en este TUO sin integrarla.'),
         ]),
    # TUO de Tributación Municipal (DL 776). El SPIJ anota las reformas de 2025 y 2026 sin integrarlas y copia al final su texto
    # («TEXTO MODIFICATORIO»), después de las concordancias: ahí se corta y el texto nuevo se toma de cada ley reformadora
    dict(folder="pe-ds-156-2004-ef", norma_id="pe/ds/156-2004-ef", spij="H878702", vig="2004-11-16", materias=["materia/tributario", "materia/administrativo"], tuo_de="pe/dl/776",
         marcador_fin=r"^CONCORDANCIAS AL DECRETO SUPREMO",
         reformas_anunciadas=[
             ("19", "2027-01-01", "Ley N° 32701", [
                 ('Lo dispuesto en los párrafos precedentes es de aplicación a la persona adulta mayor no pensionista propietaria de un sólo predio, a nombre propio o de la sociedad conyugal, que esté destinado a vivienda de los mismos, y cuyos ingresos brutos no excedan de una UIT mensual.',
                  'Lo dispuesto en los párrafos primero, segundo y tercero es de aplicación a la persona adulta mayor no pensionista y a la persona con discapacidad severa propietarias de un solo predio, a nombre propio o de la sociedad conyugal, que esté destinado a vivienda de las mismas, y cuyos ingresos brutos mensuales no excedan de una UIT. En el caso de la persona con discapacidad severa, esta debe contar con el certificado correspondiente emitido conforme a la normativa de la materia.'),
             ], 'Ley 32701, publicada el 04-07-2026: entra en vigor el 1 de enero de 2027 y se extiende por un máximo de tres años. El SPIJ la anota en este TUO sin integrarla.'),
             ("81", "2027-01-01", "Ley N° 32707", [
                 ('Créase un Impuesto a las Embarcaciones de Recreo, de periodicidad anual, que grava al propietario o poseedor de las embarcaciones de recreo y similares, obligadas a registrarse en las capitanías de Puerto que se determine por Decreto Supremo.',
                  'El impuesto a las embarcaciones náuticas es de periodicidad anual, y grava al propietario o poseedor de embarcaciones que tienen propulsión a motor o vela, incluidas las motos náuticas, y que no están exceptuadas de la inscripción de la matrícula, de acuerdo con lo establecido en el artículo 599 del Reglamento del Decreto Legislativo 1147, que regula el fortalecimiento de las Fuerzas Armadas en las competencias de la Autoridad Marítima Nacional - Dirección General de Capitanías y Guardacostas, aprobado por el Decreto Supremo 015-2014-DE.'),
             ], 'Ley 32707, artículo 29: «A partir del 1 de enero de 2027, el impuesto anual a las embarcaciones náuticas se aplica conforme a lo dispuesto en los artículos 81, 82 y 85 del Decreto Legislativo 776, Ley de Tributación Municipal, modificados por la presente ley».'),
             ("82", "2027-01-01", "Ley N° 32707", [
                 ('La tasa del Impuesto es de 5% sobre el valor original de adquisición, importación o ingreso al patrimonio, el que en ningún caso será menor a los valores referenciales que anualmente publica el Ministerio de Economía y Finanzas, el cual considerará un valor de ajuste por antigüedad.',
                  'A partir del 1 de enero de 2027, el impuesto anual a las embarcaciones náuticas se aplica conforme a las siguientes disposiciones:\n\na) Tasa del impuesto: El impuesto grava al propietario o poseedor de embarcaciones náuticas inscritas en el Registro Nacional de Matrícula de Naves y Artefactos Navales, y es equivalente al 3% del valor original de adquisición, importación o incorporación al patrimonio.\n\nb) Determinación del valor: El valor se determina según el monto consignado en el comprobante de pago, la declaración aduanera o el contrato de compraventa, incluyendo impuestos y demás gravámenes aplicables. En ningún caso podrá ser inferior a los valores referenciales anuales publicados por el Ministerio de Economía y Finanzas.\n\nc) Ajuste por antigüedad: Para la determinación de la base imponible, se aplica una depreciación del 10% anual sobre el valor original, por cada año transcurrido desde la inscripción de la nave.\n\nd) Duración del impuesto: El impuesto es exigible únicamente por un período de seis años, contados desde la inscripción de la embarcación en el registro correspondiente. Transcurrido dicho plazo, la embarcación deja de estar sujeta al impuesto.\n\ne) Conversión de moneda: En caso de adquisiciones en moneda extranjera, el valor se convierte a moneda nacional aplicando el tipo de cambio promedio ponderado de venta publicado por la Superintendencia de Banca, Seguros y Administradoras Privadas de Fondos de Pensiones, correspondiente al último día del mes de adquisición.\n\nf) Remates y adjudicaciones: En los casos de adquisición por remate público o adjudicación en pago, se toma como base imponible el monto pagado o adjudicado, incluyendo los tributos correspondientes.'),
             ], 'Ley 32707, artículo 29: «A partir del 1 de enero de 2027, el impuesto anual a las embarcaciones náuticas se aplica conforme a lo dispuesto en los artículos 81, 82 y 85 del Decreto Legislativo 776, Ley de Tributación Municipal, modificados por la presente ley».'),
             ("85", "2027-01-01", "Ley N° 32707", [
                 ('No están afectas al impuesto las embarcaciones de recreo de personas jurídicas, que no formen parte de su activo fijo.',
                  'No están afectas al impuesto las embarcaciones náuticas a vela con una eslora menor a ocho metros ni las embarcaciones náuticas de propiedad de personas jurídicas, siempre que no formen parte de su activo fijo.'),
             ], 'Ley 32707, artículo 29: «A partir del 1 de enero de 2027, el impuesto anual a las embarcaciones náuticas se aplica conforme a lo dispuesto en los artículos 81, 82 y 85 del Decreto Legislativo 776, Ley de Tributación Municipal, modificados por la presente ley».'),
             ("88", "2026-01-01", "Ley N° 32515", [
                 ('Los índices de Distribución del Fondo serán determinados anualmente por el Ministerio de Economía y Finanzas mediante Resolución Ministerial.\n\nLos recursos mensuales que perciban las municipalidades por concepto del Fondo de Compensación Municipal no podrán ser inferiores al monto equivalente a ocho (8) Unidades Impositivas Tributarias (UIT) vigentes a la fecha de aprobación de la Ley de Presupuesto del Sector Público de cada año.',
                  'Los índices de distribución del fondo serán determinados anualmente por el Ministerio de Economía y Finanzas mediante resolución ministerial. Los recursos mensuales que perciban las municipalidades por concepto del Fondo de Compensación Municipal no podrán ser inferiores al monto equivalente a quince unidades impositivas tributarias (15 UIT) vigentes a la fecha de aprobación de la ley de presupuesto del sector público de cada año.'),
             ], 'Ley 32515 (Octava DCM), publicada el 04-12-2025, en vigor desde el 1 de enero de 2026. El SPIJ la anota en este TUO sin integrarla.'),
         ],
         ),
    # --- v1.6: códigos y leyes de uso diario
    dict(folder="pe-dl-635", norma_id="pe/dl/635", spij="H682692", spij_partes=["H1373649"], vig="1991-04-09", materias=["materia/penal"]),
    dict(folder="pe-dl-957", norma_id="pe/dl/957", spij="H682695", vig="2006-07-01", materias=["materia/penal", "materia/procesal"],
         nota_vigencia="Fecha en que el Código empezó a regir en el primer distrito judicial (Primera Disposición Final, según la Ley 28671: «El día 1 de julio de 2006 se pondrá en vigencia este Código en el Distrito Judicial designado»). En los demás distritos empezó después, según un calendario oficial.",
         vigencia_por_articulo={str(n): ("2006-02-01", "Primera Disposición Final, numeral 4: «el día 1 de febrero de 2006 entrarán en vigencia en todo el país los artículos 468-471 y el Libro Sétimo».", "Ley N° 28671") for n in (*range(468, 472), *range(508, 567))}),
    dict(folder="pe-rm-010-93-jus", norma_id="pe/rm/010-93-jus", spij="H682685", vig="1993-07-28", materias=["materia/civil", "materia/procesal"],
         vigencia_por_articulo={str(n): ("1999-05-21", "Subcapítulo 4 (Expropiación) «vigente de conformidad con la Única Disposición Modificatoria de la Ley Nº 27117, publicada el 20 mayo 1999». El texto anterior no se muestra aquí.", "Ley N° 27117") for n in range(519, 533)}),
    dict(folder="pe-ds-133-2013-ef", norma_id="pe/ds/133-2013-ef", spij="H682696", notas_al_pie=True, vig="2013-06-23",
         ya_inconstitucionales={"dt-17": "El TUO la transcribe, pero ya estaba sin efecto: «Única Disposición Transitoria de la Ley Nº 28647 […] Declarada inconstitucional por el Resolutivo 01 del Expediente Nº 0002-2006-PI-TC, publicado el 12 de agosto de 2007»."}, materias=["materia/tributario"]),
    dict(folder="pe-ley-31307", norma_id="pe/ley/31307", spij="H1288461", vig="2021-07-24", materias=["materia/constitucional", "materia/procesal"]),
    dict(folder="pe-ds-003-97-tr", norma_id="pe/ds/003-97-tr", spij="H774215", vig="1997-03-28", materias=["materia/laboral"]),
    dict(folder="pe-ley-29783", norma_id="pe/ley/29783", spij="H1038071", vig="2011-08-21", materias=["materia/laboral"]),
    dict(folder="pe-ley-29497", norma_id="pe/ley/29497", spij="H1001319", vig="2010-07-15", materias=["materia/laboral", "materia/procesal"],
         nota_vigencia="Novena Disposición Complementaria: «entra en vigencia a los seis (6) meses de publicada». Se aplica de forma progresiva, en los distritos judiciales que disponga el Consejo Ejecutivo del Poder Judicial.",
         vigencia_por_articulo={f"dt-{n}": ("2010-01-16", "Novena Disposición Complementaria: las Disposiciones Transitorias «entran en vigencia al día siguiente de su publicación».") for n in range(1, 10)}),
    dict(folder="pe-ley-27337", norma_id="pe/ley/27337", spij="H682689", vig="2000-08-08", materias=["materia/civil"]),
    dict(folder="pe-ley-32069", norma_id="pe/ley/32069", spij="H1379381", vig="2025-04-22", materias=["materia/administrativo", "materia/contratacion-publica"],
         nota_vigencia="Vigésima Novena Disposición Complementaria Final: «entra en vigor a los noventa días calendario contados a partir del día siguiente a la publicación de su reglamento», que salió el 22-01-2025.",
         vigencia_por_articulo={s: ("2024-06-25", "Vigésima Novena Disposición Complementaria Final: rige desde el día siguiente de la publicación de la Ley (24-06-2024).") for s in ("dcf-13", "dcf-16", "dcf-19", "dcf-28", "dcm-u", "dcm-1")}),
    dict(folder="pe-dl-1071", norma_id="pe/dl/1071", spij="H967713", vig="2008-09-01", materias=["materia/civil", "materia/arbitraje"],
         nota_vigencia="Tercera Disposición Final: «entrará en vigencia el 1 de setiembre de 2008, salvo lo dispuesto en la Segunda Disposición Final, la que entrará en vigencia al día siguiente de la publicación».",
         vigencia_por_articulo={"df-2": ("2008-06-29", "Tercera Disposición Final: la Segunda «entrará en vigencia al día siguiente de la publicación de la presente norma» (28-06-2008).")}),
    dict(folder="pe-ds-017-93-jus", norma_id="pe/ds/017-93-jus", spij="H759647", sumilla_previa=True, vig="1993-06-03", materias=["materia/procesal"],
         nota_vigencia="Artículo 2 del Decreto Supremo 017-93-JUS: «entrará en vigencia al día siguiente de su publicación». El decreto salió el 02-06-1993 y este texto, que es su anexo, el 20-07-1993."),
    dict(folder="pe-ds-001-97-tr", norma_id="pe/ds/001-97-tr", spij="H773977", vig="1997-03-02", materias=["materia/laboral"]),
    dict(folder="pe-dl-713", norma_id="pe/dl/713", spij="H752413", vig="1991-12-08", materias=["materia/laboral"]),
    dict(folder="pe-ds-007-2002-tr", norma_id="pe/ds/007-2002-tr", spij="H828329", vig="2002-07-05", materias=["materia/laboral"]),
    dict(folder="pe-ley-27735", norma_id="pe/ley/27735", spij="H826385", vig="2002-05-29", materias=["materia/laboral"]),
    dict(folder="pe-ds-004-2020-mimp", norma_id="pe/ds/004-2020-mimp", spij="H1265883", vig="2020-09-07", materias=["materia/civil", "materia/penal"]),
    dict(folder="pe-dl-1049", norma_id="pe/dl/1049", spij="H967542", vig="2008-06-27", materias=["materia/civil"]),
    dict(folder="pe-ds-011-2019-jus", norma_id="pe/ds/011-2019-jus", spij="H1234787", vig="2019-05-05", materias=["materia/administrativo", "materia/procesal"]),
    dict(folder="pe-ley-28611", norma_id="pe/ley/28611", spij="H901891", vig="2005-10-16", materias=["materia/administrativo", "materia/ambiental"]),
    dict(folder="pe-ley-26872", norma_id="pe/ley/26872", spij="H776930", vig="1998-01-12", materias=["materia/civil", "materia/procesal"]),
    dict(folder="pe-ds-021-2019-jus", norma_id="pe/ds/021-2019-jus", spij="H1250134", vig="2019-12-12", materias=["materia/administrativo"]),
    dict(folder="pe-ds-010-2003-tr", norma_id="pe/ds/010-2003-tr", spij="H852062", vig="2003-10-06", materias=["materia/laboral"]),
    # --- v1.6, segunda tanda
    dict(folder="pe-ds-179-2004-ef", norma_id="pe/ds/179-2004-ef", spij="H880428", vig="2004-12-09",
         ya_inconstitucionales={"dft-30": "El TUO solo la menciona: ya estaba sin efecto. «De conformidad con la Sentencia del Tribunal Constitucional recaída en el Expediente Nº 033-2004-AI/TC, publicada el 13 de noviembre de 2004, dicha Disposición Transitoria y Final ha sido declarada inconstitucional»."}, notas_al_pie="2004-12-08", materias=["materia/tributario"]),
    dict(folder="pe-ds-055-99-ef", norma_id="pe/ds/055-99-ef", spij="H784217", vig="1999-04-16", notas_al_pie="1999-04-15", marcador_fin=r"^AP[EÉ]NDICE I\b",  # las listas de partidas arancelarias de los Apéndices no se transcriben
         materias=["materia/tributario"],
         texto_sustituido=[("33", "2017-09-01", 'Las operaciones consideradas como exportación de servicios son las contenidas en el Apéndice V, el cual podrá ser modificado mediante decreto supremo refrendado por el Ministro de Economía y Finanzas. Tales servicios se consideran exportados cuando cumplan concurrentemente con los siguientes requisitos:\na) Se presten a título oneroso, lo que debe demostrarse con el comprobante de pago que corresponda, emitido de acuerdo con el reglamento de la materia y anotado en el Registro de Ventas e Ingresos.\n\nb) El exportador sea una persona domiciliada en el país.\n\nc) El usuario o beneficiario del servicio sea una persona no domiciliada en el país.\n\nd) El uso, explotación o el aprovechamiento de los servicios por parte del no domiciliado tengan lugar en el extranjero.\n\n',
                            "Ley 30641, artículo 2: sustituye el quinto párrafo, que tenía estos literales")],
         vigencia_por_version={("17", "32387"): ("2026-01-01", "La rebaja llega por etapas. Ley 32387, Cuarta Disposición Complementaria Final: los aspectos cuantitativos «rigen progresivamente de acuerdo al incremento a que se hace referencia en el artículo 2». "
                                                 "Ese artículo sube el impuesto de promoción municipal «de forma gradual a partir del 1 de enero de 2026»: «0.5 % en el año fiscal 2026», y otro tanto en 2027, 2028 y 2029. El 14 % es la tasa a la que se llega al final.", True)}),
    dict(folder="pe-ds-054-97-ef", norma_id="pe/ds/054-97-ef", spij="H774723", vig="1997-05-15", materias=["materia/laboral", "materia/financiero"]),
    dict(folder="pe-dl-276", norma_id="pe/dl/276", spij="H730389", vig="1984-03-25", materias=["materia/laboral", "materia/administrativo"]),
    dict(folder="pe-dl-1057", norma_id="pe/dl/1057", spij="H967699", vig="2008-06-29", materias=["materia/laboral", "materia/administrativo"]),
    dict(folder="pe-ley-27942", norma_id="pe/ley/27942", spij="H841372", vig="2003-02-28", materias=["materia/laboral"]),
    dict(folder="pe-ley-29973", norma_id="pe/ley/29973", spij="H1069864", vig="2012-12-25", materias=["materia/civil", "materia/laboral"]),
    dict(folder="pe-ley-26842", norma_id="pe/ley/26842", spij="H775516", vig="1998-01-16", materias=["materia/administrativo"],
         nota_vigencia="Sexta Disposición Complementaria: «entrará en vigencia a los ciento ochenta (180) días calendario de su publicación, con excepción de los Capítulos III y V del Título Segundo». La Ley se publicó el 20-07-1997.",
         vigencia_por_articulo={str(n): ("1997-07-21", "Sexta Disposición Complementaria: los Capítulos III y V del Título Segundo «rigen desde el día siguiente a la publicación de esta Ley» (20-07-1997).") for n in (*range(49, 76), *range(88, 96))}),
    dict(folder="pe-ley-29245", norma_id="pe/ley/29245", spij="H967354", vig="2008-06-25", materias=["materia/laboral"]),
    dict(folder="pe-dl-1192", norma_id="pe/dl/1192", spij="H1134883", vig="2015-08-24", materias=["materia/administrativo", "materia/civil"],
         texto_sustituido=[("dcf-3", "2020-01-09", 'El Sujeto Activo, a fin de obtener la liberación del inmueble, en el marco de los procesos regulados en los títulos III, IV y VI, previa disponibilidad presupuestal respectiva, podrá reconocer las mejoras encontradas en el inmueble y reconocer los gastos de traslado a los ocupantes o poseedores que no cumplan con los requisitos establecidos en los artículos 6 y 7 del presente Decreto Legislativo.\nPara que procedan los pagos anteriores, el Sujeto Activo publicará un aviso por dos veces con intervalos de tres días calendario en el diario oficial El Peruano y en un diario de circulación nacional con la siguiente información:\n\ni. Nombre del Sujeto Activo y su domicilio legal.\n\nii. La ubicación exacta del inmueble objeto de mejoras, incluyendo su partida registral, de ser el caso.\n\niii. Nombre del poseedor u ocupante del bien inmueble.\n\niv. El plazo que tendrán aquellos que tengan legítimo interés para cuestionar el reconocimiento de las mejoras a favor del poseedor u ocupante del bien inmueble, que es de diez días hábiles contados a partir de la última publicación.\n\nSi dentro del plazo anterior no existieran oposiciones al reconocimiento de las mejoras, se procederá al pago de las mismas al poseedor u ocupante.\n\nEn caso se presenten uno o más terceros interesados fuera del plazo previsto, éstos podrán iniciar las acciones legales correspondientes únicamente contra el ocupante o poseedor al cual el Sujeto Activo pague el valor de las mejoras.\n\n',
                            "la reforma de 2020 reescribió la disposición desde su primer párrafo")]),
    dict(folder="pe-ley-30077", norma_id="pe/ley/30077", spij="H1084545", vig="2014-07-01", materias=["materia/penal", "materia/procesal"],
         nota_vigencia="Primera Disposición Complementaria Final, según la Ley 30133: «entra en vigencia el 1 de julio de 2014»."),
    dict(folder="pe-ley-28976", norma_id="pe/ley/28976", spij="H937062", vig="2007-08-04", materias=["materia/administrativo"],
         nota_vigencia="Disposición final: «entrará en vigencia a los ciento ochenta (180) días calendario, contados a partir del día siguiente de su publicación», que fue el 05-02-2007."),
    dict(folder="pe-ley-27181", norma_id="pe/ley/27181", spij="H786969", vig="1999-10-09", materias=["materia/administrativo"]),
    dict(folder="pe-dl-757", norma_id="pe/dl/757", spij="H752515", vig="1991-12-13", materias=["materia/administrativo", "materia/constitucional/regimen-economico"],
         nota_vigencia="Decreto Supremo 040-92-PCM, artículo 1: «a partir del 13-12-91, fecha en que entró en vigencia el presente Decreto Legislativo»."),
    dict(folder="pe-dl-662", norma_id="pe/dl/662", spij="H751653", vig="1991-10-02", materias=["materia/administrativo", "materia/constitucional/regimen-economico"],
         nota_vigencia="Artículo 32: «entrará en vigencia a los treinta días siguientes a su publicación», que fue el 02-09-1991, «excepto el Título II».",
         vigencia_por_articulo={str(n): ("1992-01-01", "Artículo 18: «El presente Título entrará en vigencia a partir del 01 de enero de 1992».") for n in range(10, 19)}),
    dict(folder="pe-dley-19990", norma_id="pe/dley/19990", spij="H713949", vig="1973-05-01", materias=["materia/laboral"],
         nota_vigencia="Primera Disposición Transitoria: «El Sistema Nacional de Pensiones entrará en vigencia a partir del primero de mayo de mil novecientos setentitrés»."),
    dict(folder="pe-ley-26790", norma_id="pe/ley/26790", spij="H774770", vig="1997-05-18", materias=["materia/laboral"]),
    dict(folder="pe-ley-29277", norma_id="pe/ley/29277", spij="H975680", vig="2009-05-06", materias=["materia/procesal", "materia/administrativo"],
         nota_vigencia="Disposición final: «entra en vigencia en un plazo de ciento ochenta (180) días contados desde su publicación», que fue el 07-11-2008.",
         vigencia_por_articulo={str(n): ("2009-06-22", "Ley 29354, artículo único: «Desde el artículo 87 hasta el artículo 96 de la Ley Nº 29277, Ley de la Carrera Judicial, entran en vigor a los cuarenta y cinco (45) días de la vigencia de la presente Ley», que se publicó el 07-05-2009 y rigió desde el día siguiente.", "Ley N° 29354") for n in range(87, 97)}),
    dict(folder="pe-ds-019-2019-vivienda", norma_id="pe/ds/019-2019-vivienda", spij="H1239327", vig="2019-07-11", materias=["materia/administrativo"]),
    dict(folder="pe-ds-006-2017-vivienda", norma_id="pe/ds/006-2017-vivienda", spij="H1175245", vig="2017-03-01", materias=["materia/administrativo"]),
    dict(folder="pe-ds-014-92-em", norma_id="pe/ds/014-92-em", spij="H754834", vig="1992-06-05", materias=["materia/minero"]),
    dict(folder="pe-ds-018-2008-jus", norma_id="pe/ds/018-2008-jus", spij="H977102", vig="2008-12-07", materias=["materia/administrativo", "materia/procesal"]),
    dict(folder="pe-ley-27815", norma_id="pe/ley/27815", spij="H830514", vig="2002-08-14", materias=["materia/administrativo"]),
    dict(folder="pe-ley-29824", norma_id="pe/ley/29824", spij="H1046519", vig="2012-04-03", marcador_fin=r"^ANEXO DE DEFINICIONES", materias=["materia/procesal"],
         nota_vigencia="Disposición final: «entra en vigencia a los tres (3) meses de su publicación», que fue el 03-01-2012."),
    dict(folder="pe-ley-26662", norma_id="pe/ley/26662", spij="H772236", vig="1996-11-21", materias=["materia/civil", "materia/procesal"],
         nota_vigencia="Tercera Disposición: «entrará en vigencia a los sesenta días siguientes a su publicación», que fue el 22-09-1996."),
    dict(folder="pe-ley-27157", norma_id="pe/ley/27157", spij="H785818", vig="1999-07-21", materias=["materia/civil"]),
    dict(folder="pe-ley-30057", norma_id="pe/ley/30057", spij="H1081863", vig="2014-06-14", materias=["materia/laboral", "materia/administrativo"],
         nota_vigencia="Novena Disposición Complementaria Final, literal c): entra en vigencia «al día siguiente de la publicación de los tres (3) reglamentos» (13-06-2014).",
         vigencia_por_articulo={
             **{s: ("2013-07-05", "Novena Disposición Complementaria Final, literales a) y b): rige desde el día siguiente de la publicación de la Ley (04-07-2013).") for s in ("iii", "4", "5", "6", "7", *map(str, range(40, 46)), "dcf-3", "dcf-9", "dcm-2", "dct-6")},
             **{str(n): ("2014-09-14", "Novena Disposición Complementaria Final, literal a): se aplica «una vez que entren en vigencia las normas reglamentarias». El reglamento (DS 040-2014-PCM, publicado el 13-06-2014) dice que este título «entra en vigencia a los tres (3) meses de publicado».") for n in range(85, 99)},
             **{n: ("2014-06-14", "Novena Disposición Complementaria Final, literal a): este artículo se aplica en cada entidad «una vez que se emita la resolución de inicio del proceso de implementación».") for n in ("17", "18")}}),
    dict(folder="pe-ds-009-2025-ef", norma_id="pe/ds/009-2025-ef", spij="H1394934", vig="2025-04-22", materias=["materia/administrativo", "materia/contratacion-publica"]),
    dict(folder="pe-ley-28806", norma_id="pe/ley/28806", spij="H921718", vig="2006-10-17", materias=["materia/laboral", "materia/administrativo"], fin_indice=r"^\s*TÍTULO I\s*$",
         nota_vigencia="Novena Disposición Final y Transitoria: «entrará en vigor a los sesenta (60) días hábiles siguientes de la fecha de su publicación», que fue el 22-07-2006. La fecha sale de contar los días hábiles sin el 28 de julio ni el 30 de agosto; la prensa de esos días anunció el 18 de octubre.",
         vigencia_por_articulo={"dft-5": ("2006-07-23", "Novena Disposición Final y Transitoria: la Quinta rige desde el día siguiente de la publicación (22-07-2006).")}),
    dict(folder="pe-dl-1053", norma_id="pe/dl/1053", spij="H967619", vig="2009-03-17", materias=["materia/tributario", "materia/administrativo"],
         nota_vigencia="Primera Disposición Complementaria Final: rige «a partir de la vigencia de su Reglamento». El artículo 2 del DS 010-2009-EF, publicado el 16-01-2009, la fija «a los sesenta (60) días calendario contados a partir del día siguiente de su publicación»; los capítulos sobre ingreso, salida y otros regímenes que ese artículo enumera empezaron entre el 22 de febrero y el 26 de abril de 2010, según la aduana.",
         vigencia_por_articulo={"31": ("2008-06-28", "Primera Disposición Complementaria Final: el artículo 31 rige desde el día siguiente de la publicación (27-06-2008), salvo su literal d)."),
                                "46": ("2009-03-17", "La ley tuvo a la vez dos artículos 46. El otro, «Administradores o concesionarios de los puertos, aeropuertos o terminales terrestres internacionales», estaba en el Capítulo IX que incorporó el Decreto Legislativo 1235, y no se transcribe aquí.")}),
    dict(folder="pe-ds-015-2020-vivienda", norma_id="pe/ds/015-2020-vivienda", spij="H1269183", vig="2020-10-27",
         sigue_a=("pe/dl/1192", {"6": "6", "7": "7", "11": "11", "15": "15", "16": "16", "45": "45@2026-02-12", "dcf-3": "dcf-3", "dcf-14": "dcf-15", "dcf-15": "dcf-16", "dcf-21": "dcf-22", "dcf-22": "dcf-23"}), materias=["materia/administrativo", "materia/civil"], tuo_de="pe/dl/1192"),
    dict(folder="pe-ds-163-2020-pcm", norma_id="pe/ds/163-2020-pcm", spij="H1267673", vig="2020-10-04", sigue_a=("pe/ley/28976", {"2": "2", "9": "9"}), materias=["materia/administrativo"], tuo_de="pe/ley/28976"),
    dict(folder="pe-ley-28008", norma_id="pe/ley/28008", spij="H846919", vig="2003-08-28", materias=["materia/penal", "materia/tributario"],
         nota_vigencia="Cuarta Disposición Final: rige desde el día siguiente de la publicación de su Reglamento, que fue el 27-08-2003 (DS 121-2003-EF).",
         vigencia_por_articulo={"df-1": ("2003-06-20", "Cuarta Disposición Final: la Primera no espera al Reglamento y rige desde el día siguiente de la publicación de la Ley (19-06-2003).")}),
    # --- Laboral, ambiental, digital y patrimonio cultural
    dict(folder="pe-ley-31572", norma_id="pe/ley/31572", spij="H1324583", vig="2022-09-12", materias=["materia/laboral"]),
    dict(folder="pe-ley-30709", norma_id="pe/ley/30709", spij="H1196832", vig="2017-12-28", materias=["materia/laboral"]),
    dict(folder="pe-ley-31110", norma_id="pe/ley/31110", spij="H1273686", vig="2021-01-01", materias=["materia/laboral", "materia/tributario"]),
    dict(folder="pe-dl-688", norma_id="pe/dl/688", spij="H752355", vig="1991-12-05", materias=["materia/laboral"]),
    dict(folder="pe-dl-892", norma_id="pe/dl/892", spij="H772779", vig="1997-01-01", materias=["materia/laboral"]),
    dict(folder="pe-ley-28296", norma_id="pe/ley/28296", spij="H870717", vig="2004-07-23", materias=["materia/administrativo"]),
    dict(folder="pe-dl-1278", norma_id="pe/dl/1278", spij="H1170361", vig="2017-12-22", materias=["materia/ambiental"],
         vigencia_por_articulo={n: ("2016-12-24", "La Tercera Disposición Final la exceptúa de esperar al reglamento, sin decir desde cuándo rige. Se usa el día siguiente de la publicación (23-12-2016).", None, True)
                                for n in ("dcf-5", "dcf-6", "dcf-7", "dct-4", "dcm-1", "dcm-2")}),
    # Sin marcador, la fe de erratas del final, que repite un «Artículo 1», parece el inicio de la ley
    dict(folder="pe-ley-27446", norma_id="pe/ley/27446", spij="H806054", vig="2001-04-24", materias=["materia/ambiental"], marcador_cuerpo=r"^\s*LEY DEL SISTEMA NACIONAL DE EVALUACI[OÓ]N DEL IMPACTO AMBIENTAL\s*$"),
    dict(folder="pe-ley-29338", norma_id="pe/ley/29338", spij="H984116", vig="2009-04-01", materias=["materia/ambiental", "materia/administrativo"]),
    dict(folder="pe-ley-30096", norma_id="pe/ley/30096", spij="H1088463", vig="2013-10-23", materias=["materia/penal", "materia/transformacion-digital"]),
    dict(folder="pe-dl-1412", norma_id="pe/dl/1412", spij="H1216097", vig="2018-09-14", materias=["materia/transformacion-digital", "materia/administrativo"],
         vigencia_por_articulo={n: ("2021-02-20", "Quinta Disposición Final: rige con el reglamento, el DS 029-2021-PCM, publicado el 19-02-2021.")
                                for n in ("11", "12", "14", "15", "19", "20", "21", "22", "25", "27", "31")}
         | {"18": ("2018-09-14", "Quinta Disposición Final: los numerales 18.1, 18.5, 18.6 y 18.8 rigen desde el reglamento (DS 029-2021-PCM, publicado el 19-02-2021).", None, True)}),
    # --- Elecciones, educación, control, migraciones y presupuesto
    dict(folder="pe-ley-26859", norma_id="pe/ley/26859", spij="H776259", vig="1997-10-02", materias=["materia/constitucional", "materia/administrativo"], disposiciones_con_nombre=True),
    dict(folder="pe-ley-28094", norma_id="pe/ley/28094", spij="H853479", vig="2003-11-02", materias=["materia/constitucional", "materia/administrativo"]),
    dict(folder="pe-ley-30220", norma_id="pe/ley/30220", spij="H1105565", vig="2014-07-10", materias=["materia/administrativo"]),
    dict(folder="pe-ley-28044", norma_id="pe/ley/28044", spij="H848903", vig="2003-07-30", materias=["materia/administrativo"]),
    dict(folder="pe-ley-29944", norma_id="pe/ley/29944", spij="H1067993", vig="2012-11-26", materias=["materia/laboral", "materia/administrativo"]),
    dict(folder="pe-ley-27785", norma_id="pe/ley/27785", spij="H829340", vig="2002-07-24", materias=["materia/administrativo", "materia/administrativo/procedimiento-sancionador"]),
    dict(folder="pe-ley-27658", norma_id="pe/ley/27658", spij="H820537", vig="2002-01-31", materias=["materia/administrativo"]),
    dict(folder="pe-dl-1350", norma_id="pe/dl/1350", spij="H1171669", vig="2017-03-01", materias=["materia/administrativo", "materia/administrativo/procedimiento-sancionador"],
         nota_vigencia="Primera Disposición Complementaria Final: «entran en vigencia el 1 de marzo de 2017, excepto el Título Preliminar y el Título I».",
         vigencia_por_articulo={n: ("2017-01-08", "Primera Disposición Complementaria Final: el Título Preliminar y el Título I «entran en vigencia al día siguiente de su publicación» (07-01-2017).")
                                for n in ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii", *map(str, range(1, 12)))}),
    dict(folder="pe-dl-1440", norma_id="pe/dl/1440", spij="H1216408", vig="2019-01-01", materias=["materia/administrativo"],
         nota_vigencia="Novena Disposición Complementaria Final: «entra en vigencia a partir del 01 de enero de 2019», salvo quince artículos que se implementan de manera progresiva.",
         vigencia_por_articulo={str(n): ("2019-01-01", "Novena Disposición Complementaria Final: este artículo se implementa «de manera progresiva, conforme lo determine la Dirección General de Presupuesto Público». "
                                         "Se registra la fecha en que empezó a regir el resto; hay que ver qué resolución lo implementó.", None, True)
                                for n in (16, 17, 21, 24, 25, 26, 27, 47, 50, 51, 58, 59, 60, 64, 77)}),
    dict(folder="pe-ley-29227", norma_id="pe/ley/29227", spij="H965101", vig="2008-05-17", materias=["materia/civil"]),
    dict(folder="pe-dl-1269", norma_id="pe/dl/1269", spij="H1170133", vig="2017-01-01", materias=["materia/tributario"],
         nota_vigencia="Primera Disposición Complementaria Final: «entra en vigencia el 1 de enero de 2017»."),
]

# Erratas del SPIJ que cambian el sentido del articulado. Cada una se busca literal; si la fuente la corrige, la carga avisa
CORRECCIONES_FUENTE: dict[str, list[tuple[str, str]]] = {
    # Ley 26859, art. 113: la nota de los dos últimos párrafos lleva «(1)» y no se leía como una reforma
    "H776259": [("(1) Dos últimos párrafos incorporados por", "(*) Últimos párrafos incorporados por")],
    "H1067993": [("Ley N° 31395 [H1302236], publicada el 18 enero 202, cuyo", "Ley N° 31395 [H1302236], publicada el 18 enero 2022, cuyo")],  # Ley 29944, art. 19: al año le falta una cifra
    "H682692": [  # Código Penal, art. 297: la nota de la Ley 32250 copia el numeral 7 y los tres párrafos que le siguen; solo el último es nuevo
        ('(***) Numeral 7) del primer párrafo modificado e incorporando un último párrafo, dispuesto por el Artículo Único de la Ley Nº 32250 [H1394635], publicada el 19 enero 2025, quedando redactado el numeral de la siguiente manera: "7. La droga a comercializarse o comercializada excede las siguientes cantidades: veinte kilogramos de pasta básica de cocaína o sus derivados ilícitos, diez kilogramos de clorhidrato de cocaína, cinco kilogramos de látex de opio o quinientos gramos de sus derivados, y cien kilogramos de marihuana o dos kilogramos de sus derivados, o quince gramos de éxtasis, conteniendo Metilendioxianfetamina - MDA, Metilendioximetanfetamina - MDMA, Metanfetamina o sustancias análogas, o tres miligramos de fentanilo o sus análogos. La pena será privativa de libertad no menor de veinticinco ni mayor de treinta y cinco años cuando el agente actúa como jefe, dirigente o cabecilla de una organización dedicada al tráfico ilícito de drogas o insumos para su elaboración. Igual pena se aplicará al agente que se vale del tráfico ilícito de drogas para financiar actividades terroristas. El agente será reprimido con pena privativa de libertad no menor de veinticinco ni mayor de treinta y cinco años si, como resultado de la comisión de actividades delictivas relacionadas al tráfico ilícito de drogas, vulnera o pretende vulnerar la vida, la integridad física o psíquica, la libertad personal o colectiva y la propiedad de una o más personas."',
         '(***) Numeral modificado por el Artículo Único de la Ley Nº 32250 [H1394635], publicada el 19 enero 2025, cuyo texto es el siguiente:\n"7. La droga a comercializarse o comercializada excede las siguientes cantidades: veinte kilogramos de pasta básica de cocaína o sus derivados ilícitos, diez kilogramos de clorhidrato de cocaína, cinco kilogramos de látex de opio o quinientos gramos de sus derivados, y cien kilogramos de marihuana o dos kilogramos de sus derivados, o quince gramos de éxtasis, conteniendo Metilendioxianfetamina - MDA, Metilendioximetanfetamina - MDMA, Metanfetamina o sustancias análogas, o tres miligramos de fentanilo o sus análogos."\n\n"El agente será reprimido con pena privativa de libertad no menor de veinticinco ni mayor de treinta y cinco años si, como resultado de la comisión de actividades delictivas relacionadas al tráfico ilícito de drogas, vulnera o pretende vulnerar la vida, la integridad física o psíquica, la libertad personal o colectiva y la propiedad de una o más personas." (*)\n(*) Párrafo incorporado por el Artículo Único de la Ley Nº 32250 [H1394635], publicada el 19 enero 2025.'),
    ],
    "H775516": [  # Ley General de Salud, art. 25: una sola nota cuenta dos reformas del literal h)
        ("publicado el 29 diciembre 2016. Posteriormente, la citada Disposición fue modificada por el [H1177856] Artículo Único de la Ley N° 30546 , publicada el 05 abril 2017, quedando redactado el literal h) de la siguiente manera:",
         "publicado el 29 diciembre 2016.\n(**) Literal modificado por el Artículo Único de la Ley N° 30546 [H1177856], publicada el 05 abril 2017, cuyo texto es el siguiente:"),
    ],
    "H784217": [  # la nota y el rótulo del Capítulo XII vienen partidos en varias líneas
        ('DEL\n MECANISMO DE RECAUDACIÓN DEL IMPUESTO GENERAL A LAS VENTAS QUE GRAVA LA\n UTILIZACIÓN EN EL PAÍS DE SERVICIOS DIGITALES Y LA IMPORTACIÓN DE \nBIENES INTANGIBLES A TRAVÉS DE INTERNET \n \n (*)\n De conformidad con la Tercera Disposición Complementaria Final del Decreto Legislativo Nº 1623 [H1382233], publicado el 04 agosto \n2024, los sujetos no domiciliados a que se refiere el presente capítulo \nXII: 1. No están obligados a fijar domicilio en el país. 2. El \nrepresentante que designen para efecto de su inscripción en el Registro \nÚnico de Contribuyentes no requiere contar con domicilio en el país. 3. \nSu inscripción en el Registro Único de Contribuyentes no implica para \naquellos la constitución de un establecimiento permanente en el país. El\n citado decreto legislativo entra en vigencia [H1382233] en la misma\n fecha de entrada en vigencia de la norma reglamentaria a que se refiere\n la Cuarta Disposición Complementaria Final.\n \n \n ',
         'DEL MECANISMO DE RECAUDACIÓN DEL IMPUESTO GENERAL A LAS VENTAS QUE GRAVA LA UTILIZACIÓN EN EL PAÍS DE SERVICIOS DIGITALES Y LA IMPORTACIÓN DE BIENES INTANGIBLES A TRAVÉS DE INTERNET\n (*) De conformidad con la Tercera Disposición Complementaria Final del Decreto Legislativo Nº 1623 [H1382233], publicado el 04 agosto 2024, los sujetos no domiciliados a que se refiere el presente capítulo XII: 1. No están obligados a fijar domicilio en el país. 2. El representante que designen para efecto de su inscripción en el Registro Único de Contribuyentes no requiere contar con domicilio en el país. 3. Su inscripción en el Registro Único de Contribuyentes no implica para aquellos la constitución de un establecimiento permanente en el país. El citado decreto legislativo entra en vigencia [H1382233] en la misma fecha de entrada en vigencia de la norma reglamentaria a que se refiere la Cuarta Disposición Complementaria Final.\n '),
        # IGV, art. 17: la rebaja a 15% dependía de una condición que no se cumplió, y la de la Ley 32387 se anota sin su texto
        ('(10) Artículo modificado por el Artículo Único del Decreto Legislativo N° 1347 [H1171666] , publicado el 07 enero 2017 , el mismo que entró en vigencia [H1171666] el 01 de julio de 2017 siempre que la recaudación anualizada, al 31 de mayo de 2017, del Impuesto General a las Ventas total neto de sus devoluciones internas alcance el 7,2% del PBI, cuyo texto es el siguiente: " Artículo 17.- Tasa del Impuesto La tasa del impuesto es 15%. " (*) (*) De conformidad con la Tercera Disposición Complementaria Transitoria de la Ley Nº 32387 [H1407808], publicada el 16 junio 2025, se modifica el artículo 17 del Decreto Legislativo 821, Nuevo Texto de la Ley del Impuesto General a las Ventas e Impuesto Selectivo al Consumo, conforme se detalla en la citada disposición. Los aspectos cuantitativos de la referida modificación, rigen progresivamente [H1407808] de acuerdo al incremento a que se hace referencia en el artículo 2 de la citada ley, correspondiendo al presente artículo en el Texto Único Ordenado de la Ley del Impuesto General a las Ventas e Impuesto Selectivo al Consumo. (*)',
         '(10) De conformidad con el Artículo Único del Decreto Legislativo N° 1347 [H1171666], publicado el 07 enero 2017, la tasa sería de 15% desde el 01 de julio de 2017 siempre que la recaudación anualizada, al 31 de mayo de 2017, del Impuesto General a las Ventas total neto de sus devoluciones internas alcance el 7,2% del PBI. La SUNAT anota en su texto de esta ley: «no obstante, el referido nivel de recaudación no ha sido alcanzado».\n\n(*) Artículo modificado por la Tercera Disposición Complementaria Modificatoria de la Ley Nº 32387 [H1407808], publicada el 16 junio 2025, cuyo texto es el siguiente:\n\n“Artículo 17.- TASA DEL IMPUESTO\n\nLa tasa del impuesto es 14 %.”\n'),
    ],
    "H846919": [  # Ley de los Delitos Aduaneros, art. 19: la reforma se copia sin su encabezado y su comilla se cierra dentro de una nota
        ("“Artículo 19, Ley Nº 28008. Competencia del Ministerio Público.- Los delitos",
         "“Artículo 19.- Competencia del Ministerio Público\n\nLos delitos"),
        ('(*) De conformidad con el Numeral 4 de la Primera Disposición Complementaria y Final del Decreto Legislativo N° 957 [H682695] , publicado el 29-07-2004, modificado por el Artículo 1 de la Ley N° 28671, publicada el 31 enero 2006, se dispone las disposiciones modificatorias contenidas en los numerales 5, 6 y 7 de la Segunda Disposición Modificatoria, entrarán en vigencia el 1 de julio de 2006.”',
         '(*) De conformidad con el Numeral 4 de la Primera Disposición Complementaria y Final del Decreto Legislativo N° 957 [H682695] , publicado el 29-07-2004, modificado por el Artículo 1 de la Ley N° 28671, publicada el 31 enero 2006, se dispone las disposiciones modificatorias contenidas en los numerales 5, 6 y 7 de la Segunda Disposición Modificatoria, entrarán en vigencia el 1 de julio de 2006.'),
    ],
    "H880428": [  # Impuesto a la Renta, art. 32-A: a la nota le falta «cuyo texto es el siguiente»
        ("(*) Numeral 1 modificado por el Artículo 3 del Decreto Legislativo N° 1312 [H1171043] , publicado el 31 diciembre 2016 , el mismo que entró en vigencia [H1171043] el 1 de enero de 2017.",
         "(*) Numeral 1 modificado por el Artículo 3 del Decreto Legislativo N° 1312 [H1171043], publicado el 31 diciembre 2016, el mismo que entró en vigencia el 1 de enero de 2017, cuyo texto es el siguiente:"),
    ],
    "H975680": [  # Ley de la Carrera Judicial: dos sentencias del Tribunal Constitucional quitaron palabras y el SPIJ copia cómo queda cada inciso
        ("(*)  De conformidad con el Resolutivo A del Expediente Nº 0019-2009-PI-TC [H225] , publicado el 13 abril 2011 , se declara FUNDADA en parte la demanda y, en consecuencia, inconstitucional la expresión “en materias jurídicas” del artículo 40, inciso 3), de la presente Ley, de la Carrera Judicial, quedando subsistente la disposición con el siguiente contenido:",
         "(*) Inciso modificado por el Resolutivo A del Expediente Nº 0019-2009-PI-TC [H225], publicado el 13 abril 2011, que declara inconstitucional la expresión “en materias jurídicas”, cuyo texto es el siguiente:"),
        ("(*) De conformidad con el Numeral 2.2 del Expediente N° 00006-2009-PI-TC [H1006603] , publicado el 10 abril 2010, se declara inconstitucional el presente numeral en lo relativo a la frase “desde el punto de vista del razonamiento jurídico”, de conformidad al fundamento 49, supra, por afectar el principio de tipicidad previsto en el artículo 2, inciso 24), acápite “d” de la Constitución, quedando subsistente el inciso de la siguiente manera: \n       16. “Utilizar en resoluciones judiciales expresiones improcedentes o manifiestamente ofensivas”, e INTERPRETAR, de conformidad al fundamento 50, supra, que las palabras “improcedentes” y “manifiestamente ofensivas”, que especifican las expresiones prohibidas para las resoluciones judiciales, son condiciones concurrentes\".",
         "(*) Numeral modificado por el Numeral 2.2 del Expediente N° 00006-2009-PI-TC [H1006603], publicado el 10 abril 2010, que declara inconstitucional la frase “desde el punto de vista del razonamiento jurídico” e interpreta que “improcedentes” y “manifiestamente ofensivas” son condiciones concurrentes, cuyo texto es el siguiente:\n       \"16. Utilizar en resoluciones judiciales expresiones improcedentes o manifiestamente ofensivas.\""),
    ],
    "H682695": [  # Código Procesal Penal, arts. 230 y 334: la nota nombra un párrafo, pero debajo se copia el numeral entero
        ("(*) Párrafo 3 del numeral 3 modificado por el Artículo 3 del Decreto Legislativo Nº 1708 [H1429522], publicado el 30 enero 2026, quedando redactado de la siguiente manera.",
         "(*) Numeral modificado por el Artículo 3 del Decreto Legislativo Nº 1708 [H1429522], publicado el 30 enero 2026, cuyo texto es el siguiente:"),
        ("(*) Segundo párrafo incorporado por la Única Disposición Complementaria Modificatoria del Decreto Legislativo Nº 1743",
         "(*) Numeral modificado por la Única Disposición Complementaria Modificatoria del Decreto Legislativo Nº 1743"),
        ("(* *)\nNumeral", "(**) Numeral"),
        # art. 261, literal a): derogado por la Ley 32181 y vuelto a poner, con otras palabras, por la Ley 32255
        ("(*) Literal\nrestituido y modificado por el Artículo Único de la Ley Nº 32255 [H1398503] ,\npublicada el 10 marzo 2025, en los siguientes términos:",
         "(*) Literal incorporado por el Artículo Único de la Ley Nº 32255 [H1398503], publicada el 10 marzo 2025, cuyo texto es el siguiente:"),
        # art. 230, numeral 4: la Ley 30077 empezó a regir el 01-07-2014, cuando la Ley 30171 ya había dado al numeral ese mismo texto
        ('(*) Numeral modificado por la Tercera Disposición Complementaria Modificatoria de la Ley Nº 30077 [H1084545], publicada el 20 agosto 2013, la misma que entró en vigencia [H1084545] el 1 de julio de 2014, cuyo texto es el siguiente: " 4. Los concesionarios de servicios públicos de telecomunicaciones deben facilitar, en forma inmediata, la geolocalización de teléfonos móviles y la diligencia de intervención, grabación o registro de las comunicaciones que haya sido dispuesta mediante resolución judicial, en tiempo real y en forma ininterrumpida, las 24 horas de los 365 días del año, bajo apercibimiento de ser pasible de las responsabilidades de ley en caso de incumplimiento. Los servidores de las indicadas empresas deberán guardar secreto acerca de las mismas, salvo que se les citare como testigo al procedimiento. Dichos concesionarios otorgarán el acceso, la compatibilidad y conexión de su tecnología con el Sistema de Intervención y Control de las Comunicaciones de la Policía Nacional del Perú. Asimismo, cuando por razones de innovación tecnológica los concesionarios renueven sus equipos y software, se encontrarán obligados a mantener la compatibilidad con el Sistema de Intervención y Control de las Comunicaciones de la Policía Naciona l. " (*)', ""),
    ],
    "H1098297": [  # Res. SMV 005-2014-SMV-01: los anexos son piezas aparte de la última disposición
        ('\n ANEXO (*) \n (*) Título modificado por el Artículo 3 de la Resolución SMV N° 015-2016-SMV-01 [H1155953] , publicada el 18 junio 2016, cuyo texto es el siguiente: \n “ ANEXO 1"',
         '\n Artículo ANEXO-1.- '),
        ('“ ANEXO 2 \n',
         '“Artículo ANEXO-2.- '),
    ],
    "H805476": [  # Ley 27444, art. 194: llamada a una nota de los editores en medio de la frase
        ('Procesal Civil, (2) modificado',
         'Procesal Civil, modificado'),
    ],
    "H772545": [  # LMV, Tercera Disposición Final: la nota dice con otras palabras que se derogó; art. 209: la nota dice con otras palabras que el párrafo se incorporó en 2013
        ('(*) De conformidad con el Artículo 8 de la Ley Nº 30050 [H1081359], publicada el 26 junio 2013, se incorpora un párrafo final al artículo 209 del Texto Único Ordenado de la Ley del Mercado de Valores, aprobado por Decreto Supremo 093-2002-EF.',
         '(*) Párrafo incorporado por el Artículo 8 de la Ley Nº 30050 [H1081359], publicada el 26 junio 2013.'),
        ('(*) De conformidad con la Primera Disposición Final de la Ley N° 28739 [H917385], publicada el 23 mayo 2006, se deroga la Tercera Disposición Final del TUO de la Ley del Mercado de Valores, Decreto Legislativo Nº 861, cuyo texto fue aprobado por Decreto Supremo Nº 093-2002-EF.',
         '(*) Disposición derogada por la Primera Disposición Final de la Ley N° 28739 [H917385], publicada el 23 mayo 2006.'),
    ],
    "H1089323": [  # Res. SBS 6523-2013, art. 18: las notas de los dos últimos párrafos vienen juntas y se confundían
        ('PCI DSS o equivalentes. " (*)',
         'PCI DSS o equivalentes. " (*) \n (*) Tercer párrafo incorporado por el Numeral 2 del Artículo Primero de la Resolución SBS N° 5570-2019 [H1249120] , publicada el 28 noviembre 2019.\n'),
        ('(**)(***) \n \n (*) Tercer párrafo incorporado',
         '(**)(***) \n \n (*) NOTA SPIJ: Tercer párrafo incorporado'),
    ],
    "H1025769": [  # DS 011-2011-PCM, art. 3: lo modificado es la frase que abre el artículo, no su epígrafe
        ("Para los efectos del presente Título, se entiende por: (*)\n \n (*) Epígrafe modificado por",
         "Para los efectos del presente Título, se entiende por: (*)\n \n (*) Primer párrafo modificado por"),
    ],
    "H1290117": [  # Res. SBS 2429-2021, art. 5A: la fuente parte el epígrafe en tres líneas
        ("aplicables a las pruebas piloto para \nAFOCAT y Cooperativas de Ahorro y Crédito no autorizadas a operar con \nterceros. \n",
         "aplicables a las pruebas piloto para AFOCAT y Cooperativas de Ahorro y Crédito no autorizadas a operar con terceros\n"),
    ],
    "H773064": [  # Ley 26702, art. 140: dice «Artículo modificado», pero solo transcribe el primer párrafo
        # Ley 26702: el glosario es una pieza aparte de la última disposición transitoria
        ('[H987643] \n ANEXO - GLOSARIO \n',
         '[H987643] \n Artículo ANEXO.- Glosario \n'),
        ('“ANEXO - GLOSARIO \n',
         '“Artículo ANEXO.- Glosario \n'),
        # Ley 26702, art. 370: la derogación consta en dos notas que hay que leer juntas
        ('en el párrafo anterior. (1)(2) \n (1) Este artículo será derogado por el numeral 9 de la Primera Disposición Derogatoria\xa0 de la Ley Nº 27584, [H817703] publicada el 07-12-2001, al entrar en vigencia la Ley en mención a los 30 días naturales siguientes a su publicación en el Diario Oficial, de conformidad con la Tercera Disposición Final de la misma. De conformidad con el Artículo 1 del Decreto de Urgencia Nº 136-2001 publicado el 21-12-2001, se amplía el plazo de entrada en vigencia en 180 días. \n (2) De conformidad con el Artículos 4 de la Ley N° 27684, [H822858] publicada el 16-03-2002, se deroga el Decreto de Urgencia N° 136-2001, y conforme al Artículo 5 de la citada Ley [H822858], se dispone la vigencia de la Ley 27584, a los 30 días posteriores a la publicación de la Ley 27684, consiguientemente queda derogado el presente Artículo.',
         'en el párrafo anterior. (*)\n\n (*) Artículo derogado por el Numeral 9 de la Primera Disposición Derogatoria de la Ley Nº 27584, publicada el 07-12-2001, vigente a partir del 15 de abril de 2002, conforme al Artículo 5 de la Ley N° 27684, publicada el 16-03-2002, que dispuso la vigencia de la Ley 27584 a los 30 días de su publicación.'),
        ("(*) Artículo modificado por el Artículo 3 del Decreto Legislativo N° 1313", "(*) Primer párrafo modificado por el Artículo 3 del Decreto Legislativo N° 1313"),
    ],
    "H1212958": [  # DL 1372, art. 3: el propio SPIJ aclara al final que el DU 025-2019 incorporó párrafos al literal c)
        ("(*) Literal c) modificado (*) NOTA SPIJ por el Artículo 5", "(*) Párrafo incorporado por el Artículo 5"),
    ],
    "H682678": [  # Constitución: la nota remite al texto del capítulo XIV, no cambia el art. 187
        ("(1) Hacer Click para ver el CAPÍTULO XIV - Sustituido por la Ley N° 27680. [H822429]", ""),
    ],
    "H1088458": [  # Res. SBS 6283-2013, art. 17: a la nota «Segundo párrafo eliminado» le falta su llamada en el texto
        ("valorizarse al valor razonable de acuerdo con las normas emitidas por la\nSuperintendencia. ” ",
         "valorizarse al valor razonable de acuerdo con las normas emitidas por la\nSuperintendencia. ” (*)"),
    ],
    "H1187362": [  # Res. SBS 3274-2017, 3.2: la Res. SBS 01741-2026 tiene dos vigencias (el v) al día siguiente; el resto, a los 360 días)
        ('raleza de los productos y servicios ofrecidos y contratados. (*) \n\n(*) Párrafo 3.2 modificado por el Numeral 1 del Artículo Primero de la Resolución SBS N° 01741-2026 [H1444482], publicada el 02 julio 2026. La citada resolución entra en vigencia a los trescientos sesenta días (360) de su publicación en el Diario Oficial El Peruano; con excepción de las modificaciones dispuestas en el numeral v) del párrafo 3.2 del artículo 3, el cual entra en vigencia [H1444482] a partir del día siguiente de su publicación, cuyo texto es el siguiente:',
         'raleza de los productos y servicios ofrecidos y contratados. (*)\n\n(*) Párrafo 3.2 modificado por el Numeral 1 del Artículo Primero de la Resolución SBS N° 01741-2026 [H1444482], publicada el 02 julio 2026, cuyo texto es el siguiente:\n\n "3.2 Las prácticas de negocio que aplican las empresas a sus usuarios, respecto de la oferta de productos y servicios, deben involucrar: i) el diseño de estos considerando el respeto a los derechos reconocidos a los usuarios, lo establecido por el marco normativo vigente, y las políticas y procedimientos aprobados en materia de conducta de mercado, ii) mecanismos de comercialización que no induzcan a error respecto de las características de los productos y servicios, iii) el cumplimiento de las condiciones pactadas; iv) requerimientos a los usuarios, consistentes con la naturaleza de los productos y servicios ofrecidos y contratados; y v) que los canales puestos a disposición deban ser accesibles y de fácil uso para los usuarios, así como deben contar con una opción de contacto humano o atención personal, cuando corresponda, conforme a lo dispuesto por la Ley N° 31601." (*)\n\n(*) Párrafo 3.2 modificado por el Numeral 1 del Artículo Primero de la Resolución SBS N° 01741-2026 [H1444482], publicada el 02 julio 2026. La citada resolución entra en vigencia a los trescientos sesenta días (360) de su publicación en el Diario Oficial El Peruano, cuyo texto es el siguiente:'),
    ],
    # TUO de Tributación Municipal: las llamadas «(n)» y sus notas cuentan cambios anteriores al TUO (hasta 2004), ya recogidos en
    # su texto. El lector las toma por reformas sin texto y cierra el artículo, o no reconoce «(n) Artículo N.-». Se quita la llamada
    # y la nota se conserva como nota informativa («Mediante nota n de la fuente:»).
    "H878702": [
        *[(f"({n}) {s}", s) for n, s in (
            (1, 'c) Impuesto al'), (2, 'f) Impuesto a'), (3, 'Artículo 7.- L'), (4, 'Artículo 8.- E'),
            (5, 'Artículo 9.- S'), (6, 'Artículo 11.-'), (7, 'b) Cuando se e'), (8, 'Artículo 17.-'),
            (9, 'c) Los predios'), (10, 'Artículo 19.-'), (11, 'Los pensionist'), (12, 'Artículo 20.-'),
            (13, 'Artículo 21.-'), (14, 'Artículo 24.-'), (15, 'Artículo 25.-'), (16, 'Artículo 26.-'),
            (17, 'Artículo 29.-'), (18, 'Artículo 30.-'), (19, 'Artículo 30-A.'), (20, 'Artículo 32.-'),
            (21, 'La actualizaci'), (22, 'g) Los vehícul'), (23, 'Artículo 41.-'), (24, 'Artículo 42.-'),
            (25, 'Artículo 44.-'), (26, 'En caso que el'), (27, 'Artículo 50.-'), (28, 'Artículo 51.-'),
            (29, 'Artículo 52.-'), (30, 'Artículo 53.-'), (31, 'Artículo 54.-'), (32, 'El Impuesto a'),
            (33, 'Artículo 57.-'), (34, 'b) En caso de'), (35, 'Artículo 60.-'), (36, 'El incumplimie'),
            (37, 'Artículo 66.-'), (38, 'Artículo 67.-'), (39, 'c) Tasas por l'), (40, 'e) Tasa de Tra'),
            (41, 'f) Otras tasas'), (42, 'Artículo 69.-'), (43, 'Artículo 69-A.'), (44, 'Artículo 69-B.'),
            (45, 'Artículo 70.-'), (46, 'Artículo 71.-'), (47, 'Artículo 73.-'), (48, 'Artículo 74.-'),
            (49, 'La devolución'), (50, 'CAPÍTULO III'), (51, 'Artículo 81.-'), (52, 'Artículo 82.-'),
            (53, 'Artículo 83.-'), (54, 'Artículo 86.-'), (55, 'Artículo 87.-'), (56, 'Artículo 88.-'),
            (57, 'Artículo 89.-'),
        )],
        *[(f"({n}) {s}", f"(*) Mediante nota {n} de la fuente: {s}") for n, s in (
            (1, 'Inciso sustituido'), (2, 'Inciso sustituido'), (3, 'Artículo sustituido'), (4, 'Artículo sustituido'),
            (5, 'Artículo modificado'), (6, 'Artículo sustituido'), (7, 'Inciso modificado'), (8, 'Artículo modificado'),
            (9, 'Inciso incluido'), (11, 'Párrafo sustituido'), (10, 'Artículo modificado'), (12, 'Artículo sustituido'),
            (13, 'Artículo sustituido'), (14, 'Párrafo sustituido'), (15, 'Artículo modificado'), (16, 'Párrafo sustituido'),
            (17, 'Artículo sustituido'), (18, 'Artículo modificado'), (19, 'Artículo incluido'), (20, 'Artículo sustituido'),
            (21, 'Párrafo incluido'), (22, 'Inciso incluido'), (23, 'Artículo modificado'), (24, 'Artículo modificado'),
            (25, 'Artículo sustituido'), (26, 'Párrafo sustituido'), (27, 'Artículo sustituido'), (28, 'Artículo sustituido'),
            (29, 'Artículo sustituido'), (30, 'Artículo sustituido'), (32, 'Párrafo sustituido'), (31, 'Artículo modificado'),
            (33, 'Artículo modificado'), (34, 'Inciso sustituido'), (35, 'Artículo sustituido'), (36, 'Párrafo sustituido'),
            (37, 'Artículo modificado'), (38, 'Artículo modificado'), (39, 'Inciso modificado'), (40, 'Inciso modificado'),
            (41, 'Inciso modificado'), (42, 'Artículo sustituido'), (43, 'Artículo sustituido'), (44, 'Artículo incluido'),
            (45, 'Artículo sustituido'), (46, 'Artículo modificado'), (47, 'Artículo modificado'), (48, 'Artículo modificado'),
            (49, 'Segundo y Tercer'), (50, 'Capítulo derogado'), (51, 'Artículo sustituido'), (52, 'Artículo sustituido'),
            (53, 'Artículo sustituido'), (54, 'Artículo sustituido'), (55, 'Artículo sustituido'), (56, 'Artículo sustituido'),
            (57, 'Artículo modificado'),
        )],
        # Reformas del DL 776 que la nota anuncia en el TUO: leídas como reformas borran texto; quedan como remisión y
        # el texto nuevo entra por reformas_anunciadas, con su fecha
        *[(f"{m} De conformidad con la {d}", f"{m} Ver: De conformidad con la {d}") for m, d in (
            *[(m, f"Única Disposición Complementaria Modificatoria de la Ley Nº 32707 [H1444817], publicada el 04 julio 2026, se modifica el artículo {a}")
              for m, a in (("(**)", 81), ("(*)", 82), ("(*)", 85))],
            ("(*)", "Octava Disposición Complementaria Modificatoria de la Ley Nº 32515"),
        )],
        ("180 días c alendario", "180 días calendario"),  # art. 73: sin esto la derogación por la Ley 28976 se fecha mal
        ("(**) De conformidad con el Artículo 1 de la Ley Nº 32701", "(**) Ver: De conformidad con el Artículo 1 de la Ley Nº 32701"),
    ],
    "H756799": [  # DL 25868: el 26 BIS viene entre comillas y en mayúsculas y el lector lo pega al 26
        ('"Artículo 26 BIS.- La', 'Artículo 26 bis.- La'),
        ('Artículo 26BIS.- La', 'Artículo 26 bis.- La'),
        # las concordancias parten el texto que trajo la Ley 30056 y el literal d) pasaba por texto de 1996
        ('CONCORDANCIAS:\xa0 \xa0 \xa0 R.N° 280-2013-INDECOPI-COD (Aprueban Reglamento de la Publicación de las resoluciones emitidas por los Órganos Resolutivos del Indecopi en el marco del supuesto previsto en [H1090382] \n\xa0 \xa0 \xa0\xa0 \xa0 \xa0\xa0 \xa0 \xa0 el inciso c) del artículo 26 BIS del Decreto Ley Nº 25868) [H1090382] \n \xa0 \xa0 \xa0 ', ''),
        # art. 17: la derogación del primer párrafo consta en dos notas que hay que leer juntas (como en la Ley 26702, art. 370)
        ('Corte Suprema de Justicia de la República. (1)(2)\n \n (1) Este párrafo será derogado por el numeral 6 de la Primera Disposición Derogatoria\xa0 de la Ley Nº 27584, [H817703] publicada el 07-12-2001. La Ley en mención entró en vigencia a los 30 días naturales siguientes a su publicación en el Diario Oficial. De conformidad con el Artículo 1 del Decreto de Urgencia Nº 136-2001 publicado el 21-12-2001, se amplía el plazo de entrada en vigencia en 180 días. \n (2) Posteriormente el Artículos 4 de la Ley N° 27684, [H822858] publicada el 16-03-2002,\xa0 deroga el Decreto de Urgencia N° 136-2001, y conforme al Artículo 5 de la citada Ley [H822858] , se dispone la vigencia de la Ley 27584, a los 30 días posteriores a la publicación de la Ley 27684, consiguientemente queda derogado el presente párrafo.',
         'Corte Suprema de Justicia de la República. (*)\n\n (*) Primer párrafo derogado por el Numeral 6 de la Primera Disposición Derogatoria de la Ley Nº 27584, publicada el 07-12-2001, vigente a partir del 15 de abril de 2002, conforme al Artículo 5 de la Ley N° 27684, publicada el 16-03-2002, que dispuso la vigencia de la Ley 27584 a los 30 días de su publicación.'),
        ('(2) Confronte este', '(*) Confronte este'),
        ('anterior. " (1)(2)(3) (4)', 'anterior. "'),
    ],
    "H1228100": [  # Res. SBS 0480-2019, arts. 44 a 48: «QUEDARÁ SIN EFECTO (Subcapítulo V…)»
        ('(*) QUEDARÁ SIN EFECTO \n (Subcapítulo V - Gestión de Liquidez) por el Artículo Cuarto de la Resolución SBS Nº 02347-2026 [H1453051], \npublicada el 25 septiembre 2026, a partir [H1453051] del 31 de \ndiciembre de 2026.',
         '(*) Subcapítulo V dejado sin efecto por el Artículo Cuarto de la Resolución SBS Nº 02347-2026 [H1453051], publicada el 25 septiembre 2026, vigente a partir del 31 de diciembre de 2026.'),
    ],
    "H777285": [  # Ley 26887: disposición añadida por la Ley 27146
        ('(*) Adicionada por la Décima Disposición Final', '(*) Disposición adicionada por la Décima Disposición Final'),
    ],
    "H811096": [  # Reglamento del Registro de Sociedades: el SPIJ numera dos veces el 138 y se salta el 139
        ("Articulo 138.- Retroactividad", "Articulo 139.- Retroactividad"),
    ],
    "H1228943": [  # TUO de libre competencia de 2019, 18.4: lo incorporó el DL 1510; la Ley 31112 lo repite con el mismo texto
        ('(*) De conformidad con la Primera Disposición Complementaria Modificatoria del Decreto Legislativo N° 1510 [H1259008] , publicado el 11 mayo 2020 , se dispone la incorporación d el numeral 18.4 al artículo 18 del Decreto Legislativo Nº 1034, Ley de Represión de Conductas Anticompetitivas, correspondiendo la incorporación al presente artículo. \n " 18.4 Mediante resolución debidamente motivada, la Secretaría Técnica puede, en ejercicio de una facultad discrecional, no iniciar ni instruir un procedimiento administrativo sancionador cuando determine, en función a los criterios previstos en el artículo 44 de la presente ley, que una conducta sujeta a la prohibición relativa no esté en capacidad de tener un efecto significativo sobre la competencia. En este supuesto, la Secretaría Técnica puede imponer, de oficio o a solicitud del investigado, la implementación de acciones que restablezcan o promuevan la competencia y aseguren el cumplimiento de la Ley. La Comisión aprueba los lineamientos para el ejercicio de esta facultad discrecional, a propuesta de la Secretaría Técnica ” . (*) \n (*) De conformidad con la Segunda Disposición Complementaria Modificatoria de la Ley N° 31112 [H1274329] , publicada el 07 enero 2021, se dispuso la incorporación del numeral 18.4 al artículo 18 del Decreto Legislativo 1034. La citada ley entra en vigencia [H1274329] a los quince (15) días calendario contados a partir de la adecuación normativa establecida en la novena disposición complementaria final. \n',
         '(*) Numeral incorporado por la Primera Disposición Complementaria Modificatoria del Decreto Legislativo N° 1510, publicado el 11 mayo 2020. \n'),
    ],
    "H967427": [  # DL 1034, 18.4: la Ley 31112 lo repite con el mismo texto
        ('\n " 18.4 Mediante resolución debidamente motivada, la Secretaría Técnica puede, en ejercicio de una facultad discrecional, no iniciar ni instruir un procedimiento administrativo sancionador cuando determine, en función a los criterios previstos en el artículo 44 de la presente ley, que una conducta sujeta a la prohibición relativa no esté en capacidad de tener un efecto significativo sobre la competencia. En este supuesto, la Secretaría Técnica puede imponer, de oficio o a solicitud del investigado, la implementación de acciones que restablezcan o promuevan la competencia y aseguren el cumplimiento de la Ley. La Comisión aprueba los lineamientos para el ejercicio de esta facultad discrecional, a propuesta de la Secretaría Técnica ” . \n',
         '\n'),
    ],
    "H1327503": [  # Circular 0024-2022-BCRP: la nota del art. 15 viene partida en renglones
        ('(*) De conformidad con la Quinta Disposición Final y Complementaria del Reglamento de Interoperabilidad de los Servicios de Pago provistos por los Proveedores, Acuerdos y Sistemas de Pagos aprobado por la Circular Nº 0022-2025-BCRP [H1424013], publicada el 06 diciembre 2025, se dispone modificar el presente artículo, reemplazando a la “Subgerencia de Sistemas de Pagos e Infraestructuras Financieras” por la \n “Subgerencia de Estrategia y Desarrollo de los Pagos Digitales \nMinoristas”. Asimismo, se debe reemplazar el “Departamento de Análisis \nde Infraestructuras Financieras” por el “Departamento de Innovación y \nPromoción de Pagos Digitales”. El citado Reglamento General entra en \nvigencia [H1424013] el 1 de abril del 2026.',
         '(*) De conformidad con la Quinta Disposición Final y Complementaria del Reglamento de Interoperabilidad de los Servicios de Pago provistos por los Proveedores, Acuerdos y Sistemas de Pagos aprobado por la Circular Nº 0022-2025-BCRP [H1424013], publicada el 06 diciembre 2025, se dispone modificar el presente artículo, reemplazando a la “Subgerencia de Sistemas de Pagos e Infraestructuras Financieras” por la “Subgerencia de Estrategia y Desarrollo de los Pagos Digitales Minoristas”. Asimismo, se debe reemplazar el “Departamento de Análisis de Infraestructuras Financieras” por el “Departamento de Innovación y Promoción de Pagos Digitales”. El citado Reglamento General entra en vigencia [H1424013] el 1 de abril del 2026.'),
    ],
}


EXT_DIR = ROOT / "corpus_full" / "_ext_cache"
# Normas de fuente externa sin copia en corpus_full/_fuentes. Las colombianas salen de fuentes/colombia.yaml (iusgraph.regenerar)
FULL_EXT_NORMS: list[dict] = [
    dict(folder="can-decision-608", norma_id="can/decision/608", jur="can", fuente="plano", archivos=["can-decision-608.txt"], vig="2005-04-04", marcador_inicio=r"^CAP[IÍ]TULO I\s*$", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"]),
    dict(folder="can-decision-486", norma_id="can/decision/486", jur="can", fuente="plano", archivos=["can-decision-486.txt"], vig="2000-12-01", marcador_inicio=r"^T[IÍ]TULO I\s*$", marcador_trans=r"^DISPOSICIONES TRANSITORIAS\s*$", materias=["materia/propiedad-intelectual", "materia/propiedad-intelectual/propiedad-industrial"],
         nota_vigencia="Art. 274: «La presente Decisión entrará en vigencia el 1° de diciembre de 2000». Texto original de 2000 (PDF oficial de la Comunidad Andina); no incorpora modificaciones posteriores."),
    dict(folder="co-res-dian-0227-2025", norma_id="co/res-dian/0227-2025", jur="co", fuente="compilacion_co",
         url_oficial="https://normograma.dian.gov.co/dian/compilacion/docs/resolucion_dian_0227_2025.htm",
         archivos=["co-res-dian-0227-2025.htm"],
         prefijos_art=["1.6.11."],
         vig="2026-01-01",
         materias=["materia/fintech/criptoactivos", "materia/fintech"],
         nota_vigencia="Resolución Única DIAN 000227 de 2025, Parte 1, Título 6, Capítulo 11 (arts. 1.6.11.1 a 1.6.11.11), adicionado por la Resolución DIAN 000240 del 24/12/2025 (Marco CARF de Criptoactivos OCDE, aplicable desde el año gravable 2026)."),
]


def clean_official_text(txt: str) -> str:
    txt = re.sub(r"\(\*\)\s*NOTA\s+SPIJ[^\n]*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\[H\d+\]", "", txt)
    txt = txt.replace("\u00a0", " ")
    # Normaliza sangría inicial de SPIJ para que `segmentar_articulos` detecte todos los encabezados
    txt = re.sub(r"(?m)^[ \t]+", "", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt.strip()


_MARCA_RECORTE_RE = re.compile(r"\n?\[\.\.\. recortado: \d+ caracteres más; continúa con desde=(\d+)\]\s*$")


_NOTA_AL_PIE_RE = re.compile(
    r"^\s*\(\d{1,3}\)\s*(?=(?:De conformidad|(?:[\w\-.)]+\s+){0,6}?(?:modificad|sustituid|incorporad|derogad|agregad|adicionad|precisad|rectificad|eliminad|suprimid|dejad|inclu[ií]d)[oa]s?\b))", re.IGNORECASE)


_MESES_NOTA = {m: i + 1 for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split())} | {"setiembre": 9}


def _fecha_de_nota(renglon: str) -> str:
    """«…, publicado el 23 de diciembre de 2003» → «2003-12-23»; vacío si no la dice con el mes en letras."""
    m = re.search(r"public\w+\s+el\s+(\d{1,2})\s*(?:de\s+)?([a-z]+)\s+(?:del?\s+)?(\d{4})", re.sub(r"\bd\s+e\b", "de", renglon), re.IGNORECASE)
    return f"{m.group(3)}-{_MESES_NOTA[m.group(2).lower()]:02d}-{int(m.group(1)):02d}" if m and m.group(2).lower() in _MESES_NOTA else ""


def _quitar_notas_al_pie(texto: str, hasta: str | None = None) -> str:
    """El TUO del Código Tributario se publicó con llamadas y notas al pie numeradas: «(10) Artículo 11.- …» y, al final,
    «(10) Artículo sustituido por el Artículo 5 del Decreto Legislativo Nº 953…». Cuentan reformas anteriores al TUO, que ya vienen en su texto."""
    out = []
    for renglon in texto.split("\n"):
        if _NOTA_AL_PIE_RE.match(renglon):
            # con «hasta», las posteriores al TUO son notas del SPIJ sobre reformas verdaderas y se quedan
            if hasta is None or "" < _fecha_de_nota(renglon) <= hasta:
                continue
            out.append(renglon)
            continue
        renglon = re.sub(r"^(\s*[\"“]?\s*)\(\d{1,3}\)\s+(?=\S)", r"\1", renglon)
        out.append(re.sub(r"^(\s*[\"“]?\s*(?:\d{1,2}[.)]|[a-zñ]{1,2}\)))\s*\(\d{1,3}\)\s+(?=\S)", r"\1 ", renglon) if hasta else renglon)
    return "\n".join(out)


def _sumilla_al_encabezado(texto: str) -> str:
    """En la Ley Orgánica del Poder Judicial el título va encima del artículo, partido en renglones y con punto final:
    «Apertura del Año Judicial.⏎⏎Artículo 123.- El año judicial…». Se pasa al encabezado para que no quede en el artículo anterior."""
    lineas, salida = texto.split("\n"), []
    for ln in lineas:
        m = re.match(r"^([ \t]*)(Art[íi]culo[ \t]+\d+(?:-[A-Z])?[ \t]*\.[ \t]*-)[ \t]*(.*)$", ln)
        if m:
            k = len(salida)
            while k and not salida[k - 1].strip():
                k -= 1
            j = k
            while j and salida[j - 1].strip() and k - j < 6:
                j -= 1
            titulo = re.sub(r"\s+", " ", " ".join(salida[j:k])).strip()
            comilla = "“" if re.match(r"[\"“]", titulo) else ""
            titulo = titulo.strip("\"“ ").rstrip(" .-")
            if titulo and len(titulo) <= 200 and re.match(r"[A-ZÁÉÍÓÚÑ]", titulo) and not titulo.isupper() and not re.search(r"\(\*+\)|\[H\d|[\"”]$", titulo):
                del salida[j:]
                salida += ["", f"{m.group(1)}{comilla}{m.group(2)} {titulo}", "", m.group(3)]
                continue
        salida.append(ln)
    return "\n".join(salida)


def _disposiciones_con_nombre(texto: str) -> str:
    """La Ley Orgánica de Elecciones titula «Decimotercera Disposición Transitoria» en un renglón aparte. Se pasa a la forma de las demás leyes:
    el encabezado de la sección, una vez, y «DÉCIMO TERCERA.-» en cada una."""
    from iusgraph.consolidacion import _ORD_NOMBRE, _ordinal_a_numero

    salida, seccion = [], None
    for ln in texto.split("\n"):
        if re.match(r"^\s*DISPOSICIONES TRANSITORIAS Y FINALES\s*$", ln):
            continue  # la sección sale del nombre de cada una
        m = re.match(r"^(\s*[\"“]?)\s*([A-ZÁÉÍÓÚ][a-záéíóú]+) Disposici[óo]n (Transitoria|Final)\s*$", ln)
        n = _ordinal_a_numero(m.group(2)) if m else 0
        if not n:
            salida.append(ln)
            continue
        if m.group(3) != seccion:
            seccion = m.group(3)
            salida += ["", {"Transitoria": "DISPOSICIONES TRANSITORIAS", "Final": "DISPOSICIONES FINALES"}[seccion], ""]
        nombre = _ORD_NOMBRE.get(n) or f"{ {1: 'Décimo', 2: 'Vigésimo'}[n // 10]} {_ORD_NOMBRE[n % 10]}"
        salida.append(f"{m.group(1)}{nombre.upper()}.-")
    return "\n".join(salida)


def texto_fuente(cfg: dict, leer) -> str:
    """El texto del SPIJ tal como lo lee el consolidador: con sus partes unidas y las erratas de la copia corregidas."""
    texto = leer(cfg["spij"])
    for parte in cfg.get("spij_partes", []):  # el Código Penal está en dos documentos
        corte = re.search(r"\(VER SEGUNDA PARTE", texto)
        texto = (texto[: corte.start()] if corte else texto) + "\n" + leer(parte)
    if cfg.get("fin_indice"):  # la ley publicó su propio índice y cada renglón parece un artículo
        texto, n = re.subn(rf"(?ms)^\s*ÍNDICE\s*$.*?(?={cfg['fin_indice']})", "\n", texto, count=1)
        if n != 1:
            raise SystemExit(f"{cfg['norma_id']}: ya no se encuentra el índice")
    # «(3) Literal sustituído por…»: con tilde, la nota no se reconoce
    texto = re.sub(r"(?m)^(\s*\((?:\*+|\d+)\)[^\n]*?(?:sustitu|inclu))íd", r"\1id", texto)
    texto = re.sub(r"[’‘']{2}(?=\s*\.?\s*$)", "”", texto, flags=re.MULTILINE)  # «…o norma que lo sustituya’’.»: sin esto la cita no se cierra
    texto = re.sub(r"(?m)^(\s*\(\*+\)\s*(?:Art[íi]culo|Disposici[óo]n) incorporad[oa]) (?=el Art[íi]culo)", r"\1 por ", texto)  # «Disposición incorporada el Artículo 2 de la Ley…»
    if cfg.get("notas_al_pie"):
        texto = _quitar_notas_al_pie(texto, None if cfg["notas_al_pie"] is True else cfg["notas_al_pie"])
    if cfg.get("sumilla_previa"):
        texto = _sumilla_al_encabezado(texto)
    if cfg.get("disposiciones_con_nombre"):
        texto = _disposiciones_con_nombre(texto)
    largas = [(x["viejo"], x["nuevo"]) for x in json.loads((ROOT / "fuentes" / "correcciones_spij.json").read_text(encoding="utf-8")).get(cfg["spij"], [])]
    for viejo, nuevo in CORRECCIONES_FUENTE.get(cfg["spij"], []) + largas:
        # primero tal cual; si no está, con los espacios comparados como uno solo (la copia trae dobles y de no separación)
        patron = re.compile(re.escape(viejo) if texto.count(viejo) == 1 else r"\s+".join(re.escape(x) for x in re.split(r"\s+", viejo.strip())))
        if len(patron.findall(texto)) != 1:
            raise SystemExit(f"{cfg['norma_id']}: la corrección ya no encaja en la fuente; revísala: {viejo[:80]}")
        texto = patron.sub(lambda _: nuevo if viejo == viejo.strip() else viejo[: len(viejo) - len(viejo.lstrip())] + nuevo.strip() + viejo[len(viejo.rstrip()):], texto)

    def leer_ley(h: str) -> str | None:  # la ley que reforma, si ya se descargó
        f = CACHE_DIR / f"{h}.txt"
        return f.read_text(encoding="utf-8") if f.exists() else None

    aparte = frozenset((slug.upper(), re.search(r"\d+", norma).group()) for slug, _, norma, *_ in cfg.get("reformas_anunciadas") or [])
    return integrar_reformas_anotadas(texto, leer_ley, aparte)


async def leer_documento_spij(session, spij_id: str) -> str:
    """El documento entero, parte por parte, con una sesión ya abierta (abrirla tarda más que leer una ley)."""
    chunks: list[str] = []
    desde = 0
    total = None
    while total is None or desde < total:
        res = await session.call_tool(
            "obtener_documento",
            {"id": spij_id, "desde": desde, "max_caracteres": 100000},
        )
        payload = json.loads(res.content[0].text)
        chunk = payload.get("texto") or ""
        total = int(payload.get("total_caracteres") or len(chunk))
        if not chunk:
            break
        # El servidor cierra cada parte con "[... recortado: N caracteres más; continúa con desde=M]" tras
        # recortar los espacios finales: se quita la marca y se continúa en M (sumar len(chunk) saltaba texto).
        m = _MARCA_RECORTE_RE.search(chunk)
        if m:
            siguiente = int(m.group(1))
            chunk = chunk[: m.start()].rstrip("\n")
            if len(chunk) < siguiente - desde:
                chunk += " "
        else:
            siguiente = desde + len(chunk)
        chunks.append(chunk)
        desde = siguiente
        if desde >= total:
            break
    return "".join(chunks)


def conexion_spij():
    """El conector del SPIJ. Con IUSGRAPH_SPIJ_URL se usa el que esté en marcha en cualquier equipo conectado; si no, el de esta PC.

    El SPIJ no responde a los servidores de GitHub, así que esa dirección tiene que ser la de un equipo que sí llegue."""
    if url := os.environ.get("IUSGRAPH_SPIJ_URL", "").strip():
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        clave = os.environ.get("IUSGRAPH_SPIJ_TOKEN", "").strip()
        return streamable_http_client(url, http_client=create_mcp_http_client(headers={"Authorization": f"Bearer {clave}"} if clave else None))
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client

    return stdio_client(StdioServerParameters(command="node", args=[str(SPIJ_SERVER)]))


async def fetch_spij_full_text(spij_id: str) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{spij_id}.txt"
    if cache_file.exists() and cache_file.stat().st_size > 1000:
        return cache_file.read_text(encoding="utf-8")

    from mcp import ClientSession

    async with conexion_spij() as canales:
        async with ClientSession(canales[0], canales[1]) as session:
            await session.initialize()
            full_text = await leer_documento_spij(session, spij_id)
    cache_file.write_text(full_text, encoding="utf-8")
    return full_text


# --------------------------------------------------------------------------------------------
# Escritura de versiones consolidadas (v0.3.1)
# --------------------------------------------------------------------------------------------
import difflib
import hashlib

VERSIONES: dict[str, dict[str, list[tuple[str, date, date | None, str]]]] = {}  # norma_id -> slug -> [(id, desde, hasta, estado)]
ULTIMAS: dict[str, dict[str, tuple[str, str, str]]] = {}  # norma_id -> slug -> (id última versión, título, texto normalizado)
# El «b)» de «(Texto según el literal b) del artículo 132 …)» no cierra la nota
_TEXTO_SEGUN_RE = re.compile(
    r"(?:\(|^(?=Texto\s+seg[úu]n))[^\S\n]*(?:Texto\s+(?:seg[úu]n|incorporado|agregado|modificado|sustituido)|"
    r"(?:Art[íi]culo|Textos?|Literal|Numeral|Inciso|P[áa]rrafo|Disposici[óo]n)\s+(?:[\w.\-]{1,6}\)?\s+)?(?:modificad|incorporad|agregad|adicionad|sustituid|derogad)[oa]s?\s+(?:por|seg[úu]n|como))\b"
    r"(?:(?:(?!\n\s*\n)[^()]|\([^()]*\)|(?<=[\s\"“][\w\-])\)(?=\s*(?:del?\b|[ye]\b|,))|(?<=[\s\"“][\w\-]{2})\)(?=\s*(?:del?\b|[ye]\b|,)))*\)[^\S\n]*\.?"
    r"|[^()\n]*$)",  # la fuente a veces olvida cerrar el paréntesis
    re.IGNORECASE | re.MULTILINE,
)
_FUENTE_TUO_RE = re.compile(
    r"art[íi]culo\s+(\d+(?:\s*-\s*[A-Z])?(?:\s+bis)?)\s+d(?:el\s+Decreto\s+Legislativo|e\s+la\s+Ley)\s+N[º°o.]*\s*(\d+)",
    re.IGNORECASE,
)


def _clave_fuente_tuo(texto: str) -> str | None:
    from iusgraph.consolidacion import slug_numero

    for m in _FUENTE_TUO_RE.finditer(texto):
        pref = "pe/ley" if "ley" in m.group(0).lower() else "pe/dl"
        return f"{pref}/{m.group(2)}#{slug_numero(m.group(1))}"
    return None


def _curados(norm_dir: Path) -> set[str]:
    slugs: set[str] = set()
    for md in norm_dir.glob("*.md"):
        if md.name == "norma.md" or md.name.startswith("full-art-"):
            continue
        txt = md.read_text(encoding="utf-8")
        if txt.startswith("---"):
            fm = yaml.safe_load(txt.split("---", 2)[1]) or {}
            m = re.match(r".*/art/([^@]+)@", str(fm.get("id") or ""))
            if m:
                slugs.add(m.group(1))
    return slugs


# Vigencias diferidas que la nota del SPIJ no expresa como fecha (se marcan además para cotejo)
VIGENCIAS_DIFERIDAS: dict[str, tuple[date, str]] = {
    "Ley N° 31988": (date(2026, 7, 27), "Reforma bicameral: «entró en vigor a partir de las elecciones generales de 2026»; "
                     "se registra desde que el Congreso bicameral inició sus funciones (27-07-2026)."),
}


def _normalizar_versiones(vs: list, vig: date, cerrar_en: date | None) -> list:
    out: list = []
    for v in vs:
        if not v.texto.strip():
            continue
        diferida = VIGENCIAS_DIFERIDAS.get(re.sub(r"\s+", " ", (v.origen or "").replace("Nº", "N°")))
        if diferida:
            v.desde = diferida[0]
            v.requiere_cotejo = True
            v.nota_vigencia = diferida[1]
        if v.desde is None:
            v.desde = (out[-1].hasta + timedelta(days=1)) if out and out[-1].hasta else (out[-1].desde if out else vig)
            v.requiere_cotejo = True
        if v.desde < vig:
            v.desde = vig
        while out and v.desde <= out[-1].desde:
            out.pop()  # fecha fuera de orden: prevalece el texto posterior en la fuente
            v.requiere_cotejo = True
        if out:
            p = out[-1]
            if p.hasta is None or p.hasta >= v.desde:
                p.hasta = v.desde - timedelta(days=1)
            elif p.estado not in ("DEROGADO", "INCONSTITUCIONAL") and p.hasta < v.desde - timedelta(days=1):
                # Vigencia diferida de la reforma: el texto anterior sigue rigiendo hasta que entra la nueva
                p.hasta = v.desde - timedelta(days=1)
            if p.estado == "VIGENTE" and p.hasta < date.today():  # en vacatio legis de la reforma, el texto anterior rige
                p.estado = "SUSTITUIDO"
        out.append(v)
    for v in out:
        if v.hasta and v.hasta < v.desde:
            v.hasta = v.desde
            v.requiere_cotejo = True
    if cerrar_en and out:
        out = [v for v in out if v.desde <= cerrar_en]
        if out and (out[-1].hasta is None or out[-1].hasta > cerrar_en):
            out[-1].hasta = cerrar_en
            out[-1].estado = "DEROGADO"
    return out


def _numero_visible(numero: str) -> str:
    from iusgraph.consolidacion import nombre_disposicion
    base = nombre_disposicion(numero) or re.sub(r"^APROB-", "", numero)
    return base + (" (dispositivo aprobatorio)" if numero.startswith("APROB-") else "")


def _rotulo(numero: str) -> str:
    """'Artículo 5' para artículos; el nombre completo para disposiciones ('Primera Disposición Complementaria Final')."""
    v = _numero_visible(numero)
    return v if re.match(r"^\D", v) and not re.match(r"^[IVXLCDM]+\b", v) else f"Artículo {v}"


def _norm(t: str) -> str:
    return normalizar_texto(separar_notas_editoriales(_TEXTO_SEGUN_RE.sub(" ", t))[0]).lower()


def _cuerpo_curado(md: Path) -> tuple[dict, str]:
    txt = md.read_text(encoding="utf-8")
    parts = txt.split("---", 2)
    fm = yaml.safe_load(parts[1]) or {}
    body = re.sub(r"^\s*Art[íi]culo\s+[\w\-]+\s*[°º]?\s*[.\-–—]+\s*(?:[A-ZÁÉÍÓÚÑ ,]{4,}\.\s*)?", "", parts[2].lstrip(), count=1)
    return fm, body


def _escribir_articulo(norm_dir: Path, fm: dict, cuerpo: str, slug: str, desde: date) -> None:
    header = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    (norm_dir / f"full-art-{slug}--{desde.isoformat()}.md").write_text(f"---\n{header}\n---\n\n{cuerpo}\n", encoding="utf-8")


def _aplicar_reformas_anunciadas(reformas: list, arts: list) -> None:
    """Reformas que el SPIJ anota sin copiar el texto nuevo (p. ej. en un TUO, cuando cambia la ley que recoge).

    Cada una es (artículo, vigente desde, norma que reforma, [(texto anterior, texto nuevo)], de dónde sale el texto).
    """
    por_slug = {a.slug: a for a in arts}
    for slug, desde, norma, cambios, nota in reformas:
        art, inicio = por_slug[slug], date.fromisoformat(desde)
        previa = art.versiones[-1]
        if previa.desde > inicio:
            raise ValueError(f"{slug}: la reforma de {desde} ya consta en la fuente")
        texto = previa.texto
        for antes, despues in cambios:
            if antes not in texto:
                raise ValueError(f"{slug}: no está el texto que cambia: {antes[:80]}")
            texto = texto.replace(antes, despues)
        if previa.desde == inicio:  # el SPIJ abrió la versión con su nota, pero dejó el texto anterior
            previa.texto, previa.nota_vigencia, previa.requiere_cotejo = texto, nota, False
            continue
        previa.hasta = inicio - timedelta(days=1)
        previa.estado = "VIGENTE" if previa.hasta >= date.today() else "SUSTITUIDO"
        if (previa.nota_vigencia or "").startswith("El texto conserva palabras anuladas"):
            previa.requiere_cotejo, previa.nota_vigencia = False, None  # lo resuelve la versión nueva
        art.versiones.append(Version(texto=texto, desde=inicio, origen=norma, nota_vigencia=nota))


def _quitar_sustituidos(cfg: dict, arts: list) -> None:
    """Párrafos que una reforma sustituyó y el lector conservó junto a los nuevos, porque la nota no dice dónde empezaban."""
    for slug, desde, viejo, sustento in cfg.get("texto_sustituido") or []:
        tocadas = [v for a in arts if a.slug == slug for v in a.versiones if v.desde >= date.fromisoformat(desde) and viejo in v.texto]
        if not tocadas:
            raise ValueError(f"{cfg['norma_id']} {slug}: no está el texto sustituido ({sustento})")
        for v in tocadas:
            v.texto = re.sub(r"\n{3,}", "\n\n", v.texto.replace(viejo, "", 1))


def _seguir_ley_ordenada(cfg: dict, arts: list) -> None:
    """Lleva a un TUO las reformas que después cambiaron la ley que recoge, si el SPIJ las anota sin copiar el texto.

    El texto sale de esa misma ley, ya consolidada. Solo se aplica si en el momento de partida los dos artículos dicen lo mismo.
    """
    ley, pares = cfg["sigue_a"]
    base = next(c for c in FULL_PE_NORMS if c["norma_id"] == ley)
    texto = texto_fuente(base, lambda h: (CACHE_DIR / f"{h}.txt").read_text(encoding="utf-8"))
    leidos = consolidar(texto, date.fromisoformat(base["vig"]), base.get("marcador_cuerpo"), norma=ley)
    _quitar_sustituidos(base, leidos)
    de_ley = {a.slug: a for a in leidos}
    por_slug = {a.slug: a for a in arts}
    palabras = lambda t: re.findall(r"\w+", _TEXTO_SEGUN_RE.sub("", t).lower())  # noqa: E731
    for slug, suyo in pares.items():
        suyo, _, reemplazar_desde = suyo.partition("@")  # «45@2026-02-12»: desde esa fecha manda la ley, porque la nota del TUO junta dos reformas
        art, versiones = por_slug[slug], de_ley[suyo].versiones
        if reemplazar_desde:
            art.versiones = [v for v in art.versiones if v.desde < date.fromisoformat(reemplazar_desde)]
        ultima = art.versiones[-1]
        partida = [v for v in versiones if v.desde <= ultima.desde][-1]
        parecido = difflib.SequenceMatcher(None, palabras(ultima.texto), palabras(partida.texto), autojunk=False).ratio()
        nuevas = [v for v in versiones if v.desde > ultima.desde]
        if parecido < 0.9:
            raise ValueError(f"{cfg['norma_id']} {slug}: no sigue al artículo {suyo} de {ley} (parecido {parecido:.2f}, {len(nuevas)} cambios)")
        if not nuevas:  # la nota del SPIJ era de otra disposición: la numeración del TUO va corrida
            ultima.requiere_cotejo, ultima.nota_vigencia = False, None
            continue
        ultima.hasta, ultima.requiere_cotejo, ultima.nota_vigencia = nuevas[0].desde - timedelta(days=1), False, None
        ultima.estado = "VIGENTE" if ultima.hasta >= date.today() else "SUSTITUIDO"
        ultima.titulo = ultima.titulo or art.titulo
        art.titulo = de_ley[suyo].titulo or art.titulo
        for v in nuevas:
            nota = f"Texto del {_rotulo(de_ley[suyo].numero)} de la norma que este TUO ordena ({ley}). El SPIJ anota aquí la reforma sin copiar el texto nuevo."
            art.versiones.append(replace(v, nota_vigencia=" ".join(x for x in (nota, v.nota_vigencia) if x)))


def escribir_norma_consolidada(cfg: dict, arts: list, auditoria: list) -> tuple[int, dict[str, list[str]]]:
    norma_id, norm_dir = cfg["norma_id"], CORPUS_DIR / "normas" / cfg["folder"]
    vig = date.fromisoformat(cfg["vig"])
    cerrar = date.fromisoformat(cfg["cerrar_en"]) if cfg.get("cerrar_en") else None
    curados = _curados(norm_dir)
    registro = VERSIONES.setdefault(norma_id, {})
    fuentes: dict[str, list[str]] = {}
    n = 0
    vig_por_art = cfg.get("vigencia_por_articulo") or {}
    _aplicar_reformas_anunciadas(cfg.get("reformas_anunciadas") or [], arts)
    _quitar_sustituidos(cfg, arts)
    if cfg.get("sigue_a"):
        _seguir_ley_ordenada(cfg, arts)
    for art in arts:
        override = vig_por_art.get(art.slug)
        vig_art = date.fromisoformat(override[0]) if override else vig
        vs_in = list(art.versiones)
        if override and vs_in and (vs_in[0].desde == vig or vs_in[0].desde < vig_art) and (len(vs_in) == 1 or vs_in[1].desde > vig_art):
            vs_in[0].desde = vig_art
            vs_in[0].nota_vigencia = override[1]
            vs_in[0].origen = vs_in[0].origen or (override[2] if len(override) > 2 else None)
            vs_in[0].requiere_cotejo = vs_in[0].requiere_cotejo or (len(override) > 3 and override[3])
        for v in vs_in:  # la misma resolución reforma unos artículos en una fecha y otros en otra
            for (slug, norma), (desde, nota, cotejo) in (cfg.get("vigencia_por_version") or {}).items():
                if slug == art.slug and norma in (v.origen or ""):
                    v.desde, v.nota_vigencia, v.requiere_cotejo = date.fromisoformat(desde), nota, cotejo
        if cfg.get("nota_vigencia") and not override and vs_in and vs_in[0].desde == vig:
            vs_in[0].nota_vigencia = vs_in[0].nota_vigencia or cfg["nota_vigencia"]
        versiones = _normalizar_versiones(vs_in, vig_art, None if art.slug in cfg.get("no_derogados", ()) else cerrar)
        if not versiones:
            continue
        if art.slug in curados:
            _auditar_curado(norm_dir, norma_id, art, versiones, auditoria)
            # Registrar las versiones curadas para enlazar TUO (SISTEMATIZA_TUO / CONTINUA_EN) también sobre ellas
            # y heredar ruta_estructural / orden_documento en la copia de corpus_full si el archivo curado no las tiene
            for md in norm_dir.glob("*.md"):
                if md.name == "norma.md" or md.name.startswith("full-art-"):
                    continue
                raw_md = md.read_text(encoding="utf-8")
                cfm, _ = _cuerpo_curado(md)
                cid = str(cfm.get("id") or "")
                if re.match(rf"^{re.escape(norma_id)}/art/{re.escape(art.slug)}@", cid):
                    changed_meta = False
                    if getattr(art, "ruta_estructural", None) and not cfm.get("ruta_estructural"):
                        cfm["ruta_estructural"] = art.ruta_estructural
                        changed_meta = True
                    if getattr(art, "orden_documento", None) is not None and cfm.get("orden_documento") is None:
                        cfm["orden_documento"] = art.orden_documento
                        changed_meta = True
                    if changed_meta and raw_md.startswith("---"):
                        parts_md = raw_md.split("---", 2)
                        new_fm = yaml.safe_dump(cfm, sort_keys=False, allow_unicode=True).strip()
                        md.write_text(f"---\n{new_fm}\n---{parts_md[2]}", encoding="utf-8")
                    hasta = cfm.get("vigente_hasta")
                    registro.setdefault(art.slug, []).append((cid, date.fromisoformat(str(cfm["vigente_desde"])),
                                                              date.fromisoformat(str(hasta)) if hasta else None, str(cfm.get("estado"))))
                    if not hasta:
                        ULTIMAS.setdefault(norma_id, {})[art.slug] = (cid, (art.titulo or "").strip().lower(), _norm(versiones[-1].texto))
                        for seg in _TEXTO_SEGUN_RE.finditer(versiones[-1].texto):
                            clave = _clave_fuente_tuo(seg.group(0))
                            if clave:
                                fuentes.setdefault(clave, []).append(cid)
            continue
        if cfg.get("tuo_de") and art.slug.startswith("aprob-"):
            continue  # artículos del DS aprobatorio: no forman parte del texto ordenado
        regs = registro.setdefault(art.slug, [])
        for i, v in enumerate(versiones):
            segun = [re.sub(r"\s+", " ", m.group(0)).strip() for m in _TEXTO_SEGUN_RE.finditer(v.texto)]
            texto = _TEXTO_SEGUN_RE.sub("", v.texto)
            texto = re.sub(r"(?m)^[^\S\n]*\.[^\S\n]*$", "", texto)  # punto suelto que deja la nota retirada
            texto = re.sub(r"\n{3,}", "\n\n", texto).strip()
            if not texto and any("derogad" in s.lower() for s in segun):  # el TUO solo dice que el artículo está derogado
                texto, v.estado, v.hasta = segun[0], "DEROGADO", v.desde
            elif v.hasta is None and dice_derogado({"estado": v.estado, "contenido_md": texto}):
                v.estado, v.hasta = "DEROGADO", v.desde  # el texto ordenado ya nació con este artículo derogado
            elif v.hasta is None and cfg.get("ya_inconstitucionales") and art.slug in cfg["ya_inconstitucionales"]:
                v.estado, v.hasta, v.nota_vigencia = "INCONSTITUCIONAL", v.desde, cfg["ya_inconstitucionales"][art.slug]
            if not texto:
                continue
            titulo = re.sub(r"[\s\"”]*\(\s*\*+\s*\)\s*$", "", v.titulo or art.titulo or "")  # «…del bien incautado" (**)»
            aid = f"{norma_id}/art/{art.slug}@{v.desde.isoformat()}"
            fm = {
                "entity_type": "articulo",
                "id": aid,
                "jurisdiccion": norma_id.split("/")[0],
                "norma_id": norma_id,
                "numero_articulo": _numero_visible(art.numero),
                "titulo_articulo": (titulo or _rotulo(art.numero)).strip(),
                "vigente_desde": v.desde.isoformat(),
                "vigente_hasta": v.hasta.isoformat() if v.hasta else None,
                "estado": v.estado,
                "materias": cfg["materias"],
                "consolidacion": "spij-automatica",
            }
            if getattr(art, "ruta_estructural", None):
                fm["ruta_estructural"] = art.ruta_estructural
            if getattr(art, "orden_documento", None) is not None:
                fm["orden_documento"] = art.orden_documento
            if v.origen:
                fm["version_introducida_por"] = v.origen
            if getattr(v, "nota_vigencia", None):
                fm["nota_vigencia"] = v.nota_vigencia
            if v.requiere_cotejo:
                fm["requiere_cotejo"] = True
            if segun:
                fm["texto_segun"] = segun
            if i == len(versiones) - 1 and art.notas:
                fm["notas_fuente"] = [x[:400] for x in art.notas[:15]]
            heading = f"{_rotulo(art.numero).replace(' (dispositivo aprobatorio)', '')}.- {titulo}".rstrip(" .-")
            _escribir_articulo(norm_dir, fm, f"{heading}\n\n{texto}", art.slug, v.desde)
            regs.append((aid, v.desde, v.hasta, v.estado))
            ULTIMAS.setdefault(norma_id, {})[art.slug] = (aid, (art.titulo or "").strip().lower(), _norm(texto))
            n += 1
            for s in segun:
                clave = _clave_fuente_tuo(s)
                if clave:
                    fuentes.setdefault(clave, []).append(aid)
    return n, fuentes


def _auditar_curado(norm_dir: Path, norma_id: str, art, versiones: list, auditoria: list) -> None:
    """Compara el artículo curado vigente del vault con el texto vigente consolidado del SPIJ."""
    actual = versiones[-1]
    for md in norm_dir.glob("*.md"):
        if md.name == "norma.md" or md.name.startswith("full-art-"):
            continue
        fm, body = _cuerpo_curado(md)
        if not re.match(rf"^{re.escape(norma_id)}/art/{re.escape(art.slug)}@", str(fm.get("id") or "")):
            continue
        if fm.get("vigente_hasta") or str(fm.get("estado", "")).upper() != "VIGENTE":
            continue
        cur_norm = _norm(body)
        act_norm = _norm(actual.texto)
        ratio = difflib.SequenceMatcher(None, cur_norm, act_norm, autojunk=False).ratio()
        faltan_chars = len(act_norm) - len(cur_norm)
        corte_brusco = bool(cur_norm) and cur_norm[-1] not in ".:;)\"»'?!”]*" and act_norm[-1:] in ".:;)\"»'?!”]"
        problema = None
        if actual.estado == "DEROGADO":
            problema = f"derogado desde {(actual.hasta + timedelta(days=1)).isoformat() if actual.hasta else '?'}"
        elif ratio < 0.85:
            problema = f"texto distinto al vigente consolidado (similitud {ratio:.2f}); versión vigente desde {actual.desde}"
        elif (faltan_chars > 80 and len(cur_norm) < len(act_norm) * 0.93) or (corte_brusco and faltan_chars > 20):
            problema = (
                f"posible texto truncado ({len(cur_norm)} vs {len(act_norm)} chars, similitud {ratio:.2f}); "
                f"versión vigente desde {actual.desde}"
            )
        elif str(fm.get("vigente_desde")) < actual.desde.isoformat() and ratio < 0.98:
            problema = f"versión vigente posterior ({actual.desde}, {actual.origen})"
        if problema:
            auditoria.append({"articulo_curado": fm.get("id"), "archivo": str(md.relative_to(CORPUS_DIR)), "problema": problema,
                              "version_vigente_desde": actual.desde.isoformat(), "introducida_por": actual.origen,
                              "texto_vigente": actual.texto[:1500]})


def aristas_tuo(cfg: dict, fuentes: dict[str, list[str]], fuentes_previo: dict[str, list[str]]) -> list[dict]:
    """SISTEMATIZA_TUO (artículo del TUO → artículo de la ley base) y CONTINUA_EN (TUO anterior → TUO vigente)."""
    out: list[dict] = []
    tuo = cfg["norma_id"]
    for clave, ids in fuentes.items():
        base_norma, base_slug = clave.split("#")
        if base_norma != cfg.get("tuo_de"):
            continue  # «modificado por el artículo 1 del D. Leg. …»: esa es la ley modificatoria, no la que se ordena
        destino_versiones = VERSIONES.get(base_norma, {}).get(base_slug, [])
        for aid in ids:
            fecha = date.fromisoformat(aid.split("@")[1])
            dest = next((d for d in destino_versiones if d[1] <= fecha and (d[2] is None or d[2] >= fecha)), None)
            dest = dest or (destino_versiones[-1] if destino_versiones else None)
            if dest:
                out.append({"origen_id": aid, "destino_id": dest[0], "tipo": "SISTEMATIZA_TUO",
                            "justificacion": f"El art. {aid.split('/art/')[1].split('@')[0]} del TUO ({tuo}) sistematiza el art. {base_slug} de la norma base, según la nota oficial «Texto según …» del propio TUO.",
                            })
    if cfg.get("tuo_previo"):
        out += _continua_en(cfg)
    return out


def _continua_en(cfg: dict) -> list[dict]:
    """CONTINUA_EN: cada disposición del TUO derogado → su sucesora en el TUO nuevo (mismo título o texto ≥ 0.85)."""
    previo_id = next(c["norma_id"] for c in FULL_PE_NORMS if c["folder"] == cfg["tuo_previo"])
    viejos, nuevos = ULTIMAS.get(previo_id, {}), ULTIMAS.get(cfg["norma_id"], {})
    out: list[dict] = []
    for slug, (vid, vtit, vtxt) in viejos.items():
        if slug.startswith("aprob-"):
            continue
        mejor, puntaje = None, 0.0
        for nslug, (nid, ntit, ntxt) in nuevos.items():
            sm = difflib.SequenceMatcher(None, vtxt[:3000], ntxt[:3000], autojunk=False)
            if vtit and vtit == ntit:
                r = max(sm.ratio(), 0.9) + 0.05
            else:
                umbral = max(0.85, puntaje)
                if sm.real_quick_ratio() < umbral or sm.quick_ratio() < umbral:
                    continue
                r = sm.ratio()
            if r > puntaje:
                mejor, puntaje = (nslug, nid), r
        if mejor and puntaje >= 0.85:
            renum = "" if mejor[0] == slug else f" (antes art. {slug}, ahora art. {mejor[0]})"
            out.append({"origen_id": vid, "destino_id": mejor[1], "tipo": "CONTINUA_EN",
                        "justificacion": f"El TUO aprobado por {previo_id} fue derogado y reemplazado íntegramente por el TUO aprobado por {cfg['norma_id']}; esta disposición continúa en el art. {mejor[0]} del TUO vigente{renum}. Emparejamiento por título y texto (similitud {min(puntaje, 1):.2f})."})
    return out


def escribir_aristas_derivadas(aristas: list[dict]) -> None:
    vistos = set()
    for md in (CORPUS_DIR / "aristas").glob("*.md"):  # lo que ya está en una arista curada no se repite
        if md.name != "aristas-derivadas-tuo.md":
            fm = yaml.safe_load(md.read_text(encoding="utf-8").split("---", 2)[1]) or {}
            vistos |= {(a.get("origen_id"), a.get("destino_id"), a.get("tipo")) for a in fm.get("aristas") or [] if a.get("tipo") in ("SISTEMATIZA_TUO", "CONTINUA_EN")}
    lote = []
    for a in aristas:
        k = (a["origen_id"], a["destino_id"], a["tipo"])
        if k in vistos:
            continue
        vistos.add(k)
        a = {"id": "arista/tuo-" + hashlib.sha1("|".join(k).encode()).hexdigest()[:12], **a, "nivel_confianza": "parser", "alcance": "inter_norma"}
        if not a.get("vigencia_historica"):
            a.pop("vigencia_historica", None)
        lote.append(a)
    header = yaml.safe_dump({"entity_type": "aristas_lote", "aristas": lote}, sort_keys=False, allow_unicode=True).strip()
    (CORPUS_DIR / "aristas" / "aristas-derivadas-tuo.md").write_text(
        f"---\n{header}\n---\n\n# Aristas derivadas de TUO\n\nGeneradas por `scripts/build_full_hf_corpus.py` a partir de las notas oficiales «(Texto según el artículo N del Decreto Legislativo …)» de cada TUO.\n",
        encoding="utf-8",
    )


def escribir_norma_externa(cfg: dict) -> int:
    norm_dir = CORPUS_DIR / "normas" / cfg["folder"]
    if cfg.get("url_oficial") and cfg.get("archivos"):
        archivos = [descargar_url_oficial(cfg["url_oficial"], EXT_DIR / cfg["archivos"][0])]
    else:
        archivos = [EXT_DIR / f for f in cfg["archivos"]]
    if cfg["fuente"] == "compilacion_co":
        arts = segmentar_html_compilacion_co(
            [f.read_text(encoding="utf-8", errors="replace") for f in archivos],
            prefijos_art=cfg.get("prefijos_art"),
            arts_explicitos=cfg.get("arts_explicitos"),
        )
    else:
        arts = segmentar_texto_plano(archivos[0].read_text(encoding="utf-8"), cfg.get("marcador_inicio"), cfg.get("marcador_trans"))
    curados = _curados(norm_dir)
    vig = cfg["vig"]
    n = 0
    for a in arts:
        if a["slug"] in curados:
            # Heredar ruta_estructural / orden_documento en la copia de corpus_full si el curado no las tiene
            for md in norm_dir.glob("*.md"):
                if md.name == "norma.md" or md.name.startswith("full-art-"):
                    continue
                raw_md = md.read_text(encoding="utf-8")
                cfm, _ = _cuerpo_curado(md)
                cid = str(cfm.get("id") or "")
                if re.match(rf"^{re.escape(cfg['norma_id'])}/art/{re.escape(a['slug'])}@", cid):
                    changed_meta = False
                    if a.get("ruta_estructural") and not cfm.get("ruta_estructural"):
                        cfm["ruta_estructural"] = a["ruta_estructural"]
                        changed_meta = True
                    if a.get("orden_documento") is not None and cfm.get("orden_documento") is None:
                        cfm["orden_documento"] = a["orden_documento"]
                        changed_meta = True
                    if changed_meta and raw_md.startswith("---"):
                        parts_md = raw_md.split("---", 2)
                        new_fm = yaml.safe_dump(cfm, sort_keys=False, allow_unicode=True).strip()
                        md.write_text(f"---\n{new_fm}\n---{parts_md[2]}", encoding="utf-8")
            continue
        # las fuentes colombianas entregan también los artículos derogados o inexequibles, con su estado
        fuera = a["estado"] != "VIGENTE"
        if (fuera and cfg["jur"] != "co") or (not fuera and not a["texto"].strip()):
            continue
        hasta = a.get("vigente_hasta")
        desde = a.get("vigente_desde") or date.fromisoformat(vig)
        if hasta and hasta < desde:
            desde = date.fromisoformat(vig)
        fm = {
            "entity_type": "articulo",
            "id": f"{cfg['norma_id']}/art/{a['slug']}@{desde.isoformat()}",
            "jurisdiccion": cfg["jur"],
            "norma_id": cfg["norma_id"],
            "numero_articulo": a["numero"],
            "titulo_articulo": a["titulo"] or f"Artículo {a['numero']}",
            "vigente_desde": desde.isoformat(),
            "vigente_hasta": hasta.isoformat() if hasta else None,
            "estado": a["estado"],
            "materias": cfg["materias"],
            "consolidacion": f"{cfg['fuente']}-automatica",
        }
        if a.get("ruta_estructural"):
            fm["ruta_estructural"] = a["ruta_estructural"]
        if a.get("orden_documento") is not None:
            fm["orden_documento"] = a["orden_documento"]
        if a.get("introducida_por"):
            fm["version_introducida_por"] = a["introducida_por"]
        if fuera and not hasta:
            fm["requiere_cotejo"] = True
            fm["nota_vigencia"] = "Sin efecto según las notas de la fuente, que no dan la fecha desde la que dejó de regir."
        elif a.get("modificado") and not a.get("introducida_por"):
            fm["requiere_cotejo"] = True
            fm["nota_vigencia"] = "Texto modificado según las notas de la fuente; la fecha de inicio de esta versión no se individualizó."
        elif a.get("introducida_por") and not a.get("fecha_confirmada", True):
            fm["requiere_cotejo"] = True
            fm["nota_vigencia"] = f"Fecha de publicación de {a['introducida_por']} según las notas de la fuente, que no dicen desde cuándo rige."
        elif cfg.get("nota_vigencia"):
            fm["nota_vigencia"] = cfg["nota_vigencia"]
        if a.get("notas"):
            fm["notas_fuente"] = [x[:400] if i else x[:900] for i, x in enumerate(a["notas"][:15])]
        heading = f"Artículo {a['numero']}.- {a['titulo']}".rstrip(" .-")
        _escribir_articulo(norm_dir, fm, f"{heading}\n\n{a['texto']}".rstrip(), a["slug"], desde)
        n += 1
    return n


async def sumar(carpetas: list[str]) -> None:
    """Escribe solo esas normas del SPIJ en `corpus_full/vault/`, sin borrar ni regenerar las demás."""
    cfgs = [c for c in FULL_PE_NORMS if c["folder"] in carpetas]
    if faltan := set(carpetas) - {c["folder"] for c in cfgs}:
        raise SystemExit(f"No están en FULL_PE_NORMS: {', '.join(sorted(faltan))}")
    if con_tuo := [c["folder"] for c in cfgs if c.get("tuo_de") or c.get("sigue_a")]:
        raise SystemExit(f"Estas dependen de otra ley y necesitan la construcción completa: {', '.join(con_tuo)}")
    if not (CORPUS_DIR / "normas").exists():
        raise SystemExit(f"No existe {CORPUS_DIR}. Ejecuta primero el programa sin --solo.")
    listas = []
    for cfg in cfgs:  # primero se leen todas: si una falla, no se escribió nada
        partes = {h: await fetch_spij_full_text(h) for h in (cfg["spij"], *cfg.get("spij_partes", []))}
        extra = {"marcador_fin": cfg["marcador_fin"]} if cfg.get("marcador_fin") else {}
        listas.append((cfg, consolidar(texto_fuente(cfg, partes.__getitem__), date.fromisoformat(cfg["vig"]), cfg.get("marcador_cuerpo"), norma=cfg["norma_id"], **extra)))
    auditoria: list[dict] = []
    for cfg, arts in listas:
        destino = CORPUS_DIR / "normas" / cfg["folder"]
        if destino.exists():
            shutil.rmtree(destino)
        shutil.copytree(ROOT / "vault" / "normas" / cfg["folder"], destino)
        n, _ = escribir_norma_consolidada(cfg, arts, auditoria)
        print(f"{cfg['norma_id']}: {len(arts)} artículos, {n} versiones escritas.", flush=True)
    if errores := validate_vault(CORPUS_DIR, completo=True):
        print("\n".join(errores[:20]), file=sys.stderr)
        raise SystemExit(f"{len(errores)} errores de validación.")
    print("Listo. Falta compilar: iusgraph compile --vault corpus_full/vault")


async def main() -> None:
    # 1. Copiar núcleo curado de `vault/` a `corpus_full/vault/`
    if CORPUS_DIR.exists():
        shutil.rmtree(CORPUS_DIR)
    shutil.copytree(ROOT / "vault", CORPUS_DIR)
    # Aristas que solo resuelven contra el corpus completo (apuntan a artículos que no están en el núcleo curado)
    if (ROOT / "corpus_extra").exists():
        shutil.copytree(ROOT / "corpus_extra", CORPUS_DIR, dirs_exist_ok=True)

    # 2. Anotar `fecha_auditoria_fuente` en todas las normas de `corpus_full/vault/normas/*/norma.md`
    for norma_md in (CORPUS_DIR / "normas").glob("*/norma.md"):
        raw = norma_md.read_text(encoding="utf-8")
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            fm = yaml.safe_load(parts[1]) or {}
            fm.setdefault("fecha_auditoria_fuente", AUDIT_DATE)
            header = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
            norma_md.write_text(f"---\n{header}\n---\n{parts[2]}", encoding="utf-8")

    # 3. Consolidar por versiones (SPIJ) y segmentar fuentes externas
    total_added = 0
    tuo_fuentes: dict[str, dict[str, list[str]]] = {}  # folder -> {slug_dl: [ids de versiones del TUO]}
    aristas_derivadas: list[dict] = []
    auditoria: list[dict] = []
    for cfg in FULL_PE_NORMS:
        print(f"Procesando {cfg['norma_id']} ({cfg['spij']})...", flush=True)
        partes = {h: await fetch_spij_full_text(h) for h in (cfg["spij"], *cfg.get("spij_partes", []))}
        raw_text = texto_fuente(cfg, partes.__getitem__)
        extra = {"marcador_fin": cfg["marcador_fin"]} if cfg.get("marcador_fin") else {}
        arts = consolidar(raw_text, date.fromisoformat(cfg["vig"]), cfg.get("marcador_cuerpo"), norma=cfg["norma_id"], **extra)
        n, fuentes = escribir_norma_consolidada(cfg, arts, auditoria)
        tuo_fuentes[cfg["folder"]] = fuentes
        total_added += n
        print(f"  -> {len(arts)} artículos, {n} versiones escritas.", flush=True)
        if cfg.get("tuo_de"):
            aristas_derivadas += aristas_tuo(cfg, fuentes, tuo_fuentes.get(cfg.get("tuo_previo") or "", {}))
    for cfg in FULL_EXT_NORMS:
        print(f"Procesando {cfg['norma_id']} ({cfg['fuente']})...", flush=True)
        n = escribir_norma_externa(cfg)
        total_added += n
        print(f"  -> {n} artículos escritos.", flush=True)
    for archivo, pais in ARCHIVOS.items():
        for carpeta, cfg in cargar(ROOT / "fuentes" / f"{archivo}.yaml").items():
            r = regenerar(carpeta, cfg, copias_recientes(ROOT / "corpus_full" / "_fuentes", pais), CORPUS_DIR, ROOT / "vault")
            total_added += r["articulos"]
            print(f"{carpeta}: {r}", flush=True)
    if aristas_derivadas:
        escribir_aristas_derivadas(aristas_derivadas)
    (ROOT / "corpus_full" / "auditoria_vigencia.json").write_text(json.dumps(auditoria, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Auditoría de vigencia: {len(auditoria)} artículos curados difieren del texto vigente consolidado (ver corpus_full/auditoria_vigencia.json).")

    print(f"\nTotal artículos nuevos agregados: {total_added}", flush=True)
    errors = validate_vault(CORPUS_DIR, completo=True)
    if errors:
        print(f"[ERROR] {len(errors)} errores de validación:", file=sys.stderr)
        for e in errors[:20]:
            print("  -", e, file=sys.stderr)
        raise SystemExit(1)

    counts = compile_vault(CORPUS_DIR, ROOT / "dist")
    print("Compilación completa exitosa en dist/:", json.dumps(counts, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--solo"] and sys.argv[2:]:
        asyncio.run(sumar(sys.argv[2:]))
    elif sys.argv[1:]:
        raise SystemExit("Uso: python scripts/build_full_hf_corpus.py [--solo carpeta…]")
    else:
        asyncio.run(main())
