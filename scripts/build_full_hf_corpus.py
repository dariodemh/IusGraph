#!/usr/bin/env python3
"""Construye `corpus_full/` (ignorado por Git) con los artículos COMPLETOS del SPIJ + núcleo curado de `vault/`,
valida integridad, compila a `dist/` (Parquet + SQLite FTS5) y deja listo para publicar en Hugging Face Hub.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iusgraph.compiler import compile_vault  # noqa: E402
from iusgraph.consolidacion import consolidar  # noqa: E402
from iusgraph.fuentes_externas import (  # noqa: E402
    descargar_senado_co,
    descargar_url_oficial,
    segmentar_html_compilacion_co,
    segmentar_senado_co,
    segmentar_texto_plano,
)
from iusgraph.models import normalizar_texto, separar_notas_editoriales  # noqa: E402
from iusgraph.spij_ingest import ARTICULO_RE, slugify  # noqa: E402
from iusgraph.validator import validate_vault  # noqa: E402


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
#   marcador_cuerpo (inicio del cuerpo principal), marcador_fin (fin del texto articulado, p. ej. el primer ANEXO), cerrar_en (fecha de derogación de la norma: cierra versiones),
#   tuo_de (norma base que el TUO sistematiza), tuo_previo (folder del TUO anterior, para CONTINUA_EN).
FULL_PE_NORMS: list[dict] = [
    dict(folder="pe-const-1993", norma_id="pe/const/1993", spij="H682678", vig="1993-12-31", materias=["materia/constitucional", "materia/constitucional/regimen-economico"], marcador_fin=r"^DECLARACI[OÓ]N\s*$"),
    dict(folder="pe-ley-27444", norma_id="pe/ley/27444", spij="H805476", vig="2001-10-11", materias=["materia/administrativo", "materia/administrativo/procedimiento-sancionador"]),
    dict(folder="pe-ds-006-2026-jus", norma_id="pe/ds/006-2026-jus", spij="H1437910", vig="2026-05-01", materias=["materia/administrativo", "materia/administrativo/procedimiento-sancionador"], tuo_de="pe/ley/27444"),
    dict(folder="pe-dl-861", norma_id="pe/dl/861", spij="H772545", vig="1996-12-09", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia", "materia/administrativo/procedimiento-sancionador"]),
    dict(folder="pe-ds-020-2023-ef", norma_id="pe/ds/020-2023-ef", spij="H1340226", vig="2023-02-11", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia"], tuo_de="pe/dl/861"),
    dict(folder="pe-ley-26702", norma_id="pe/ley/26702", spij="H773064", vig="1996-12-10", materias=["materia/financiero/sistema-financiero"]),
    dict(folder="pe-ley-29571", norma_id="pe/ley/29571", spij="H682697", vig="2010-10-02", materias=["materia/consumidor"]),
    dict(folder="pe-ley-28587", norma_id="pe/ley/28587", spij="H896572", vig="2005-07-22", materias=["materia/consumidor/financiero", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-ley-26887", norma_id="pe/ley/26887", spij="H777285", vig="1998-01-01", materias=["materia/societario"]),
    dict(folder="pe-ley-29733", norma_id="pe/ley/29733", spij="H1034642", vig="2011-07-04", materias=["materia/datos-personales"]),
    dict(folder="pe-ds-016-2024-jus", norma_id="pe/ds/016-2024-jus", spij="H1390746", vig="2025-03-30", materias=["materia/datos-personales"]),
    dict(folder="pe-res-sbs-789-2018", norma_id="pe/res-sbs/789-2018", spij="H1201862", vig="2018-03-04", materias=["materia/financiero/lavado-activos"], marcador_fin=r"^Artículo 2\s*\.\s*- Los sujetos obligados en el marco de la norma aprobada"),
    # --- v0.3.1: Código Civil, libre competencia y competencia desleal
    dict(folder="pe-dl-295", norma_id="pe/dl/295", spij="H682684", vig="1984-11-14", materias=["materia/civil"], marcador_cuerpo=r"^T[IÍ]TULO PRELIMINAR\s*$", marcador_fin=r"^Art\.$"),
    dict(folder="pe-dl-1034", norma_id="pe/dl/1034", spij="H967427", vig="2008-07-25", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"]),
    dict(folder="pe-ds-030-2019-pcm", norma_id="pe/ds/030-2019-pcm", spij="H1228943", vig="2019-02-20", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"], cerrar_en="2024-10-12", tuo_de="pe/dl/1034"),
    dict(folder="pe-ds-111-2024-pcm", norma_id="pe/ds/111-2024-pcm", spij="H1388506", vig="2024-10-13", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"], tuo_de="pe/dl/1034", tuo_previo="pe-ds-030-2019-pcm"),
    dict(folder="pe-dl-1044", norma_id="pe/dl/1044", spij="H967537", vig="2008-07-27", materias=["materia/competencia-desleal"]),
    dict(folder="pe-dl-1075", norma_id="pe/dl/1075", spij="H967717", vig="2009-02-01", materias=["materia/propiedad-intelectual", "materia/propiedad-intelectual/propiedad-industrial"]),
    # --- v0.3.3: piloto de agentes (encabezados y fundamentos verificados contra el SPIJ; ver corpus_full/_piloto_swarm)
    dict(folder="pe-ds-011-2011-pcm", norma_id="pe/ds/011-2011-pcm", spij="H1025769", vig="2011-02-20", materias=["materia/consumidor"]),
    dict(folder="pe-res-sbs-3274-2017", norma_id="pe/res-sbs/3274-2017", spij="H1187362", vig="2017-11-01", materias=["materia/consumidor/financiero", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-dl-1033", norma_id="pe/dl/1033", spij="H967426", vig="2008-06-26", materias=["materia/administrativo", "materia/libre-competencia", "materia/competencia-desleal", "materia/consumidor", "materia/propiedad-intelectual"]),
    dict(folder="pe-ley-31112", norma_id="pe/ley/31112", spij="H1274329", vig="2021-06-14", materias=["materia/libre-competencia", "materia/libre-competencia/control-concentraciones"]),
    dict(folder="pe-ds-039-2021-pcm", norma_id="pe/ds/039-2021-pcm", spij="H1277995", vig="2021-06-14", materias=["materia/libre-competencia", "materia/libre-competencia/control-concentraciones"]),
    dict(folder="pe-ley-27693", norma_id="pe/ley/27693", spij="H824112", vig="2002-04-13", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-dl-1106", norma_id="pe/dl/1106", spij="H1053470", vig="2012-04-20", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-ley-30424", norma_id="pe/ley/30424", spij="H1151488", vig="2018-01-01", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-ds-002-2019-jus", norma_id="pe/ds/002-2019-jus", spij="H1225712", vig="2019-01-10", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-dl-822", norma_id="pe/dl/822", spij="H770838", vig="1996-05-24", materias=["materia/propiedad-intelectual"]),
    # --- v0.4.1: Títulos Valores, Registro de Sociedades (SUNARP) y Sistema Concursal (Ley 27809)
    dict(folder="pe-ley-27287", norma_id="pe/ley/27287", spij="H792056", vig="2000-10-17", materias=["materia/financiero/titulos-valores", "materia/financiero/sistema-financiero", "materia/consumidor/financiero"]),
    dict(folder="pe-res-sunarp-200-2001-sunarp-sn", norma_id="pe/res-sunarp/200-2001-sunarp-sn", spij="H811096", vig="2001-09-01", materias=["materia/societario"], marcador_cuerpo=r"^T[IÍ]TULO PRELIMINAR\s*$"),
    dict(folder="pe-ley-27809", norma_id="pe/ley/27809", spij="H830198", vig="2002-10-07", materias=["materia/concursal", "materia/societario"], marcador_cuerpo=r"^T[IÍ]TULO PRELIMINAR\s*$"),
    # --- v0.4.2: Fintech/Pagos, Mercado de Valores, Títulos Valores/Garantías e INDECOPI
    dict(folder="pe-ley-29440", norma_id="pe/ley/29440", spij="H997896", vig="2009-11-20", materias=["materia/financiero/sistemas-de-pago", "materia/mercado-valores", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0024-2022-bcrp", norma_id="pe/circular-bcrp/0024-2022-bcrp", spij="H1327503", vig="2022-10-08", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-ley-29985", norma_id="pe/ley/29985", spij="H1071370", vig="2013-01-18", materias=["materia/fintech", "materia/financiero/sistemas-de-pago", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-ds-090-2013-ef", norma_id="pe/ds/090-2013-ef", spij="H1078551", vig="2013-05-15", materias=["materia/fintech", "materia/financiero/sistemas-de-pago"]),
    dict(folder="pe-res-sbs-6283-2013", norma_id="pe/res-sbs/6283-2013", spij="H1088458", vig="2013-10-22", materias=["materia/fintech", "materia/financiero/sistemas-de-pago", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-du-013-2020", norma_id="pe/du/013-2020", spij="H1253513", vig="2020-01-24", materias=["materia/fintech", "materia/fintech/crowdfunding", "materia/mercado-valores", "materia/financiero/titulos-valores"]),
    dict(folder="pe-res-smv-045-2021-smv-02", norma_id="pe/res-smv/045-2021-smv-02", spij="H1282605", vig="2021-05-21", materias=["materia/fintech", "materia/fintech/crowdfunding", "materia/mercado-valores"], marcador_cuerpo=r"^TITULO I\s*$"),
    dict(folder="pe-res-sbs-2429-2021", norma_id="pe/res-sbs/2429-2021", spij="H1290117", vig="2022-02-01", materias=["materia/fintech", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-res-sbs-6523-2013", norma_id="pe/res-sbs/6523-2013", spij="H1089323", vig="2014-04-01", materias=["materia/financiero/sistemas-de-pago", "materia/consumidor/financiero", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-dl-862", norma_id="pe/dl/862", spij="H772546", vig="1996-12-26", materias=["materia/mercado-valores"]),
    dict(folder="pe-res-smv-005-2014-smv-01", norma_id="pe/res-smv/005-2014-smv-01", spij="H1098297", vig="2014-07-01", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia"]),
    dict(folder="pe-ley-30050", norma_id="pe/ley/30050", spij="H1081359", vig="2013-06-27", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia"]),
    dict(folder="pe-ley-29623", norma_id="pe/ley/29623", spij="H1020961", vig="2011-06-06", materias=["materia/financiero/titulos-valores", "materia/fintech"]),
    dict(folder="pe-ds-208-2015-ef", norma_id="pe/ds/208-2015-ef", spij="H1133209", vig="2015-07-27", materias=["materia/financiero/titulos-valores", "materia/fintech"]),
    dict(folder="pe-dl-1400", norma_id="pe/dl/1400", spij="H1215889", vig="2025-03-03", materias=["materia/financiero/titulos-valores", "materia/civil"]),
    dict(folder="pe-dl-1256", norma_id="pe/dl/1256", spij="H1169388", vig="2016-12-09", materias=["materia/libre-competencia/barreras-burocraticas", "materia/libre-competencia", "materia/administrativo"]),
    dict(folder="pe-dl-807", norma_id="pe/dl/807", spij="H770734", vig="1996-04-19", materias=["materia/administrativo", "materia/libre-competencia", "materia/consumidor", "materia/competencia-desleal", "materia/propiedad-intelectual"]),
    # --- v0.4.3: Criptoactivos/PSAV, UIF, Pasarelas de Pagos/Aceptación/Tarjetas/QR/SNP, BaaS y Ciberseguridad (Perú)
    dict(folder="pe-ds-006-2023-jus", norma_id="pe/ds/006-2023-jus", spij="H1355049", vig="2023-07-28", materias=["materia/fintech/criptoactivos", "materia/fintech", "materia/financiero/lavado-activos"]),
    dict(folder="pe-res-sbs-02648-2024", norma_id="pe/res-sbs/02648-2024", spij="H1381946", vig="2024-08-02", materias=["materia/fintech/criptoactivos", "materia/fintech", "materia/financiero/lavado-activos"]),
    dict(folder="pe-ley-29038", norma_id="pe/ley/29038", spij="H944396", vig="2007-06-13", materias=["materia/financiero/lavado-activos", "materia/financiero/sistema-financiero"]),
    dict(folder="pe-ds-020-2017-jus", norma_id="pe/ds/020-2017-jus", spij="H1190832", vig="2017-10-07", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-circular-bcrp-0026-2026-bcrp", norma_id="pe/circular-bcrp/0026-2026-bcrp", spij="H1453766", vig="2027-01-01", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0022-2025-bcrp", norma_id="pe/circular-bcrp/0022-2025-bcrp", spij="H1424013", vig="2026-04-01", materias=["materia/financiero/sistemas-de-pago", "materia/fintech", "materia/mercado-valores"]),
    dict(folder="pe-circular-bcrp-0027-2022-bcrp", norma_id="pe/circular-bcrp/0027-2022-bcrp", spij="H1330231", vig="2023-01-01", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0028-2026-bcrp", norma_id="pe/circular-bcrp/0028-2026-bcrp", spij="H1456814", vig="2026-11-07", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-circular-bcrp-0009-2024-bcrp", norma_id="pe/circular-bcrp/0009-2024-bcrp", spij="H1372843", vig="2024-03-27", materias=["materia/financiero/sistemas-de-pago", "materia/fintech"]),
    dict(folder="pe-res-sbs-01747-2026", norma_id="pe/res-sbs/01747-2026", spij="H1444747", vig="2026-12-30", materias=["materia/fintech", "materia/financiero/sistema-financiero", "materia/financiero/sistemas-de-pago"]),
    dict(folder="pe-res-sbs-504-2021", norma_id="pe/res-sbs/504-2021", spij="H1277430", vig="2021-07-01", materias=["materia/fintech", "materia/financiero/sistema-financiero", "materia/financiero/sistemas-de-pago", "materia/datos-personales"], marcador_fin=r"^Artículo Segundo\.- Modificar el Reglamento de Auditoría Interna"),
    # --- v0.4.4: Cooperativas (COOPAC), autorización SBS/SMV y fondos de inversión (solicitudes PRs #75-#76)
    dict(folder="pe-ds-001-2026-produce", norma_id="pe/ds/001-2026-produce", spij="H1429143", vig="2026-01-25", materias=["materia/financiero/sistema-financiero"]),
    dict(folder="pe-res-sbs-211-2021", norma_id="pe/res-sbs/211-2021", spij="H1275511", vig="2021-02-01", materias=["materia/financiero/sistema-financiero"], marcador_fin=r"^Artículo Segundo\.- Sustituir los artículos 6"),
    dict(folder="pe-res-sbs-0480-2019", norma_id="pe/res-sbs/0480-2019", spij="H1228100", vig="2019-02-08", materias=["materia/financiero/sistema-financiero"], marcador_fin=r"^ANEXO 1$"),
    dict(folder="pe-res-sbs-4977-2018", norma_id="pe/res-sbs/4977-2018", spij="H1223849", vig="2019-01-01", materias=["materia/financiero/sistema-financiero"]),
    dict(folder="pe-res-smv-029-2014-smv-01", norma_id="pe/res-smv/029-2014-smv-01", spij="H1117744", vig="2015-01-01", materias=["materia/mercado-valores", "materia/financiero/sistema-financiero"], marcador_fin=r"^ANEXO A$"),
    dict(folder="pe-res-smv-039-2016-smv-01", norma_id="pe/res-smv/039-2016-smv-01", spij="H1169920", vig="2017-01-01", materias=["materia/mercado-valores", "materia/financiero/sistema-financiero"], marcador_fin=r"^ANEXO A$"),
    dict(folder="pe-ds-008-2025-jus", norma_id="pe/ds/008-2025-jus", spij="H1404332", vig="2025-05-14", materias=["materia/financiero/lavado-activos", "materia/mercado-valores", "materia/financiero/sistema-financiero"]),
    # --- v0.4.5: Beneficiario Final, Delito de Terrorismo (LA/FT) y modificatorias citadas de LMV y Libre Competencia
    dict(folder="pe-dl-1372", norma_id="pe/dl/1372", spij="H1212958", vig="2018-08-03", materias=["materia/financiero/lavado-activos", "materia/societario"]),
    dict(folder="pe-dley-25475", norma_id="pe/dley/25475", spij="H754495", vig="1992-05-07", materias=["materia/financiero/lavado-activos"]),
    dict(folder="pe-ley-27649", norma_id="pe/ley/27649", spij="H820168", vig="2002-01-24", materias=["materia/mercado-valores"]),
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
]

# Erratas del SPIJ que cambian el sentido del articulado. Cada una se busca literal; si la fuente la corrige, la carga avisa
CORRECCIONES_FUENTE: dict[str, list[tuple[str, str]]] = {
    "H773064": [  # Ley 26702, art. 140: dice «Artículo modificado», pero solo transcribe el primer párrafo
        ("(*) Artículo modificado por el Artículo 3 del Decreto Legislativo N° 1313", "(*) Primer párrafo modificado por el Artículo 3 del Decreto Legislativo N° 1313"),
    ],
    "H811096": [  # Reglamento del Registro de Sociedades: el SPIJ numera dos veces el 138 y se salta el 139
        ("Articulo 138.- Retroactividad", "Articulo 139.- Retroactividad"),
    ],
}


EXT_DIR = ROOT / "corpus_full" / "_ext_cache"
# Normas no peruanas (fuente oficial descargada a _ext_cache/; ver docs de cada norma.md)
FULL_EXT_NORMS: list[dict] = [
    dict(folder="can-decision-608", norma_id="can/decision/608", jur="can", fuente="plano", archivos=["can-decision-608.txt"], vig="2005-04-04", marcador_inicio=r"^CAP[IÍ]TULO I\s*$", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"]),
    dict(folder="can-decision-486", norma_id="can/decision/486", jur="can", fuente="plano", archivos=["can-decision-486.txt"], vig="2000-12-01", marcador_inicio=r"^T[IÍ]TULO I\s*$", marcador_trans=r"^DISPOSICIONES TRANSITORIAS\s*$", materias=["materia/propiedad-intelectual", "materia/propiedad-intelectual/propiedad-industrial"],
         nota_vigencia="Art. 274: «La presente Decisión entrará en vigencia el 1° de diciembre de 2000». Texto original de 2000 (PDF oficial de la Comunidad Andina); no incorpora modificaciones posteriores."),
    dict(folder="cl-dl-211", norma_id="cl/dl/211", jur="cl", fuente="plano", archivos=["cl-dl-211.txt"], vig="2023-08-17", marcador_inicio=r"^T[IÍ]TULO I\s*$", marcador_trans=r"^Disposiciones transitorias", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"],
         nota_vigencia="Texto consolidado BCN LeyChile al 17-08-2023: se registra vigente desde esa versión; no se individualizó la fecha de cada modificación anterior."),
    dict(folder="co-ley-1340-2009", norma_id="co/ley/1340-2009", jur="co", fuente="senado", archivos=["co-ley-1340-2009.html"], vig="2009-07-24", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"]),
    dict(folder="co-decreto-2153-1992", norma_id="co/decreto/2153-1992", jur="co", fuente="senado", archivos=["co-decreto_2153_1992.html", "co-decreto_2153_1992_pr001.html"], vig="1992-12-31", materias=["materia/libre-competencia", "materia/libre-competencia/conductas-anticompetitivas"]),
    # --- v0.4.2: Expansión Colombia (Valores, Sistema Financiero, Títulos Valores, Competencia Desleal, Consumidor y Fintech/Pagos)
    dict(folder="co-ley-964-2005", norma_id="co/ley/964-2005", jur="co", fuente="senado", senado_slug="ley_0964_2005", vig="2005-07-08", materias=["materia/mercado-valores", "materia/mercado-valores/transparencia", "materia/administrativo/procedimiento-sancionador"]),
    dict(folder="co-ley-1328-2009", norma_id="co/ley/1328-2009", jur="co", fuente="senado", senado_slug="ley_1328_2009", vig="2009-07-15", materias=["materia/consumidor/financiero", "materia/financiero/sistema-financiero", "materia/mercado-valores"]),
    dict(folder="co-dl-663-1993", norma_id="co/dl/663-1993", jur="co", fuente="senado", senado_slug="estatuto_organico_sistema_financiero", vig="1993-04-05", materias=["materia/financiero", "materia/financiero/sistema-financiero", "materia/financiero/secreto-bancario"]),
    dict(folder="co-decreto-410-1971", norma_id="co/decreto/410-1971", jur="co", fuente="senado", senado_slug="codigo_comercio",
         paginas_explicitas=["codigo_comercio_pr019.html", "codigo_comercio_pr020.html", "codigo_comercio_pr021.html", "codigo_comercio_pr022.html", "codigo_comercio_pr023.html", "codigo_comercio_pr024.html", "codigo_comercio_pr025.html"],
         art_desde=619, art_hasta=821, vig="1972-01-01", materias=["materia/financiero/titulos-valores", "materia/financiero"],
         nota_vigencia="Código de Comercio de Colombia (Decreto 410 de 1971), Libro Tercero, Título III (De los Títulos Valores, arts. 619 a 821). Texto vigente según Secretaría del Senado."),
    dict(folder="co-ley-1231-2008", norma_id="co/ley/1231-2008", jur="co", fuente="senado", senado_slug="ley_1231_2008", vig="2008-10-17", materias=["materia/financiero/titulos-valores", "materia/fintech"]),
    dict(folder="co-ley-256-1996", norma_id="co/ley/256-1996", jur="co", fuente="senado", senado_slug="ley_0256_1996", vig="1996-01-18", materias=["materia/competencia-desleal"]),
    dict(folder="co-ley-1480-2011", norma_id="co/ley/1480-2011", jur="co", fuente="senado", senado_slug="ley_1480_2011", vig="2012-04-12", materias=["materia/consumidor"]),
    dict(folder="co-ley-1735-2014", norma_id="co/ley/1735-2014", jur="co", fuente="senado", senado_slug="ley_1735_2014", vig="2014-10-21", materias=["materia/fintech", "materia/financiero/sistemas-de-pago", "materia/financiero/sistema-financiero"]),
    dict(folder="co-ley-527-1999", norma_id="co/ley/527-1999", jur="co", fuente="senado", senado_slug="ley_0527_1999", vig="1999-08-21", materias=["materia/fintech", "materia/financiero/titulos-valores"]),
    # --- v0.4.3: Colombia Crowdfunding, Pasarelas/SPBV, Open Finance/Sandbox, Interoperabilidad Bre-B y Criptoactivos CARF/UIAF
    dict(folder="co-decreto-2555-2010", norma_id="co/decreto/2555-2010", jur="co", fuente="compilacion_co",
         url_oficial="https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=40032",
         archivos=["co-decreto-2555-2010.html"],
         prefijos_art=["2.17.", "2.35.7.", "2.35.8.", "2.35.9.", "2.35.10.", "2.41."],
         vig="2010-07-15",
         materias=["materia/fintech", "materia/fintech/crowdfunding", "materia/financiero/sistemas-de-pago", "materia/financiero/sistema-financiero", "materia/mercado-valores"],
         nota_vigencia="Texto consolidado vigente del Decreto 2555 de 2010 (Función Pública): Libro 17 (SPBV, adquirencia, agregadores/pasarelas), Libro 35 Títulos 7–10 (Sandbox SFC, Finanzas Abiertas, Ecosistemas Digitales) y Libro 41 (Financiación Colaborativa — Crowdfunding)."),
    dict(folder="co-res-dian-0227-2025", norma_id="co/res-dian/0227-2025", jur="co", fuente="compilacion_co",
         url_oficial="https://normograma.dian.gov.co/dian/compilacion/docs/resolucion_dian_0227_2025.htm",
         archivos=["co-res-dian-0227-2025.htm"],
         prefijos_art=["1.6.11."],
         vig="2026-01-01",
         materias=["materia/fintech/criptoactivos", "materia/fintech"],
         nota_vigencia="Resolución Única DIAN 000227 de 2025, Parte 1, Título 6, Capítulo 11 (arts. 1.6.11.1 a 1.6.11.11), adicionado por la Resolución DIAN 000240 del 24/12/2025 (Marco CARF de Criptoactivos OCDE, aplicable desde el año gravable 2026)."),
    dict(folder="co-ley-2294-2023", norma_id="co/ley/2294-2023", jur="co", fuente="compilacion_co",
         url_oficial="https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=209510",
         archivos=["co-ley-2294-2023.html"],
         arts_explicitos={"68", "88", "89", "94", "104"},
         vig="2023-05-19",
         materias=["materia/fintech", "materia/financiero/sistemas-de-pago", "materia/financiero/sistema-financiero"],
         nota_vigencia="Ley 2294 de 2023 (PND 2022–2026): artículos estructurales de sistemas de pagos, datos abiertos financieros, portabilidad e interoperabilidad obligatoria de SPBV inmediatos (Bre-B)."),
    dict(folder="co-ley-526-1999", norma_id="co/ley/526-1999", jur="co", fuente="senado", senado_slug="ley_0526_1999", vig="1999-08-12", materias=["materia/financiero/lavado-activos", "materia/fintech/criptoactivos"]),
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


async def fetch_spij_full_text(spij_id: str) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{spij_id}.txt"
    if cache_file.exists() and cache_file.stat().st_size > 1000:
        return cache_file.read_text(encoding="utf-8")

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command="node", args=[str(SPIJ_SERVER)])
    chunks: list[str] = []
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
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
    full_text = "".join(chunks)
    cache_file.write_text(full_text, encoding="utf-8")
    return full_text


# --------------------------------------------------------------------------------------------
# Escritura de versiones consolidadas (v0.3.1)
# --------------------------------------------------------------------------------------------
import difflib
import hashlib

VERSIONES: dict[str, dict[str, list[tuple[str, date, date | None, str]]]] = {}  # norma_id -> slug -> [(id, desde, hasta, estado)]
ULTIMAS: dict[str, dict[str, tuple[str, str, str]]] = {}  # norma_id -> slug -> (id última versión, título, texto normalizado)
_TEXTO_SEGUN_RE = re.compile(r"(?:\(|^)\s*Texto\s+seg[úu]n[^()]*(?:\([^()]*\)[^()]*)*\)", re.IGNORECASE | re.DOTALL | re.MULTILINE)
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
    "Ley N° 31988": (date(2026, 7, 28), "Reforma bicameral: «entró en vigor a partir de las elecciones generales de 2026»; "
                     "se registra desde la instalación del Congreso bicameral (28-07-2026)."),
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


def escribir_norma_consolidada(cfg: dict, arts: list, auditoria: list) -> tuple[int, dict[str, list[str]]]:
    norma_id, norm_dir = cfg["norma_id"], CORPUS_DIR / "normas" / cfg["folder"]
    vig = date.fromisoformat(cfg["vig"])
    cerrar = date.fromisoformat(cfg["cerrar_en"]) if cfg.get("cerrar_en") else None
    curados = _curados(norm_dir)
    registro = VERSIONES.setdefault(norma_id, {})
    fuentes: dict[str, list[str]] = {}
    n = 0
    vig_por_art = cfg.get("vigencia_por_articulo") or {}
    for art in arts:
        override = vig_por_art.get(art.slug)
        vig_art = date.fromisoformat(override[0]) if override else vig
        vs_in = list(art.versiones)
        if override and vs_in and vs_in[0].desde == vig:
            vs_in[0].desde = vig_art
            vs_in[0].nota_vigencia = override[1]
        versiones = _normalizar_versiones(vs_in, vig_art, cerrar)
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
            texto = re.sub(r"\n{3,}", "\n\n", texto).strip()
            if not texto:
                continue
            aid = f"{norma_id}/art/{art.slug}@{v.desde.isoformat()}"
            fm = {
                "entity_type": "articulo",
                "id": aid,
                "jurisdiccion": norma_id.split("/")[0],
                "norma_id": norma_id,
                "numero_articulo": _numero_visible(art.numero),
                "titulo_articulo": (art.titulo or _rotulo(art.numero)).strip(),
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
            heading = f"{_rotulo(art.numero).replace(' (dispositivo aprobatorio)', '')}.- {art.titulo}".rstrip(" .-")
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
        destino_versiones = VERSIONES.get(base_norma, {}).get(base_slug, [])
        for aid in ids:
            fecha = date.fromisoformat(aid.split("@")[1])
            dest = next((d for d in destino_versiones if d[1] <= fecha and (d[2] is None or d[2] >= fecha)), None)
            dest = dest or (destino_versiones[-1] if destino_versiones else None)
            if dest:
                out.append({"origen_id": aid, "destino_id": dest[0], "tipo": "SISTEMATIZA_TUO",
                            "justificacion": f"El art. {aid.split('/art/')[1].split('@')[0]} del TUO ({tuo}) sistematiza el art. {base_slug} del Decreto Legislativo base, según la nota oficial «Texto según …» del propio TUO.",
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
    if cfg.get("senado_slug"):
        archivos = descargar_senado_co(
            cfg["senado_slug"],
            EXT_DIR,
            max_paginas=int(cfg.get("max_paginas") or 80),
            paginas_explicitas=cfg.get("paginas_explicitas"),
        )
    elif cfg.get("url_oficial") and cfg.get("archivos"):
        archivos = [descargar_url_oficial(cfg["url_oficial"], EXT_DIR / cfg["archivos"][0])]
    else:
        archivos = [EXT_DIR / f for f in cfg["archivos"]]
    if cfg["fuente"] == "senado":
        arts = segmentar_senado_co(
            [f.read_text(encoding="latin-1", errors="replace") for f in archivos],
            art_desde=cfg.get("art_desde"),
            art_hasta=cfg.get("art_hasta"),
        )
    elif cfg["fuente"] == "compilacion_co":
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
        if a["estado"] != "VIGENTE" or not a["texto"].strip():
            continue
        fm = {
            "entity_type": "articulo",
            "id": f"{cfg['norma_id']}/art/{a['slug']}@{vig}",
            "jurisdiccion": cfg["jur"],
            "norma_id": cfg["norma_id"],
            "numero_articulo": a["numero"],
            "titulo_articulo": a["titulo"] or f"Artículo {a['numero']}",
            "vigente_desde": vig,
            "vigente_hasta": None,
            "estado": "VIGENTE",
            "materias": cfg["materias"],
            "consolidacion": f"{cfg['fuente']}-automatica",
        }
        if a.get("ruta_estructural"):
            fm["ruta_estructural"] = a["ruta_estructural"]
        if a.get("orden_documento") is not None:
            fm["orden_documento"] = a["orden_documento"]
        if a.get("modificado"):
            fm["requiere_cotejo"] = True
            fm["nota_vigencia"] = "Texto modificado según las notas de la fuente; la fecha de inicio de esta versión no se individualizó."
        elif cfg.get("nota_vigencia"):
            fm["nota_vigencia"] = cfg["nota_vigencia"]
        if a.get("notas"):
            fm["notas_fuente"] = [x[:400] for x in a["notas"][:15]]
        heading = f"Artículo {a['numero']}.- {a['titulo']}".rstrip(" .-")
        _escribir_articulo(norm_dir, fm, f"{heading}\n\n{a['texto']}", a["slug"], date.fromisoformat(vig))
        n += 1
    return n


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
        raw_text = await fetch_spij_full_text(cfg["spij"])
        extra = {"marcador_fin": cfg["marcador_fin"]} if cfg.get("marcador_fin") else {}
        for viejo, nuevo in CORRECCIONES_FUENTE.get(cfg["spij"], []):
            if raw_text.count(viejo) != 1:
                raise SystemExit(f"{cfg['norma_id']}: la corrección ya no encaja en la fuente; revísala: {viejo[:80]}")
            raw_text = raw_text.replace(viejo, nuevo)
        arts = consolidar(raw_text, date.fromisoformat(cfg["vig"]), cfg.get("marcador_cuerpo"), **extra)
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
    asyncio.run(main())
