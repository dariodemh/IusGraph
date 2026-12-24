"""Corte Constitucional de Colombia: sentencias C, T y SU de su relatoría."""

from __future__ import annotations

import re

from . import FuenteNoDisponible, LectorJurisprudencia, Pagina, Resolucion, fecha_en, parrafos_html

_CIUDAD = re.compile(r"(?i)^\(?(?:Santa\s*f[eé] de )?Bogot[áa]\b")
_APROBADA = re.compile(r"(?i)^(?:Sentencia\s+)?aprobada\b.*\b(?:Bogot[áa]|acta)\b")  # «Aprobada mediante acta en Santa Fe de Bogotá, D.C., el…»
# «Referencia: Expediente D-10990», «REF.: Expediente No. P.E. - 005», «Expedientes acumulados T-4.167.863…»
_EXPEDIENTE = re.compile(r"(?:(?:Ref|REF)(?:erencia|ERENCIA|s|S)?\b|(?:Expediente|EXPEDIENTE)[sS]?\b)(?![/-]).{0,60}?\b(?:(?:[A-Z]\.?){1,4}|Lat|No\.?)\s?[-–]?\s?\d")
_NUMERO = re.compile(r"\b(?!C-|LEY|DE\b|DE\d|ART|NO\b)(?:(?:[A-Z]\.?){1,4}|Lat)\s?[-–]?\s?\d[\d.]*|(?<=No\. )\d+")
_RESUELVE = re.compile(r"(?i)^R ?E ?S ?U ?E ?L ?V ?E ?N?\W*$")
_FECHA_ANTIGUA = re.compile(r"(?i)^Sentencia de [a-z]+\s+\d{1,2} de \d{4}$")  # las primeras de 1992
_FIRMA = re.compile(r"^(?:Vicep|P)resident[ea]\b|^Magistrad[oa]\b")
_FIN = re.compile(r"(?i)^(?:C[óo]piese|Notif[íi]quese|Comun[íi]quese|Publ[íi]quese|C[úu]mplase|L[íi]brese|Expediente\W*$)")


class CorteConstitucional(LectorJurisprudencia):
    nombre = "co_corte_constitucional"
    pais = "co"
    organo = "Corte Constitucional de Colombia"
    codigo = "corte-constitucional"
    dominios = ("www.corteconstitucional.gov.co",)
    condiciones = "https://www.corteconstitucional.gov.co/robots.txt"
    ejemplo = "C-030-24"

    def direcciones(self, numero: str) -> dict[str, Pagina]:
        m = re.fullmatch(r"(?i)(C|T|SU)-?(\d{1,4})-(\d{2})", numero.strip())
        if not m:
            raise ValueError(f"«{numero}» no es una sentencia: se escribe C-030-24, T-406-92 o SU-214-16.")
        anio = int(m[3]) + (1900 if int(m[3]) > 90 else 2000)
        sala = "SU" if m[1].upper() == "SU" else f"{m[1].upper()}-"
        return {"sentencia.htm": Pagina(f"https://www.corteconstitucional.gov.co/relatoria/{anio}/{sala}{int(m[2]):03d}-{m[3]}.htm")}

    def leer(self, numero: str, copias: dict[str, bytes]) -> Resolucion:
        lineas = parrafos_html(copias["sentencia.htm"])
        tipo, cifra, anio = re.fullmatch(r"(?i)(C|T|SU)-?(\d{1,4})-(\d{2})", numero.strip()).groups()
        titulo = f"Sentencia {tipo.upper()}{'' if tipo.upper() == 'SU' else '-'}{int(cifra):03d}/{anio}"
        suyo = re.compile(r"(?i)Sentencia\s*(?:No\.?\s*)?" + tipo + r"\W*0*" + str(int(cifra)) + r"\s*(?:/|-|de\s+(?:19|20))\s*" + anio)
        inicio = next((k for k, x in enumerate(lineas) if suyo.search(x)), None)
        if inicio is None:  # la página responde igual cuando la sentencia no existe
            raise FuenteNoDisponible(f"La relatoría no muestra la {titulo}.")
        fecha = next((f for r in (_FECHA_ANTIGUA, _CIUDAD, _APROBADA) for x in lineas[inicio:] if r.match(x) and (f := fecha_en(x))), None)
        if not fecha or fecha[2:4] != anio:
            raise ValueError(f"{titulo}: no se encontró el renglón «Bogotá, D.C.» con su fecha.")
        numeros = next((n for x in lineas[inicio:] if _EXPEDIENTE.match(x) and (n := _NUMERO.findall(x))), [])
        numeros = [re.sub(r"\s+|\.$", "", n) for n in numeros]
        numeros = [n for n in numeros if re.match(r"[A-Z]", n)] or numeros
        resuelve = [k for k, x in enumerate(lineas) if _RESUELVE.match(x)]
        # la decisión acaba en «Notifíquese…» o, si falta, en la primera firma (un nombre y debajo su cargo)
        cierre = next((k for k, x in enumerate(lineas[:-1]) if resuelve and k > resuelve[0] and (_FIN.match(x) or _FIRMA.match(lineas[k + 1]))), None)
        if cierre is None:
            raise ValueError(f"{titulo}: no se encontró dónde empieza y termina la decisión.")
        decision = lineas[max(k for k in resuelve if k < cierre) + 1 : cierre]
        decision = [x for x in decision if re.search(r"\w", x)]
        temas = [x for x in lineas[inicio + 1 : inicio + 200] if re.match(r"[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ ,./()\d]{7,}-\S", x)]
        return Resolucion(expediente=" y ".join(filter(None, (", ".join(numeros[:-1]), *numeros[-1:]))), fecha=fecha, decision=decision, titulo=f"{titulo}, Corte Constitucional de Colombia", temas=temas)
