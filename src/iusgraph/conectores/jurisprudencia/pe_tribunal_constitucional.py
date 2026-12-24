"""Tribunal Constitucional del Perú: sentencias publicadas como página web en tc.gob.pe.

El número es el final de la dirección oficial: ``2020/00011-2019-AI.htm``. La carpeta es el año en que se publicó, que
no se deduce del expediente, y unas páginas terminan en ``.htm`` y otras en ``.html``.
"""

from __future__ import annotations

import re

from . import FuenteNoDisponible, LectorJurisprudencia, Pagina, Resolucion, fecha_en, parrafos_html

_NUMERO = re.compile(r"(?i)(?P<carpeta>(?:19|20)\d\d)/(?P<n>\d{5})-(?P<a>(?:19|20)\d\d)-(?P<t>AI|CC)\.(?P<ext>html?)")
_RESUELVE = re.compile(r"(?i)^(?:HA RESUELTO|FALLA)\W*$")  # «FALLA» en las antiguas
_FIN = re.compile(r"(?i)^(?:Publ[íi]quese|Notif[íi]quese|Reg[íi]strese|Comun[íi]quese|SS?\.?$)")
_EN_LIMA = re.compile(r"(?i)^En Lima,")
_PORTADA = re.compile(r"(?i)^(?:Resolución )?Del? \d{1,2} de \w+ del? \d{4}$")  # «Del 15 de septiembre de 2006»


def _partes(numero: str) -> re.Match[str]:
    m = _NUMERO.fullmatch(numero.strip())
    if not m:
        raise ValueError(f"«{numero}» no es una sentencia: se escribe como el final de su dirección, 2020/00011-2019-AI.htm.")
    return m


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
        return {"sentencia.htm": Pagina(f"https://www.tc.gob.pe/jurisprudencia/{m['carpeta']}/{m['n']}-{m['a']}-{m['t'].upper()}.{m['ext'].lower()}")}

    def leer(self, numero: str, copias: dict[str, bytes]) -> Resolucion:
        m = _partes(numero)
        lineas = parrafos_html(copias["sentencia.htm"])
        # La dirección dice «AI» y el expediente «PI/TC»: se toma como lo escribe la página
        base = rf"(?<!\d)0*{int(m['n'])}-{m['a']}-(?:PI|AI|CC)"
        expediente = next((h[0] for final in ("/TC", "") for x in lineas if (h := re.search(base + final, x, re.IGNORECASE))), None)
        if not expediente:
            raise FuenteNoDisponible(f"La página no muestra el expediente de {numero}.")
        # «a los 3 de días del mes de enero»: errata de la página
        fecha = next((f for x in lineas if _EN_LIMA.match(x) and (f := fecha_en(x.replace(" de días ", " días ")))), None)
        if not fecha:
            raise ValueError(f"{expediente}: no se encontró el renglón «En Lima, a los…» con la fecha.")
        portada = next((f for x in lineas[:40] if _PORTADA.match(x) and (f := fecha_en(x))), None)
        if portada and portada != fecha:
            raise ValueError(f"{expediente}: la portada dice {portada} y el texto dice {fecha}. No se adivina cuál vale.")
        inicio = next((k for k, x in enumerate(lineas) if _RESUELVE.match(x)), None)
        fin = next((k for k in range(inicio + 1, len(lineas)) if _FIN.match(lineas[k])), None) if inicio is not None else None
        if fin is None:
            raise ValueError(f"{expediente}: no se encontró dónde empieza y termina la decisión.")
        decision = [x for x in lineas[inicio + 1 : fin] if re.search(r"\w", x)]
        return Resolucion(expediente=expediente, fecha=fecha, decision=decision,
                          titulo=f"Sentencia del Expediente {expediente}, Tribunal Constitucional del Perú")
