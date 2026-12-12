"""Visor web interactivo de IusGraph (modo servidor local + exportador 100% estático para web/Cloudflare/HF Spaces)."""

from __future__ import annotations

import json
import sqlite3
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .models import nivel_normativo


def build_web_snapshot(db_path: Path, max_article_chars: int = 2200) -> dict[str, Any]:
    """Exporta un snapshot JSON compacto de `iusgraph.db` para el visor interactivo."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta").fetchall()}
    materias = [dict(r) for r in conn.execute("SELECT id, nombre, padre_id FROM materias ORDER BY id").fetchall()]
    normas = []
    for r in conn.execute(
        "SELECT id, jurisdiccion, titulo, tipo_dispositivo, rango_jerarquico, vigente_desde, vigente_hasta, "
        "estado, fecha_ultima_modificacion, ultima_norma_modificatoria_id, fecha_auditoria_fuente, materias_json, payload_json "
        "FROM normas ORDER BY jurisdiccion, rango_jerarquico, id"
    ).fetchall():
        p = json.loads(r["payload_json"] or "{}")
        normas.append(
            {
                "id": r["id"],
                "jurisdiccion": r["jurisdiccion"],
                "titulo": r["titulo"],
                "nombre_corto": p.get("nombre_corto"),
                "nivel": nivel_normativo({**p, "id": r["id"], "jurisdiccion": r["jurisdiccion"],
                                          "tipo_dispositivo": r["tipo_dispositivo"], "rango_jerarquico": r["rango_jerarquico"]}),
                "tuo_de": p.get("tuo_de"),
                "fundamentos_externos": p.get("fundamentos_externos") or [],
                "tipo_dispositivo": r["tipo_dispositivo"],
                "rango_jerarquico": r["rango_jerarquico"],
                "vigente_desde": r["vigente_desde"],
                "vigente_hasta": r["vigente_hasta"],
                "estado": r["estado"],
                "fecha_ultima_modificacion": r["fecha_ultima_modificacion"],
                "ultima_norma_modificatoria_id": r["ultima_norma_modificatoria_id"],
                "fecha_auditoria_fuente": r["fecha_auditoria_fuente"],
                "fuente_oficial": p.get("fuente_oficial"),
                "id_spij": p.get("id_spij"),
                "id_suin": p.get("id_suin"),
                "materias": json.loads(r["materias_json"] or "[]"),
                "resumen": (p.get("contenido_md") or "")[:900],
            }
        )

    articulos = []
    for r in conn.execute(
        "SELECT id, jurisdiccion, norma_id, numero_articulo, titulo_articulo, vigente_desde, vigente_hasta, "
        "estado, materias_json, contenido_md FROM articulos ORDER BY norma_id, numero_articulo"
    ).fetchall():
        articulos.append(
            {
                "id": r["id"],
                "jurisdiccion": r["jurisdiccion"],
                "norma_id": r["norma_id"],
                "numero_articulo": r["numero_articulo"],
                "titulo_articulo": r["titulo_articulo"],
                "vigente_desde": r["vigente_desde"],
                "vigente_hasta": r["vigente_hasta"],
                "estado": r["estado"],
                "materias": json.loads(r["materias_json"] or "[]"),
                "contenido_md": (r["contenido_md"] or "")[:max_article_chars],
            }
        )

    aristas = [
        dict(r)
        for r in conn.execute(
            # Las aristas intra-norma derivadas no se dibujan en el grafo de normas (irán al panel de articulado, Fase 2)
            "SELECT id, origen_id, destino_id, tipo, nivel_confianza, justificacion, ancla_texto, ancla_en, fuerza, "
            "alcance, vigencia_historica, json_extract(payload_json, '$.via') AS via FROM aristas "
            "WHERE NOT (alcance = 'intra_norma' AND derivada = 1) AND estado = 'activa' ORDER BY id"
        ).fetchall()
    ]
    antinomias = []
    for r in conn.execute(
        "SELECT id, titulo, norma_a_id, norma_b_id, tipo_antinomia, prevalece_id, estado, criterios_json, payload_json "
        "FROM antinomias ORDER BY id"
    ).fetchall():
        p = json.loads(r["payload_json"] or "{}")
        antinomias.append(
            {
                "id": r["id"],
                "titulo": r["titulo"],
                "norma_a_id": r["norma_a_id"],
                "norma_b_id": r["norma_b_id"],
                "tipo_antinomia": r["tipo_antinomia"],
                "prevalece_id": r["prevalece_id"],
                "estado": r["estado"],
                "criterios": json.loads(r["criterios_json"] or "[]"),
                "analisis_md": p.get("contenido_md") or "",
            }
        )
    conn.close()

    return {
        "meta": meta,
        "counts": {
            "materias": len(materias),
            "normas": len(normas),
            "articulos": len(articulos),
            "aristas": len(aristas),
            "antinomias": len(antinomias),
        },
        "materias": materias,
        "normas": normas,
        "articulos": articulos,
        "aristas": aristas,
        "antinomias": antinomias,
    }


VIEWER_HTML = r"""<!DOCTYPE html>
<html lang="es" data-theme="concreto">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>IUSGRAPH</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,300..900&display=swap" rel="stylesheet">
<script src="https://cdnjs.cloudflare.com/ajax/libs/cytoscape/3.30.2/cytoscape.min.js"></script>
<style>
/* Concreto visto: superficies de hormigón, losas oscuras que cargan la estructura, color solo para codificar datos
   (jurisdicción) o para alertar (antinomia). Sin sombras, sin radios, sin degradados. */
:root{--bg:#C3C0B9;--panel:#DDDBD5;--act:#CDCAC3;--ink:#121211;--sec:#4F4D48;--line:rgba(18,18,17,.2);--slab:#262624;--onslab:#DDDBD5;
 --pe:#C0182B;--co:#E0B000;--cl:#1D4FA3;--mila:#00747C;--can:#1F7A45;--anti:#E2231A;
 --sans:'Archivo',Arial,sans-serif;--code:ui-monospace,Consolas,monospace}
[data-theme=noche]{--bg:#1B1B1A;--panel:#232321;--act:#2F2F2C;--ink:#EAE8E3;--sec:#A29F98;--line:rgba(234,232,227,.18);--slab:#8D8A83;--onslab:#151514;
 --pe:#F0445A;--co:#F2C232;--cl:#6E98E6;--mila:#2FB3B9;--can:#4FB879;--anti:#FF4A3D}
*{box-sizing:border-box;margin:0;padding:0;border-radius:0}
html,body{height:100%}
body{background:var(--bg);color:var(--ink);font:14px/1.45 var(--sans);display:grid;grid-template-rows:64px 46px 1fr;height:100vh;overflow:hidden;font-variant-numeric:tabular-nums}
button,input{font:inherit;color:inherit;background:none;border:0;outline:0}
button{cursor:pointer}
:focus-visible{outline:3px solid var(--ink);outline-offset:-3px}
header{display:flex;align-items:stretch;background:var(--slab);color:var(--onslab)}
.brand svg{fill:currentColor;flex:none}
.brand{display:flex;align-items:center;gap:12px;padding:0 22px;font:900 26px/1 var(--sans);font-stretch:125%;letter-spacing:-.02em;border-right:3px solid var(--bg)}
.counts{display:flex;align-items:center;gap:26px;flex:1;padding:0 22px;font:500 14px var(--sans);white-space:nowrap;overflow:hidden}
.counts b{font:800 20px var(--sans);font-stretch:110%;margin-right:5px}
.counts .x b{color:var(--anti)}
#theme{padding:0 22px;border-left:3px solid var(--bg);font:600 13px var(--sans);color:var(--onslab);opacity:.7}#theme:hover{opacity:1}
.ctl{display:flex;background:var(--panel);border-bottom:3px solid var(--ink)}
.ctl>*{border-right:1px solid var(--line);height:43px}
#q{flex:1;min-width:120px;padding:0 18px;font:500 15px var(--sans)}
#q::placeholder{color:var(--sec)}
.seg{display:flex}.seg button{padding:0 15px;font:700 13px var(--sans);border-right:1px solid var(--line)}.seg button:last-child{border:0}
.seg button.on,.tabs button.on{background:var(--ink);color:var(--panel)}
.ctl label{display:flex;align-items:center;gap:8px;padding:0 14px;font:500 13px var(--sans);color:var(--sec)}
#date{font:600 13px var(--sans);color:var(--ink);color-scheme:light}
[data-theme=noche] #date{color-scheme:dark}
#clear{padding:0 20px;font:600 13px var(--sans);border-right:0}#clear:hover,.tools button:hover{background:var(--act)}
main{display:grid;grid-template-columns:330px 1fr 440px;min-height:0}
aside,#ins{min-height:0;background:var(--panel);display:flex;flex-direction:column}
aside{border-right:3px solid var(--ink)}
.tabs{display:grid;grid-template-columns:repeat(3,1fr);border-bottom:3px solid var(--ink);font:700 13px var(--sans)}
.tabs button{height:40px;border-right:1px solid var(--line)}.tabs button:last-child{border:0}
#list{overflow:auto;flex:1}
.row{display:grid;grid-template-columns:44px 1fr;gap:12px;padding:11px 14px;border-bottom:1px solid var(--line);cursor:pointer}
.row:hover{background:var(--act)}.row.on{background:var(--ink);color:var(--panel)}.row.on .m{color:inherit;opacity:.7}
.jc{font:800 11px/1 var(--sans);color:#fff;text-align:center;padding:5px 0;align-self:start}
.t{font:600 14px/1.3 var(--sans);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.m{font:400 12px var(--sans);color:var(--sec);margin-top:3px}
.more{padding:12px 14px;font:500 13px var(--sans);color:var(--sec)}
#stage{position:relative;min-width:0;background:var(--bg) repeating-linear-gradient(180deg,transparent 0 55px,var(--line) 55px 56px)}
#cy{position:absolute;inset:0}
.tools{position:absolute;top:14px;right:14px;display:flex;border:3px solid var(--ink);background:var(--panel);font:700 12px var(--sans);z-index:2}
.tools button{height:32px;padding:0 12px;border-right:1px solid var(--line)}.tools button:last-child{border:0}.tools button.on{background:var(--ink);color:var(--panel)}
.legend{position:absolute;left:14px;bottom:14px;display:flex;gap:16px;padding:8px 12px;background:var(--panel);border:3px solid var(--ink);font:700 12px var(--sans);z-index:2}
.legend i{display:inline-block;width:12px;height:12px;margin-right:6px;vertical-align:-2px}
#ins{border-left:3px solid var(--ink);overflow:auto}#ins>*{flex-shrink:0}
.ih{padding:22px 24px 20px;border-bottom:3px solid var(--ink)}
.kick{font:600 13px var(--sans);color:var(--sec);margin-bottom:8px}
.ih h2{font:800 25px/1.12 var(--sans);font-stretch:96%;letter-spacing:-.015em}
.back{display:block;width:100%;text-align:left;padding:12px 24px;border-bottom:1px solid var(--line);font:600 13px var(--sans)}.back:hover{background:var(--act)}
table.kv{width:100%;border-collapse:collapse;font:400 13px/1.45 var(--sans)}
.kv th,.kv td{padding:8px 24px 8px 0;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.kv th{padding-left:24px;width:34%;font-weight:500;color:var(--sec)}.kv th.j{width:auto;white-space:nowrap}
.kv td{word-break:break-word;font-weight:500}.kv a,.lk{color:var(--ink);text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:3px;cursor:pointer}
.kv code,.id{font:12px var(--code)}
h3{font:800 16px var(--sans);padding:20px 24px 10px;border-top:3px solid var(--ink);display:flex;justify-content:space-between;align-items:baseline}
h3 span:last-child{font-weight:600;color:var(--sec)}
.sum{font:400 15px/1.6 var(--sans);padding:0 24px 20px}
.rel{padding:22px 24px 20px;border-bottom:3px solid var(--ink)}
.rel .end{font:800 20px/1.2 var(--sans);cursor:pointer}.rel .end:hover{text-decoration:underline}
.rel .sub{font:400 13px/1.4 var(--sans);color:var(--sec);margin-top:4px}
.rel .verb{font:800 14px var(--sans);margin:14px 0;padding:7px 12px;background:var(--ink);color:var(--panel);display:inline-block}
.nace{margin:0 24px 12px;padding:10px 14px;border-left:6px solid var(--ink);background:var(--act);font:600 14px/1.4 var(--sans);cursor:pointer}
.nace:hover{background:var(--bg)}
.nace .v{display:block;font:500 12px var(--sans);color:var(--sec);margin-bottom:3px}
.nace q{quotes:none;display:block;margin-top:6px;font:400 13.5px/1.5 var(--sans);color:var(--sec)}.nace.ext{cursor:default;border-left:6px solid var(--sec);background:none;outline:1px dashed var(--sec);outline-offset:-1px}
.quote{margin:0 24px 20px;padding:12px 16px;border-left:6px solid var(--ink);font:400 16px/1.55 var(--sans);background:var(--act)}
.quote .src{display:block;font:500 12px var(--sans);color:var(--sec);margin-bottom:6px}
.hint{font:400 14px/1.5 var(--sans);color:var(--sec);padding:0 24px 16px}
.prose{font:400 16px/1.7 var(--sans);padding:24px 30px 44px;max-width:66ch}
.prose p,.sum p{margin-bottom:.9em}.prose h4{font:800 15px var(--sans);margin:1.3em 0 .5em}.prose ul{padding-left:1.2em;margin-bottom:.9em}
#aq{display:block;width:calc(100% - 48px);margin:0 24px 8px;padding:8px 0;border-bottom:2px solid var(--ink);font:500 14px var(--sans)}
#aq::placeholder{color:var(--sec)}
.mini{display:grid;grid-template-columns:minmax(76px,auto) 1fr;gap:10px;padding:7px 24px;border-bottom:1px solid var(--line);font:600 13px var(--sans);cursor:pointer}
.mini:hover{background:var(--act)}.mini.rl{grid-template-columns:160px 1fr}.mini span:last-child{font-weight:400;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#al{max-height:280px;overflow:auto}
.vs{display:grid;grid-template-columns:1fr 1fr;border-bottom:3px solid var(--ink)}
.vs>div{padding:16px 18px 18px 24px;cursor:pointer}.vs>div:first-child{border-right:3px solid var(--ink)}.vs>div:hover{background:var(--act)}
.vs .t{-webkit-line-clamp:4;margin-top:6px}.vs .p{margin-top:10px;display:inline-block;padding:3px 8px;font:800 12px var(--sans);background:var(--anti);color:#fff}
.crit{padding:0 24px 16px;font:400 13px/1.6 var(--sans);list-style:none}.crit li{border-bottom:1px solid var(--line);padding:6px 0}
@media(max-width:1180px){main{grid-template-columns:290px 1fr;grid-template-rows:1fr 46vh}#ins{grid-column:1/-1;border-left:0;border-top:3px solid var(--ink)}body{overflow:auto;height:auto;min-height:100vh}main{height:calc(100vh - 110px + 46vh)}}
@media(max-width:760px){.counts span:nth-child(n+3){display:none}.brand{font-size:20px}.ctl{flex-wrap:wrap;height:auto}.ctl>*{border-bottom:1px solid var(--line)}#q{flex-basis:100%}body{grid-template-rows:56px auto auto}main{grid-template-columns:1fr;grid-template-rows:40vh 58vh auto;height:auto}#stage{border-top:3px solid var(--ink)}.legend{display:none}}
</style>
</head>
<body>
<header>
  <div class="brand"><svg width="24" height="24" viewBox="0 0 16 16" aria-hidden="true"><rect x="0" y="1" width="16" height="3"/><rect x="2" y="5" width="12" height="3"/><rect x="4.5" y="9" width="7" height="2.5"/><rect x="7" y="12" width="2" height="4"/></svg>IusGraph</div>
  <div class="counts" id="counts"></div>
  <button id="theme"></button>
</header>
<div class="ctl">
  <input id="q" placeholder="Buscar norma, artículo o número" autocomplete="off">
  <div class="seg" id="seg"><button data-j="todas" class="on">Todas</button><button data-j="pe">PE</button><button data-j="co">CO</button><button data-j="cl">CL</button><button data-j="mila">MILA</button><button data-j="can">CAN</button></div>
  <label>Vigente al <input type="date" id="date"></label>
  <button id="clear">Limpiar</button>
</div>
<main>
  <aside><div class="tabs" id="tabs"><button data-tab="normas" class="on">Normas</button><button data-tab="articulos">Artículos</button><button data-tab="antinomias">Antinomias</button></div><div id="list"></div></aside>
  <section id="stage">
    <div id="cy"></div>
    <div class="tools"><button data-a="niv" class="on" title="Cada norma en el piso de su nivel: derecho comunitario, Constitución, leyes, reglamentos, resoluciones">Niveles</button><button data-a="cose" title="Agrupa las normas por sus relaciones">Red</button><button data-a="fit">Ajustar</button><button data-a="in" aria-label="Acercar">+</button><button data-a="out" aria-label="Alejar">−</button></div>
    <div class="legend"><span><i style="background:var(--pe)"></i>Perú</span><span><i style="background:var(--co)"></i>Colombia</span><span><i style="background:var(--cl)"></i>Chile</span><span><i style="background:var(--mila)"></i>MILA</span><span><i style="background:var(--can)"></i>CAN</span></div>
  </section>
  <div id="ins"></div>
</main>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const nz=s=>String(s??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
const css=v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const jk=j=>{j=String(j||'').toLowerCase();return['pe','co','cl','mila','can'].includes(j)?j:''};
const jcol=j=>jk(j)?`var(--${jk(j)})`:'var(--sec)';
const fmt=n=>Number(n||0).toLocaleString('en-US');
const per=x=>`${x.vigente_desde||'—'}${x.vigente_hasta?' / '+x.vigente_hasta:''}`;
const MAT=new Map(),N=new Map(),A=new Map(),X=new Map(),E=new Map(),ART=new Map(),G=new Map();
let D,cy,S={tab:'normas',j:'todas',q:'',date:'',sel:null};
const AB={decreto:'DEC',ley:'LEY',resolucion:'RES',legislativo:'LEG',supremo:'SUP',circular:'CIRC',codigo:'COD',constitucion:'CONST',const:'CONST',reglamento:'REG',acuerdo:'ACU',externa:'EXT',organica:'ORG',estatutaria:'EST',ds:'DS',dl:'DL',ncg:'NCG',res:'RES',sbs:'SBS',smv:'SMV',conasev:'CONASEV',mou:'MOU',de:'',del:'',la:'',el:'',y:''};
function short(id,j){
  const m=String(id).match(/^(pe|co|cl|mila|can)[-_:./]/i),J=(jk(j)||(m?m[1]:'')).toUpperCase();
  const a=[],n=[];String(id).slice(m?m[0].length:0).split(/[-_.\s/]+/).filter(Boolean).forEach(x=>{const k=nz(x);if(/\d/.test(x))n.push(x.toUpperCase());else if(k in AB){AB[k]&&a.push(AB[k])}else a.push(x.slice(0,4).toUpperCase())});
  return(J+' · '+[a.slice(0,2).join(' '),n.join('-')].filter(Boolean).join(' ')).slice(0,30);
}
// Vocabulario de relaciones en lenguaje jurídico llano: [verbo, qué significa]
const TIPOS={
 REMITE_A:['remite a','La disposición de origen envía expresamente a la de destino para completar su regulación: para aplicarla hay que leer también la de destino.'],
 APLICA_SUPLETORIAMENTE:['se aplica supletoriamente a','La disposición de origen rige en todo lo que la de destino no regula expresamente.'],
 EXCEPCIONA:['establece una excepción a','La disposición de origen excluye ciertos supuestos de la regla de destino.'],
 DESARROLLA:['desarrolla','La disposición de origen concreta o detalla lo que establece la de destino (por ejemplo, una ley que desarrolla un derecho constitucional).'],
 SE_FUNDAMENTA_EN:['se dicta al amparo de','De dónde nace la norma de origen: invoca en su encabezado a la de destino como el fundamento que le permite dictarse (competencia constitucional, delegación de facultades, atribución legal o norma comunitaria que complementa).'],
 REGLAMENTA:['reglamenta','Norma reglamentaria que desarrolla la ley de destino por mandato o habilitación de esta.'],
 MODIFICA:['modifica','La norma de origen cambió el texto de la de destino.'],
 DEROGA_EXPRESAMENTE:['deroga expresamente','La norma de origen dejó sin efecto, de forma expresa, a la de destino.'],
 DEROGA_TACITAMENTE:['deroga tácitamente','La norma de origen es incompatible con la de destino o regula íntegramente su materia; la de destino dejó de regir.'],
 SISTEMATIZA_TUO:['sistematiza (TUO)','Texto Único Ordenado: compila en un solo texto la ley de destino con sus modificaciones. No crea derecho nuevo.'],
 CONTINUA_EN:['continúa en','La norma de origen fue reemplazada íntegramente; esta disposición sigue regulada en la de destino (posiblemente con otro número).'],
 RENUMERADO_COMO:['fue renumerado como','La misma disposición cambió de número en un nuevo texto ordenado.'],
 EQUIVALENTE_FUNCIONAL:['equivale funcionalmente a','Cumple la misma función en otra jurisdicción. Sirve para comparar; no significa que los textos sean idénticos.'],
 ARMONIZA_CON:['armoniza con','Ambas normas adoptan reglas compatibles por un compromiso de integración.'],
 IMPLEMENTA_ACUERDO:['implementa','La norma ejecuta un acuerdo o compromiso internacional o regional.'],
 INCORPORA:['incorpora','La norma de origen añadió la disposición de destino.'],
 DECLARA_INCONSTITUCIONAL:['declara inconstitucional','Sentencia que expulsa la disposición de destino del ordenamiento.'],
 INTERPRETA:['interpreta','Fija el sentido en que debe entenderse la disposición de destino.'],
 FIJA_PRECEDENTE:['fija precedente sobre','La sentencia establece una regla vinculante sobre la disposición de destino.'],
 DEFINE_TERMINO:['define un término de','La disposición de origen define un término que emplea la de destino.'],
 MODULA_APLICACION:['modula la aplicación de','Condiciona cuándo o cómo se aplica la disposición de destino (vigencia, suspensión, régimen transitorio).'],
 DELIMITA_AMBITO:['delimita el ámbito de','Precisa a quiénes o a qué supuestos se aplica la disposición de destino.'],
 ENCARGA_REGLAMENTACION:['encarga reglamentar','Ordena dictar normas reglamentarias sobre la materia de destino.'],
 CITA:['cita','Menciona la disposición de destino sin establecer una relación normativa más fuerte.'],
 REITERA:['reitera','Repite el criterio de la de destino.'],
 APARTA_PRECEDENTE:['se aparta de','Se aparta del criterio fijado en la de destino.'],
 CONDICIONA_INTERPRETACION:['condiciona la interpretación de','Declara que la disposición de destino solo es válida entendida en cierto sentido.'],
 INAPLICA_CONTROL_DIFUSO:['inaplica (control difuso)','Un juez dejó de aplicar la disposición de destino en un caso concreto por incompatibilidad constitucional.'],
 ANTINOMIA:['antinomia con','Conflicto normativo entre ambas disposiciones.']};
const verbo=t=>(TIPOS[String(t||'').toUpperCase()]||[String(t||'').toLowerCase().replace(/_/g,' ')])[0];
const CONF={verificado_humano:'Verificada por una persona',parser:'Detectada automáticamente desde el texto oficial (sin revisión humana)',llm:'Propuesta por un agente de IA (pendiente de revisión humana)'};
// 'Art. 5' para artículos; las disposiciones complementarias llevan su propio nombre
const an=x=>{x=String(x??'');return/^\d|^[IVXLCDM]+\b|^[ÚU]nico/.test(x)?'art. '+x:x};
const AN=x=>{const t=an(x);return t[0].toUpperCase()+t.slice(1)};
const nm=id=>{const n=N.get(id);return n?(n.nombre_corto||n.titulo||id):id};
const lbl=id=>{const a=A.get(id);if(a)return `${nm(a.norma_id)}, ${an(a.numero_articulo)}`;if(N.has(id))return nm(id);const m=String(id||'').match(/^(.*)\/art\/([^@]+)@/);return m?`${nm(m[1])}, ${an(m[2])}`:String(id||'')};
const live=x=>!S.date||((!x.vigente_desde||x.vigente_desde<=S.date)&&(!x.vigente_hasta||x.vigente_hasta>=S.date));
const pass=(x,j,txt)=>(S.j==='todas'||jk(j)===S.j)&&live(x)&&(!S.q||nz(txt).includes(S.q));
const normOf=id=>N.has(id)?id:(A.get(id)?.norma_id||(String(id||'').includes('/art/')?String(id).split('/art/')[0]:id));
function md(s){
  s=String(s||'').replace(/\[\[[^\]|]+\|([^\]]+)\]\]/g,'$1').replace(/\[\[([^\]]+)\]\]/g,'$1');
  return esc(s).split(/\n{2,}/).map(b=>{b=b.trim();if(!b)return'';const h=b.match(/^#{1,6}\s+(.*)/);if(h)return`<h4>${h[1]}</h4>`;
    if(/^[-*]\s/.test(b))return'<ul>'+b.split('\n').map(l=>`<li>${l.replace(/^[-*]\s+/,'')}</li>`).join('')+'</ul>';return`<p>${b.replace(/\n/g,'<br>')}</p>`}).join('')
    .replace(/\*\*(.+?)\*\*/g,'<b>$1</b>').replace(/(^|[^*])\*([^*\n]+)\*/g,'$1<i>$2</i>');
}
function style(){
  const c={ink:css('--ink'),bg:css('--bg'),sec:css('--sec'),anti:css('--anti'),slab:css('--slab'),onslab:css('--onslab'),pe:css('--pe'),co:css('--co'),cl:css('--cl'),mila:css('--mila'),can:css('--can')};
  const lbl={label:'data(verbo)','font-family':'Archivo','font-weight':700,'font-size':10,color:c.ink,'text-background-color':c.bg,'text-background-opacity':1,'text-background-padding':3,'text-rotation':'autorotate',opacity:1};
  return[
    {selector:'node',style:{width:22,height:22,shape:'rectangle','background-color':e=>c[e.data('j')]||c.sec,'border-width':2,'border-color':c.ink,label:'data(label)','font-family':'Archivo','font-weight':600,'font-size':12,color:c.ink,'text-valign':'bottom','text-margin-y':6,'text-wrap':'wrap','text-max-width':170,'text-background-color':c.bg,'text-background-opacity':.92,'text-background-padding':2,'text-background-shape':'rectangle','overlay-opacity':0}},
    {selector:'edge',style:{width:1.3,'line-color':c.sec,'target-arrow-color':c.sec,'target-arrow-shape':'triangle','arrow-scale':.8,'curve-style':'bezier',label:'',opacity:.7,'overlay-opacity':0}},
    // De dónde nace: fundamento, reglamento y TUO son la estructura que carga; se dibujan como vigas
    {selector:'edge.deriva',style:{width:3,'line-color':c.ink,'target-arrow-color':c.ink,opacity:.85}},
    {selector:'edge.anti',style:{'line-color':c.anti,'target-arrow-shape':'none','line-style':'dashed','line-dash-pattern':[8,4],width:3,opacity:1}},
    {selector:'edge.show,edge.hl,edge:selected',style:lbl},
    {selector:'node.focus',style:{width:30,height:30,'border-width':4,'font-weight':800,'font-size':13}},
    {selector:'.faded',style:{opacity:.13}},
    {selector:'.off',style:{display:'none'}},
    {selector:'node.slab',style:{shape:'rectangle','background-color':c.slab,'border-width':0,width:'data(w)',height:14,label:'data(label)','font-family':'Archivo','font-weight':800,'font-size':17,color:c.ink,'text-valign':'center','text-halign':'left','text-margin-x':-16,'text-wrap':'wrap','text-max-width':190,'text-justification':'right','text-background-opacity':0,events:'no'}},
    {selector:'node.slab.hide',style:{display:'none'}}
  ];
}
const COSE={name:'cose',animate:false,randomize:true,nodeRepulsion:()=>60000,idealEdgeLength:()=>230,edgeElasticity:()=>140,gravity:.12,padding:50,nodeOverlap:60,componentSpacing:180,numIter:2500};
const tool=a=>document.querySelectorAll('.tools button').forEach(b=>b.classList.toggle('on',b.dataset.a===a));
const run=l=>{cy.nodes('.slab').addClass('hide');cy.elements(':visible').not('.slab').layout(l).run();tool('cose')};
// Pisos del orden normativo: cada nivel es una losa y sus normas se apoyan encima. El ancho de cada losa
// lo da el número de normas de ese nivel. Arriba, lo que funda; abajo, lo que se dicta a su amparo.
const NIVELES=[['SUPRANACIONAL','Derecho comunitario andino'],['CONSTITUCIONAL','Constitución'],['LEGAL','Rango de ley (incluye TUO)'],['REGLAMENTARIO','Reglamentos'],['ADMINISTRATIVO','Resoluciones de reguladores'],['INTEGRACION','Acuerdos de integración (MILA)']];
function niveles(){
  const vis=cy.nodes(':visible').not('.slab'),piso=new Map(),COL=7,DX=210,DY=110;
  vis.forEach(n=>{const k=N.get(n.id())?.nivel||'ADMINISTRATIVO';(piso.get(k)||piso.set(k,[]).get(k)).push(n)});
  const pos={};let y=0;
  NIVELES.forEach(([k,t])=>{const f=piso.get(k),slab=cy.$id('slab:'+k);slab.toggleClass('hide',!f);if(!f)return;
    f.sort((a,b)=>(a.data('j')+a.id()).localeCompare(b.data('j')+b.id()));
    const filas=Math.ceil(f.length/COL),ancho=Math.min(COL,f.length);
    pos['slab:'+k]={x:0,y};slab.data({w:ancho*DX+60,label:t+' · '+f.length});
    f.forEach((n,i)=>{const r=Math.floor(i/COL),c=i%COL,enFila=Math.min(COL,f.length-r*COL);pos[n.id()]={x:DX*(c-(enFila-1)/2),y:y+44+r*DY}});
    y+=44+filas*DY+40});
  cy.nodes(':visible').union(cy.nodes('.slab').not('.hide')).layout({name:'preset',positions:n=>pos[n.id()]||n.position(),fit:true,padding:36}).run();
  tool('niv');
}
function reset(){cy.elements().not('.slab').removeClass('faded hl focus show')}
function ego(n){reset();cy.elements().not('.slab').addClass('faded');n.closedNeighborhood().removeClass('faded').addClass('hl');n.addClass('focus')}
function initGraph(){
  const nl=n=>{const c=(n.nombre_corto||'').replace(/\s*\(.*?\)\s*/g,' ').trim();return c?(c.length>44?c.slice(0,43)+'…':c):short(n.id,n.jurisdiccion)};
  const els=D.normas.map(n=>({data:{id:n.id,label:nl(n),j:jk(n.jurisdiccion)}}));
  // Varias relaciones del mismo tipo entre las mismas dos normas se dibujan como una sola arista con contador
  const grp=new Map();
  D.aristas.forEach(e=>{const s=normOf(e.origen_id),t=normOf(e.destino_id);if(!(N.has(s)&&N.has(t)&&s!==t))return;const k=s+'|'+t+'|'+e.tipo;(grp.get(k)||grp.set(k,{s,t,tipo:e.tipo,ids:[]}).get(k)).ids.push(e.id)});
  grp.forEach((g,k)=>{const n=g.ids.length;if(n>1)G.set('g:'+k,g);const T=String(g.tipo||'').toUpperCase();els.push({data:{id:n>1?'g:'+k:'e:'+g.ids[0],source:g.s,target:g.t,tipo:T,verbo:verbo(g.tipo)+(n>1?' ×'+n:''),ref:n>1?'g:'+k:g.ids[0],n},classes:DERIVA.includes(T)?'deriva':'',style:n>1&&!DERIVA.includes(T)?{width:Math.min(1.3+Math.log2(n),5)}:{}})});
  D.antinomias.forEach(a=>{const s=normOf(a.norma_a_id),t=normOf(a.norma_b_id);if(N.has(s)&&N.has(t)&&s!==t)els.push({data:{id:'x:'+a.id,source:s,target:t,tipo:'ANTINOMIA',verbo:'antinomia',ref:a.id},classes:'anti'})});
  NIVELES.forEach(([k,t])=>els.push({data:{id:'slab:'+k,label:t,w:100},classes:'slab hide',selectable:false,grabbable:false}));
  cy=cytoscape({container:$('#cy'),elements:els,style:style(),layout:{name:'preset'},minZoom:.2,maxZoom:3,wheelSensitivity:.25});
  cy.on('tap','node',e=>{if(!e.target.hasClass('slab'))open('n',e.target.id())});
  cy.on('tap','edge',e=>{const d=e.target.data();open(e.target.hasClass('anti')?'x':(G.has(d.ref)?'g':'e'),d.ref)});
  cy.on('tap',e=>{if(e.target===cy){reset();S.sel=null;cy.$(':selected').unselect();summary();renderList()}});
  cy.on('mouseover','node',e=>e.target.connectedEdges().addClass('show'));
  cy.on('mouseover','edge',e=>e.target.addClass('show'));
  cy.on('mouseout','node,edge',()=>cy.edges().removeClass('show'));
}
function applyGraph(){
  cy.nodes().not('.slab').forEach(n=>{const x=N.get(n.id());n.toggleClass('off',!((S.j==='todas'||jk(x.jurisdiccion)===S.j)&&live(x)))});
  if(!S.sel){reset();if(S.q)cy.nodes().not('.slab').forEach(n=>{const x=N.get(n.id());n.toggleClass('faded',!nz(x.id+' '+x.titulo).includes(S.q))})}
}
function row(t,id,j,title,meta){const on=S.sel&&S.sel.t===t&&S.sel.id===id?' on':'';return`<div class="row${on}" data-t="${t}" data-id="${esc(id)}"><span class="jc" style="background:${jcol(j)}">${esc((jk(j)||'—').toUpperCase())}</span><div><div class="t">${esc(title)}</div><div class="m">${esc(meta)}</div></div></div>`}
function renderList(){
  let h='',k=0,c=0;
  if(S.tab==='normas')D.normas.forEach(n=>{if(pass(n,n.jurisdiccion,n.id+' '+n.titulo+' '+n.tipo_dispositivo))h+=row('n',n.id,n.jurisdiccion,n.nombre_corto||n.titulo,(NIVTXT[n.nivel]||'')+' · desde '+(n.vigente_desde||'—')+(n.vigente_hasta?' hasta '+n.vigente_hasta:''))});
  else if(S.tab==='articulos')D.articulos.forEach(a=>{if(pass(a,a.jurisdiccion,a.id+' '+a.numero_articulo+' '+a.titulo_articulo+' '+a.norma_id)){c++;if(k++<400)h+=row('a',a.id,a.jurisdiccion,(a.titulo_articulo||AN(a.numero_articulo)),nm(a.norma_id)+' · '+an(a.numero_articulo))}});
  else D.antinomias.forEach(a=>{const j=N.get(normOf(a.norma_a_id))?.jurisdiccion;if((S.j==='todas'||[a.norma_a_id,a.norma_b_id].some(i=>jk(N.get(normOf(i))?.jurisdiccion)===S.j))&&(!S.q||nz(a.id+' '+a.titulo).includes(S.q)))h+=row('x',a.id,j,a.titulo,String(a.tipo_antinomia||'').toLowerCase()+' · '+String(a.estado||'').toLowerCase())});
  if(c>400)h+=`<div class="more">${fmt(c-400)} más. Escribe en el buscador para acotar.</div>`;
  $('#list').innerHTML=h||'<div class="more">Nada coincide con la búsqueda o los filtros.</div>';
}
const kv=rows=>'<table class="kv">'+rows.filter(r=>r[1]!==''&&r[1]!=null).map(r=>`<tr><th>${r[0]}</th><td>${r[2]?r[1]:esc(r[1])}</td></tr>`).join('')+'</table>';
const lk=(t,id,txt)=>`<span class="lk" data-t="${t}" data-id="${esc(id)}">${esc(txt)}</span>`;
function summary(){
  const g={};['pe','co','cl','mila','can'].forEach(j=>g[j]={n:0,a:0,v:0});
  D.normas.forEach(n=>{const j=jk(n.jurisdiccion);if(g[j]){g[j].n++;if(/vigente/i.test(n.estado||''))g[j].v++}});
  D.articulos.forEach(a=>{const j=jk(a.jurisdiccion);if(g[j])g[j].a++});
  const NOMJ={pe:'Perú',co:'Colombia',cl:'Chile',mila:'MILA',can:'Comunidad Andina'};
  $('#ins').innerHTML=`<div class="ih"><h2>${fmt(D.normas.length)} normas de ${Object.values(g).filter(x=>x.n).length} ordenamientos</h2></div>
  <div class="hint" style="padding-top:16px">Elige una norma para ver de dónde nace, qué normas nacen de ella y su articulado por versiones. Las vigas negras del grafo son esas relaciones de origen.</div>
  <table class="kv"><tr><th></th><td style="color:var(--sec)">Normas · artículos · vigentes</td></tr>${Object.entries(g).filter(([,x])=>x.n).map(([j,x])=>`<tr><th class="j"><span class="jc" style="background:var(--${j});display:inline-block;width:40px;margin-right:8px">${j.toUpperCase()}</span>${NOMJ[j]}</th><td>${fmt(x.n)} · ${fmt(x.a)} · ${fmt(x.v)}</td></tr>`).join('')}</table>
  ${D.antinomias.length?`<h3><span>Antinomias</span><span>${D.antinomias.length}</span></h3>${D.antinomias.map(a=>`<div class="mini" data-t="x" data-id="${esc(a.id)}"><span style="color:var(--anti)">${esc(String(a.tipo_antinomia||'').toLowerCase())}</span><span>${esc(a.titulo)}</span></div>`).join('')}`:''}`;
}
function artRows(nid,q){return(ART.get(nid)||[]).filter(a=>!q||nz(a.numero_articulo+' '+a.titulo_articulo+' '+a.contenido_md).includes(q)).slice(0,300).map(a=>`<div class="mini" data-t="a" data-id="${esc(a.id)}"><span>${esc(/^\d/.test(a.numero_articulo)?'Art. '+a.numero_articulo:String(a.numero_articulo).replace(/ Disposición Complementaria /,' D.C. ').replace(/ Disposición /,' D. '))}</span><span>${esc(a.titulo_articulo||'')}</span></div>`).join('')||'<div class="more">Ningún artículo coincide.</div>'}
const DERIVA=['SE_FUNDAMENTA_EN','REGLAMENTA','SISTEMATIZA_TUO'];
const TIPOTXT={LEY:'ley',DECRETO_LEGISLATIVO:'decreto legislativo',DECRETO_SUPREMO:'decreto supremo',DECRETO_LEY:'decreto ley',DECRETO:'decreto',RESOLUCION_SBS:'resolución SBS',RESOLUCION_SMV:'resolución SMV',RESOLUCION:'resolución',DECISION:'decisión andina',DECISION_CAN:'decisión andina',CIRCULAR:'circular',ACUERDO:'acuerdo',MEMORANDO:'memorando de entendimiento',NORMA_CARACTER_GENERAL:'norma de carácter general',DECRETO_UNICO:'decreto único reglamentario',DECRETO_REGLAMENTARIO:'decreto reglamentario',LEY_MARCO:'ley marco',CONVENIO_INTEGRACION:'convenio de integración',MEMORANDO_ENTENDIMIENTO:'memorando de entendimiento'};
const tipoTxt=t=>TIPOTXT[String(t||'').toUpperCase()]||String(t||'').toLowerCase().replace(/_/g,' ');
const VIA={competencia_constitucional:'competencia atribuida por la Constitución',delegacion_facultades:'delegación de facultades (ley autoritativa)',potestad_reglamentaria:'potestad reglamentaria',atribucion_legal:'atribución conferida por ley',autorizacion_tuo:'autorización para aprobar el TUO',complementa_norma_comunitaria:'complementa una norma comunitaria andina',desarrolla_mandato:'desarrolla un mandato superior'};
const NIVTXT={SUPRANACIONAL:'Supranacional (comunitario andino)',CONSTITUCIONAL:'Constitucional',LEGAL:'Rango de ley',REGLAMENTARIO:'Reglamentario',ADMINISTRATIVO:'Administrativo / regulador',INTEGRACION:'Acuerdo de integración'};
function nace(n){
  const up=D.aristas.filter(e=>DERIVA.includes(String(e.tipo).toUpperCase())&&normOf(e.origen_id)===n.id&&normOf(e.destino_id)!==n.id);
  const down=D.aristas.filter(e=>DERIVA.includes(String(e.tipo).toUpperCase())&&normOf(e.destino_id)===n.id&&normOf(e.origen_id)!==n.id);
  const it=(e,otro)=>`<div class="nace" data-t="e" data-id="${esc(e.id)}"><span class="v">${esc(verbo(e.tipo))}${e.via&&VIA[e.via]?' · '+esc(VIA[e.via]):''}</span>${esc(lbl(otro))}${e.ancla_texto?`<q>«${esc(e.ancla_texto)}»</q>`:''}</div>`;
  const ext=(n.fundamentos_externos||[]).map(f=>`<div class="nace ext"><span class="v">Fundamento que aún no está en IusGraph</span>${esc(f.norma||'')}${f.cita?`<q>«${esc(f.cita)}»</q>`:''}</div>`).join('');
  let h='';
  if(up.length||ext)h+=`<h3><span>De dónde nace</span><span>${up.length+(n.fundamentos_externos||[]).length}</span></h3>${up.map(e=>it(e,e.destino_id)).join('')}${ext}`;
  else if(!['CONSTITUCIONAL','SUPRANACIONAL'].includes(n.nivel))h+=`<h3><span>De dónde nace</span><span>—</span></h3><div class="hint">Su texto no invoca un fundamento concreto. Las leyes del Congreso se dictan con su competencia general (art. 102.1 de la Constitución) y no se enlazan si no citan un artículo.</div>`;
  if(down.length)h+=`<h3><span>Normas que nacen de ella</span><span>${down.length}</span></h3>${down.map(e=>`<div class="nace" data-t="e" data-id="${esc(e.id)}"><span class="v">${esc(verbo(e.tipo))} ${esc(normOf(e.destino_id)===e.destino_id?'esta norma':an(A.get(e.destino_id)?.numero_articulo||String(e.destino_id).split('/art/')[1]?.split('@')[0]||''))}${e.via&&VIA[e.via]?' · '+esc(VIA[e.via]):''}</span>${esc(lbl(e.origen_id))}</div>`).join('')}`;
  return h;
}
function showNorma(n){
  const src=/^https?:\/\//.test(n.fuente_oficial||'')?`<a href="${esc(n.fuente_oficial)}" target="_blank" rel="noopener">${esc(n.fuente_oficial.replace(/^https?:\/\//,'').slice(0,42))}</a>`:esc(n.fuente_oficial||'');
  const mod=n.ultima_norma_modificatoria_id?esc(n.fecha_ultima_modificacion||'')+' · '+(N.has(n.ultima_norma_modificatoria_id)?lk('n',n.ultima_norma_modificatoria_id,short(n.ultima_norma_modificatoria_id)):esc(n.ultima_norma_modificatoria_id)):esc(n.fecha_ultima_modificacion||'');
  const rel=[];
  D.aristas.forEach(e=>{const s=normOf(e.origen_id),t=normOf(e.destino_id);if(s===n.id&&t!==n.id)rel.push(['e',e.id,verbo(e.tipo)+' →',t,e]);else if(t===n.id&&s!==n.id)rel.push(['e',e.id,'← '+verbo(e.tipo),s,e])});
  D.antinomias.forEach(a=>{const sa=normOf(a.norma_a_id),sb=normOf(a.norma_b_id);if(sa===n.id||sb===n.id)rel.push(['x',a.id,'antinomia',sa===n.id?sb:sa])});
  $('#ins').innerHTML=`<div class="ih" style="border-top:10px solid ${jcol(n.jurisdiccion)}"><div class="kick">${esc(NIVTXT[n.nivel]||'')}${tipoTxt(n.tipo_dispositivo)&&n.nivel!=='CONSTITUCIONAL'?' · '+esc(tipoTxt(n.tipo_dispositivo)):''}</div><h2>${esc(n.titulo)}</h2></div>
  ${kv([['Estado',String(n.estado||'').toLowerCase()],['Vigencia',per(n)],['Rango',n.tuo_de?'El de la norma que ordena':''],['Última modificación',mod,1],['Fuente',src,1],['SPIJ',n.id_spij],['SUIN',n.id_suin],['Revisada contra la fuente',n.fecha_auditoria_fuente],['Materias',(n.materias||[]).map(m=>MAT.get(m)||m.replace(/^materia\//,'')).join(' · ')],['Identificador',`<code>${esc(n.id)}</code>`,1]])}
  ${n.resumen?`<h3><span>Resumen</span></h3><div class="sum">${md(n.resumen)}</div>`:''}
  ${nace(n)}
  <h3><span>Artículos y versiones</span><span>${fmt((ART.get(n.id)||[]).length)}</span></h3><input id="aq" placeholder="Filtrar por número o palabra" autocomplete="off"><div id="al">${artRows(n.id,'')}</div>
  <h3><span>Todas sus relaciones</span><span>${rel.length}</span></h3>${rel.slice(0,300).map(r=>`<div class="mini rl" data-t="${r[0]}" data-id="${esc(r[1])}"><span style="${r[0]==='x'?'color:var(--anti)':''}">${esc(r[2])}</span><span>${esc(r[4]?lbl(r[2].startsWith('←')?r[4].origen_id:r[4].destino_id):nm(r[3]))}</span></div>`).join('')||'<div class="more">—</div>'}`;
  $('#aq').oninput=e=>$('#al').innerHTML=artRows(n.id,nz(e.target.value));
}
function showArt(a){
  const n=N.get(a.norma_id);
  $('#ins').innerHTML=`<button class="back" data-t="n" data-id="${esc(a.norma_id)}">← ${esc(nm(a.norma_id))}</button><div class="ih" style="border-top:10px solid ${jcol(a.jurisdiccion)}"><div class="kick">${esc(AN(a.numero_articulo))}</div><h2>${esc(a.titulo_articulo||AN(a.numero_articulo))}</h2></div>
  ${kv([['Estado',String(a.estado||'').toLowerCase()],['Esta versión rige',per(a)],['Identificador',`<code>${esc(a.id)}</code>`,1]])}<div class="prose">${md(a.contenido_md)}</div>`;
}
function showAnti(x){
  const side=id=>{const nid=normOf(id),n=N.get(nid),a=A.get(id);const art=a?`${AN(a.numero_articulo)} · ${per(a)}`:'';return`<div data-t="${a?'a':'n'}" data-id="${esc(a?id:nid)}" style="border-top:8px solid ${jcol(n?.jurisdiccion)}"><div class="kick">${esc(art)}</div><div class="t">${esc(n?(n.nombre_corto||n.titulo):id)}</div>${a?`<div class="t" style="opacity:.75">${esc(a.titulo_articulo||'')}</div>`:''}${x.prevalece_id===id?'<div class="p">Prevalece</div>':''}</div>`};
  $('#ins').innerHTML=`<div class="ih" style="border-top:10px solid var(--anti)"><div class="kick">Antinomia ${esc(String(x.tipo_antinomia||'').toLowerCase())}</div><h2>${esc(x.titulo)}</h2></div><div class="vs">${side(x.norma_a_id)}${side(x.norma_b_id)}</div>
  ${kv([['Estado',String(x.estado||'').toLowerCase()],['Prevalece',x.prevalece_id?lk('n',x.prevalece_id,lbl(x.prevalece_id)):'—',1],['Identificador',`<code>${esc(x.id)}</code>`,1]])}
  <h3><span>Criterios de solución</span><span>${(x.criterios||[]).length}</span></h3><ul class="crit">${(x.criterios||[]).map(c=>`<li>${esc(typeof c==='string'?c:JSON.stringify(c))}</li>`).join('')}</ul>
  <h3><span>Análisis</span></h3><div class="prose">${md(x.analisis_md)}</div>`;
}
function showEdge(e){
  const T=TIPOS[String(e.tipo||'').toUpperCase()]||[verbo(e.tipo),''];
  const fin=id=>{const a=A.get(id),n=N.get(normOf(id));const t=a?'a':'n',ref=a?id:normOf(id);
    const sub=a?[a.titulo_articulo,'vigente '+per(a)+(a.estado&&!/vigente/i.test(a.estado)?' · '+a.estado:'')].filter(Boolean).join(' · '):(n?n.titulo:'');
    return`<div class="end" data-t="${t}" data-id="${esc(ref)}" style="color:${jcol(n?.jurisdiccion)}">${esc(lbl(id))}</div><div class="sub">${esc(sub)}</div>`};
  const anclaEn=e.ancla_en==='destino'?e.destino_id:e.origen_id;
  const cita=e.ancla_texto?`<h3><span>Dónde lo dice</span></h3><div class="quote"><span class="src">Texto de ${esc(lbl(anclaEn))}</span>«${esc(e.ancla_texto)}»</div>`
    :(e.ancla_en==='ninguna'?`<h3><span>Dónde lo dice</span></h3><div class="hint">Relación implícita: no hay una remisión expresa en el texto; se sustenta en la explicación de abajo.</div>`:'');
  $('#ins').innerHTML=`${e.vigencia_historica?'<div class="ih"><div class="kick" style="margin:0">Relación histórica: describe una versión que ya no rige.</div></div>':''}
  <div class="rel">${fin(e.origen_id)}<div class="verb">${esc(T[0])} ↓</div>${fin(e.destino_id)}</div>
  ${T[1]?`<h3><span>Qué significa «${esc(T[0])}»</span></h3><div class="hint">${esc(T[1])}</div>`:''}
  ${cita}
  ${e.justificacion?`<h3><span>Explicación</span></h3><div class="sum">${md(e.justificacion)}</div>`:''}
  ${kv([['Quién la estableció',CONF[e.nivel_confianza]||e.nivel_confianza],['Vía',e.via&&VIA[e.via]?VIA[e.via]:''],['Identificador',`<code>${esc(e.id)}</code>`,1]])}`;
}
function showGrupo(g){
  const T=TIPOS[String(g.tipo||'').toUpperCase()]||[verbo(g.tipo),''];
  $('#ins').innerHTML=`<div class="ih"><div class="kick" style="margin:0">${g.ids.length} relaciones del mismo tipo entre estas dos normas</div></div>
  <div class="rel"><div class="end" data-t="n" data-id="${esc(g.s)}" style="color:${jcol(N.get(g.s)?.jurisdiccion)}">${esc(nm(g.s))}</div><div class="verb">${esc(T[0])} ↓</div><div class="end" data-t="n" data-id="${esc(g.t)}" style="color:${jcol(N.get(g.t)?.jurisdiccion)}">${esc(nm(g.t))}</div></div>
  ${T[1]?`<h3><span>Qué significa «${esc(T[0])}»</span></h3><div class="hint">${esc(T[1])}</div>`:''}
  <h3><span>Artículo por artículo</span><span>${g.ids.length}</span></h3>${[...g.ids].sort((x,y)=>{const nx=parseFloat(A.get(E.get(x).origen_id)?.numero_articulo)||1e9,ny=parseFloat(A.get(E.get(y).origen_id)?.numero_articulo)||1e9;return nx-ny}).map(i=>{const e=E.get(i);const a=A.get(e.origen_id),b=A.get(e.destino_id);
    return`<div class="mini rl" data-t="e" data-id="${esc(i)}"><span>${esc(a?an(a.numero_articulo):'—')} →</span><span>${esc(b?an(b.numero_articulo):'—')}${b&&b.titulo_articulo?' · '+esc(b.titulo_articulo):''}</span></div>`}).join('')}`;
}
function open(t,id,center){
  const map={n:N,a:A,x:X,e:E,g:G},o=map[t]?.get(id);if(!o)return;
  S.sel={t,id};cy.$(':selected').unselect();
  let node;
  if(t==='n'){showNorma(o);node=cy.getElementById(id)}
  else if(t==='a'){showArt(o);node=cy.getElementById(o.norma_id)}
  else{t==='x'?showAnti(o):t==='g'?showGrupo(o):showEdge(o);const ed=cy.getElementById(t==='g'?id:(t==='x'?'x:':'e:')+id);if(ed.nonempty()){reset();cy.elements().not('.slab').addClass('faded');ed.union(ed.connectedNodes()).removeClass('faded').addClass('hl');ed.select()}}
  if(node&&node.nonempty()){ego(node);if(center)cy.animate({center:{eles:node},duration:260})}
  $('#ins').scrollTop=0;renderList();
}
function apply(){renderList();applyGraph()}
function counts(){const c=D.counts||{},an=c.antinomias??D.antinomias.length;$('#counts').innerHTML=`<span><b>${fmt(c.normas??D.normas.length)}</b>normas</span><span><b>${fmt(c.articulos??D.articulos.length)}</b>versiones de artículos</span><span><b>${fmt(c.aristas??D.aristas.length)}</b>relaciones</span>${an?`<span class="x"><b>${fmt(an)}</b>${an===1?'antinomia':'antinomias'}</span>`:''}`}
function theme(t){document.documentElement.dataset.theme=t;$('#theme').textContent=t==='noche'?'Concreto':'Noche';localStorage.setItem('lx-theme',t);if(cy)cy.style(style())}
theme(localStorage.getItem('lx-theme')==='noche'?'noche':'concreto');
$('#theme').onclick=()=>theme(document.documentElement.dataset.theme==='noche'?'concreto':'noche');
$('#q').oninput=e=>{S.q=nz(e.target.value.trim());apply()};
$('#date').onchange=e=>{S.date=e.target.value;apply();relayout()};
function relayout(){document.querySelector('.tools .on')?.dataset.a==='cose'?run(COSE):niveles()}
$('#seg').onclick=e=>{const b=e.target.closest('button');if(!b)return;S.j=b.dataset.j;document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x===b));apply();relayout()};
$('#tabs').onclick=e=>{const b=e.target.closest('button');if(!b)return;S.tab=b.dataset.tab;document.querySelectorAll('#tabs button').forEach(x=>x.classList.toggle('on',x===b));renderList();$('#list').scrollTop=0};
$('#clear').onclick=()=>{S={...S,j:'todas',q:'',date:'',sel:null};$('#q').value='';$('#date').value='';document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x.dataset.j==='todas'));apply();reset();cy.$(':selected').unselect();summary();relayout()};
$('#list').onclick=e=>{const r=e.target.closest('[data-t]');if(r)open(r.dataset.t,r.dataset.id,true)};
$('#ins').onclick=e=>{const r=e.target.closest('[data-t]');if(r)open(r.dataset.t,r.dataset.id,true)};
document.querySelector('.tools').onclick=e=>{const a=e.target.closest('button')?.dataset.a;if(!a)return;
  if(a==='fit')cy.animate({fit:{eles:cy.elements(':visible'),padding:40},duration:260});else if(a==='cose')run(COSE);else if(a==='niv')niveles();
  else cy.zoom({level:cy.zoom()*(a==='in'?1.25:.8),renderedPosition:{x:cy.width()/2,y:cy.height()/2}})};
Promise.all([fetch('./graph_data.json').then(r=>{if(!r.ok)throw new Error(r.status);return r.json()}),document.fonts.ready]).then(([d])=>{
  D={counts:d.counts||{},normas:d.normas||[],articulos:d.articulos||[],aristas:d.aristas||[],antinomias:d.antinomias||[]};
  (d.materias||[]).forEach(m=>MAT.set(m.id,m.nombre));D.normas.forEach(n=>N.set(n.id,n));D.articulos.forEach(a=>{A.set(a.id,a);(ART.get(a.norma_id)||ART.set(a.norma_id,[]).get(a.norma_id)).push(a)});
  D.antinomias.forEach(x=>X.set(x.id,x));D.aristas.forEach(e=>E.set(e.id,e));
  counts();initGraph();apply();summary();
  // Enlaces compartibles: #red (vista de red) y #n=<id de norma> (abre su ficha). La vista por defecto son los niveles.
  const hs=new URLSearchParams(location.hash.slice(1));
  hs.has('red')?run(COSE):niveles();
  if(hs.get('n')&&N.has(hs.get('n')))open('n',hs.get('n'),true);
}).catch(err=>{$('#ins').innerHTML=`<div class="ih" style="border-top:10px solid var(--anti)"><h2>No se pudieron cargar los datos</h2></div><div class="hint" style="padding-top:16px">${esc(String(err.message||err))}</div>`});
</script>
</body>
</html>
"""


def export_static_web(db_path: Path, out_dir: Path, cname: str | None = None) -> dict[str, Any]:
    """Genera un sitio web 100% estático en `out_dir` (listo para Cloudflare Pages, GitHub Pages o HF Spaces)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    snapshot = build_web_snapshot(db_path)
    (out_dir / "index.html").write_text(VIEWER_HTML, encoding="utf-8")
    (out_dir / "graph_data.json").write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    if cname:
        (out_dir / "CNAME").write_text(cname.strip() + "\n", encoding="utf-8")
    return {
        "out_dir": str(out_dir),
        "files": ["index.html", "graph_data.json"] + (["CNAME"] if cname else []),
        "counts": snapshot["counts"],
    }


def serve_local_viewer(db_path: Path, host: str = "127.0.0.1", port: int = 8766, open_browser: bool = True) -> None:
    """Inicia el visor web local interactivo sobre `db_path` (usado por CLI y por la app instalable)."""
    snapshot_bytes = json.dumps(build_web_snapshot(db_path), ensure_ascii=False).encode("utf-8")
    html_bytes = VIEWER_HTML.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path).path
            if parsed in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(html_bytes)
            elif parsed == "/graph_data.json":
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(snapshot_bytes)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}"
    print(f"IusGraph Viewer activo en {url} (Ctrl+C para salir)")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
