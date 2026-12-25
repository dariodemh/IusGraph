"""Tribunal Constitucional del Perú: sentencias publicadas como página web en tc.gob.pe.

El número es el final de la dirección oficial: ``2020/00011-2019-AI.htm``. La carpeta es el año en que se publicó, que
no se deduce del expediente, y unas páginas terminan en ``.htm`` y otras en ``.html``. Las acumuladas pueden llevar
los dos expedientes: ``2010/00026-2008-AI%200028-2008-AI.html``.

Lo que decide la sentencia se saca de uno de dos sitios:

- El recuento de la votación del comienzo («Estando a la votación descrita…», en la razón de relatoría o bajo «En
  Lima…»). Manda sobre el «Ha resuelto» de la ponencia, que puede no haber juntado los cinco votos en todo.
- Si no hay recuento, el «Ha resuelto», «Falla» o «Fallo» de la propia sentencia. Los que la sentencia cita de otra y
  los que proponen los votos no valen.

Ante la duda, error.
"""

from __future__ import annotations

import re

from . import FuenteNoDisponible, LectorJurisprudencia, Pagina, Resolucion, fecha_en, parrafos_html

_NUMERO = re.compile(r"(?i)(?P<carpeta>(?:19|20)\d\d)/(?P<n>\d{5})-(?P<a>(?:19|20)\d\d)-(?P<t>AI|CC)"
                     r"(?P<otros>(?:(?:%20| )\d{4,5}-(?:19|20)\d\d-(?:AI|CC))*)\.(?P<ext>html?)")
_RESUELVE = re.compile(r"(?i)^(?:HA RESUELTO|FALLA)\W*$")  # «FALLA» en las antiguas
_FALLO = re.compile(r"(?i)^(?:[IVX]+\.\s*)?FALLO\W*$")  # algunas pasan del título a «Declarar…» sin «HA RESUELTO»
_DECLARAR = re.compile(r"(?i)^(?:\d+\.\s*)?Declarar\b")
_FORMULA = re.compile(r"(?i)^Por (?:\w+ ){0,3}(?:fundamentos|consideraciones|considerandos|razones)\b.{0,60}\bTribunal Constitucional\b")
_CORTADO = re.compile(r"^[\[(]\s*(?:…|\.\.\.)\s*[\])]$")  # «(…)» solo en un renglón: es una cita de otra sentencia
_VOTO = re.compile(r"^(?:FUNDAMENTOS? DE VOTO|VOTO SINGULAR|VOTO EN DISCORDIA|VOTO DIRIMENTE)\b")  # en mayúsculas: el título de un voto
_FIN = re.compile(r"(?i)^(?:Publ[íi]quese|Notif[íi]quese|Reg[íi]strese|Comun[íi]quese|SS?\.?$)")
_EN_LIMA = re.compile(r"(?i)^En Lima,")
_EN_SESION = re.compile(r"(?i)^En la sesi[óo]n del? (?:del )?Pleno\b.*?\bde fecha\b")
_FIN_CABEZA = re.compile(r"(?i)^(?:Caso\b|Asunto\b|Tabla de contenidos|(?:[IVX]+\.\s*)?(?:ASUNTO|ANTECEDENTES)\b|SS?\.?$)")
_CIERRE = re.compile(r"(?i)^(?:La Secretar[íi]a|Los magistrados intervinientes)")
_ESTANDO = re.compile(r"(?i)\bEstando a (?:la votaci[óo]n|los votos)\b")
_PORTADA = re.compile(r"(?i)^(?:Resolución )?Del? \d{1,2} de \w+ del? \d{4}$")  # «Del 15 de septiembre de 2006»


def _partes(numero: str) -> re.Match[str]:
    m = _NUMERO.fullmatch(numero.strip())
    if not m:
        raise ValueError(f"«{numero}» no es una sentencia: se escribe como el final de su dirección, 2020/00011-2019-AI.htm.")
    return m


def _fecha(lineas: list[str], expediente: str) -> str:
    """La del renglón «En Lima…» o, si solo hay razón de relatoría, la de la sesión del Pleno."""
    # «a los 3 de días del mes de enero», «a los 5 días del mes marzo»: erratas de las páginas
    lima = next((f for x in lineas if _EN_LIMA.match(x) and (f := fecha_en(re.sub(r"\bdel mes (?!de\b)", "del mes de ", x.replace(" de días ", " días "))))), None)
    sesion = next((f for x in lineas[:30] if (m := _EN_SESION.match(x)) and (f := fecha_en(x[m.end() :]))), None)
    if lima and sesion and lima != sesion:
        raise ValueError(f"{expediente}: la razón de relatoría dice {sesion} y la sentencia dice {lima}. No se adivina cuál vale.")
    if not (lima or sesion):
        raise ValueError(f"{expediente}: no se encontró el renglón «En Lima, a los…» ni la sesión del Pleno con la fecha.")
    return lima or sesion


def _recuento(lineas: list[str], expediente: str) -> list[str] | None:
    """Lo que el comienzo de la sentencia dice que salió de la votación, o None si no trae ese recuento."""
    desde = next((k for k, x in enumerate(lineas[:100]) if _EN_LIMA.match(x) or _EN_SESION.match(x)), None)
    if desde is None:
        return None
    hasta = next((k for k in range(desde + 1, min(len(lineas), desde + 60)) if _FIN_CABEZA.match(lineas[k])), None)
    cabeza = lineas[desde : hasta or desde + 1]
    if any(re.search(r"(?i)\bpuntos? resolutivos?\b", x) for x in cabeza):
        return None  # dice cómo se votó cada punto del fallo: el fallo es el resultado
    k = next((k for k, x in enumerate(cabeza) if _ESTANDO.search(x)), None)
    if k is None:
        if any(re.search(r"(?i)\bcinco votos\b|\bvotación fue la siguiente\b", x) for x in cabeza):
            raise ValueError(f"{expediente}: el comienzo cuenta los votos sin decir qué salió. No se sabe cuál es la decisión.")
        return None
    salida = [cabeza[k][_ESTANDO.search(cabeza[k]).start() :]]
    for x in cabeza[k + 1 :]:
        if _CIERRE.match(x):
            break
        salida.append(x)
    salida[0] = re.sub(r"\s*Los magistrados intervinientes firman\b.*$", "", salida[0])
    if not any(re.search(r"(?i)\bdeclarar?\b", x) for x in salida):
        raise ValueError(f"{expediente}: el recuento de la votación no dice qué se declara.")
    return salida


def _fallo(lineas: list[str], expediente: str) -> list[str]:
    """El «Ha resuelto», «Falla» o «Fallo» de esta sentencia: uno solo, o error."""
    votos = next((k for k, x in enumerate(lineas) if _VOTO.match(x)), len(lineas))  # lo que sigue lo escribe un magistrado
    hallados: list[list[str]] = []
    for k in range(1, votos):
        propio = _RESUELVE.match(lineas[k]) and _FORMULA.match(lineas[k - 1])
        directo = _FALLO.match(lineas[k]) and k + 1 < len(lineas) and _DECLARAR.match(lineas[k + 1])
        if not (propio or directo):
            continue
        fin = next((j for j in range(k + 1, len(lineas)) if _FIN.match(lineas[j])), None)
        cuerpo = lineas[k + 1 : fin] if fin else []
        # Con otro «Ha resuelto» o un «(…)» dentro, lo que empezó aquí era una cita
        if any(_RESUELVE.match(x) or _CORTADO.match(x) for x in cuerpo):
            continue
        decision = [x for x in cuerpo if re.search(r"\w", x)]
        if decision and decision not in hallados:
            hallados.append(decision)
    if not hallados:
        raise ValueError(f"{expediente}: no se encontró dónde empieza y termina la decisión.")
    if len(hallados) > 1:
        raise ValueError(f"{expediente}: hay {len(hallados)} fallos distintos y no se sabe cuál es el de esta sentencia.")
    return hallados[0]


class TribunalConstitucionalPeru(LectorJurisprudencia):
    nombre = "pe_tribunal_constitucional"
    pais = "pe"
    organo = "Tribunal Constitucional del Perú"
    codigo = "tribunal-constitucional"
    dominios = ("www.tc.gob.pe",)
    condiciones = "https://www.tc.gob.pe/robots.txt"
    pausa = 30.0  # el robots.txt pide Crawl-delay: 30
    ejemplo = "2020/00011-2019-AI.htm"

    def identificador(self, numero: str) -> str:
        m = _partes(numero)
        return f"{m['n']}-{m['a']}-{m['t']}".lower()

    def direcciones(self, numero: str) -> dict[str, Pagina]:
        m = _partes(numero)
        otros = m["otros"].replace(" ", "%20").upper()
        return {"sentencia.htm": Pagina(f"https://www.tc.gob.pe/jurisprudencia/{m['carpeta']}/{m['n']}-{m['a']}-{m['t'].upper()}{otros}.{m['ext'].lower()}")}

    def leer(self, numero: str, copias: dict[str, bytes]) -> Resolucion:
        m = _partes(numero)
        lineas = parrafos_html(copias["sentencia.htm"])
        # La dirección dice «AI» o «CC» y el expediente «PI/TC» o «PCC/TC»: se toma como lo escribe la página
        base = rf"(?<!\d)0*{int(m['n'])}-{m['a']}-(?:PI|AI|PCC|CC)"
        expediente = next((h[0] for final in ("/TC", "") for x in lineas if (h := re.search(base + final, x, re.IGNORECASE))), None)
        if not expediente:
            raise FuenteNoDisponible(f"La página no muestra el expediente de {numero}.")
        fecha = _fecha(lineas, expediente)
        portada = next((f for x in lineas[:40] if _PORTADA.match(x) and (f := fecha_en(x))), None)
        if portada and portada != fecha:
            raise ValueError(f"{expediente}: la portada dice {portada} y el texto dice {fecha}. No se adivina cuál vale.")
        decision = _recuento(lineas, expediente) or _fallo(lineas, expediente)
        return Resolucion(expediente=expediente, fecha=fecha, decision=decision,
                          titulo=f"Sentencia del Expediente {expediente}, Tribunal Constitucional del Perú")
