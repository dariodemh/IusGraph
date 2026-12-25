"""Reformas que el SPIJ anota al pie de un artículo sin cambiar su texto.

Pasa sobre todo en los textos únicos ordenados: la ley que reforma cambia la ley que el TUO recoge, y el SPIJ avisa con una
nota («se dispone la modificación del artículo 22 de la Ley 30364, correspondiendo al artículo 32 en el presente TUO»). El texto
nuevo está al final del mismo documento, bajo «TEXTO MODIFICATORIO», o en la propia ley que reforma. Aquí la nota se vuelve a
escribir con la forma que el consolidador ya entiende («Artículo modificado por…, cuyo texto es el siguiente: “…”»), con el texto
copiado de uno de esos dos lugares. Si no está en ninguno, la nota queda como venía y el consolidador avisa en la ficha.
"""

from __future__ import annotations

import re
from collections.abc import Callable

_APENDICE_RE = re.compile(r"(?m)^[ \t]*TEXTOS?[ \t]+(?:MODIFICATORIO|INCORPORADO)S?[ \t]*:?[ \t]*$")
_NUM = r"\d+(?:[ \t]*-[ \t]*[A-ZÑ]\b)?"
_ENCABEZADO_RE = re.compile(rf"^[ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+({_NUM})[°º]?[ \t]*(?:\.[ \t]*[-–]?|[-–:])", re.IGNORECASE)
_NOTA_RE = re.compile(r"^[ \t]*\((?:\*+|\d{1,2})\)[ \t]*(?=De conformidad con\b)", re.IGNORECASE)
_CAMBIO_RE = re.compile(
    r"^(?P<ini>De conformidad con (?:el|la|los|las) (?P<disp>.+?),?[ \t]+public(?:ad[oa]|ó)[ \t]+(?:en[ \t]+)?el[ \t]+(?P<fecha>\d{1,2}[ \t]+(?:de[ \t]+)?[a-z]+[ \t]+(?:de[ \t]+)?\d{4}))[ \t]*,?[ \t]*"
    r"se[ \t]+(?:(?:dispone|dispuso)[ \t]+(?:la[ \t]+)?)?(?P<accion>modific|derog|incorpor)\w*[ \t]+(?:lo dispuesto en[ \t]+)?(?:(?:del?|el|la|los|las)[ \t]+){0,2}(?P<alcance>.+)$",
    re.IGNORECASE | re.DOTALL)
_PARTE_RE = re.compile(r"(?i)\b(?:p[áa]rrafos?|literal(?:es)?|incisos?|numeral(?:es)?|ac[áa]pites?|extremo|ep[íi]grafe|[íi]tems?|rubros?|tabla|nota)\b")
_ELIPSIS_RE = re.compile(r"[(\[]\s*(?:\.\s*){1,3}[)\]]|[(\[]\s*…\s*[)\]]")
_ROTULO_RE = re.compile(r"^[ \t]*[\"“]?[ \t]*(?:\d+(?:\.\d+)*[.)\-]|\d+(?:\.\d+)+\b|[a-zñ]{1,2}[.)]|\([a-zñivx]{1,4}\)|[ivx]+[.)]|[-–•])[ \t]*")


def _parrafos(texto: str) -> str:
    """Une los renglones partidos por el formato: un párrafo termina en un renglón vacío, un punto o donde empieza un inciso."""
    salida: list[str] = []
    abierto = titulo = False
    for ln in texto.split("\n"):
        s = re.sub(r"[ \t\xa0]+", " ", ln).strip()
        if not s:
            abierto = titulo = False
            continue
        if titulo and abierto:  # «Artículo 834. Inclusión de otro heredero y audiencia⏎Dentro⏎de los quince días…»: el título acaba en su renglón
            epigrafe = salida[-1][_ENCABEZADO_RE.match(salida[-1]).end() :].strip()
            if re.match(r"[A-ZÁÉÍÓÚÑ]", s) and 8 <= len(epigrafe) <= 160 and not re.search(r"(?i)(?:,|\b(?:de|del|la|las|el|los|en|y|o|a|al|por|para|con|su|sus|que|se))$", epigrafe):
                abierto = titulo = False
        if abierto and not _ROTULO_RE.match(s) and not _ELIPSIS_RE.match(s) and not _ELIPSIS_RE.search(salida[-1][-8:]):
            salida[-1] += " " + s
        else:
            salida.append(s)
            titulo = len(salida) == 1 and bool(_ENCABEZADO_RE.match(s))
        abierto = not re.search(r"[.:;][\"”]?$", s) and not re.fullmatch(r"(?:\d+(?:\.\d+)*[.)]?|[a-zñ]{1,2}[.)])", s) or bool(re.fullmatch(r"(?:\d+(?:\.\d+)*[.)]?|[a-zñ]{1,2}[.)])", s))
    return "\n\n".join(salida)


def _limpio(texto: str) -> str:
    """Sin las comillas con que la ley cita el texto nuevo."""
    t = texto.strip()
    t = re.sub(r"^[\"“«]\s*", "", t)
    return re.sub(r"\s*[\"”»]\s*\.?\s*$", "", t).strip()


def _clave(numero: str) -> str:
    return re.sub(r"\s+", "", numero).upper()


def articulos_citados(texto: str) -> list[tuple[str, str]]:
    """Artículos que una ley transcribe entre comillas: [(número, texto con su encabezado)]."""
    salida: list[tuple[str, list[str]]] = []
    dentro = False
    for ln in texto.split("\n"):
        abre = bool(re.match(r"[ \t]*[\"“«]", ln))
        if (m := _ENCABEZADO_RE.match(ln)) and (abre or dentro):
            salida.append((_clave(m.group(1)), []))
            dentro = True
        elif not dentro:
            continue
        elif re.match(r"[ \t]*(?:AP[ÉE]NDICE|ANEXO)\b", ln):  # la misma ley cambia también un anexo: no es parte del artículo
            dentro = False
            continue
        salida[-1][1].append(ln)
        if re.search(r"[\"”»]\s*\.?\s*(?:\(\*+\))?\s*$", ln) and ln.count("”") > ln.count("“") - (1 if abre else 0) and len(ln.strip()) > 1:
            dentro = False
    return [(n, _limpio("\n".join(ls))) for n, ls in salida]


def _apendice(texto: str) -> tuple[str, list[tuple[str, str]]]:
    cortes = [m for m in _APENDICE_RE.finditer(texto)]
    if not cortes:
        return texto, []
    bloques: list[tuple[str, str]] = []
    for k, m in enumerate(cortes):
        trozo = texto[m.end() : cortes[k + 1].start() if k + 1 < len(cortes) else len(texto)].strip("\n \t\xa0")
        trozo = re.sub(r"^Fecha de publicaci[óo]n:[^\n]*\n\s*", "", trozo)
        if "INCORPORADO" in m.group(0):  # puede traer varios artículos seguidos
            bloques += [(n, _parrafos(t)) for n, t in articulos_citados(trozo)]
            continue
        enc = _ENCABEZADO_RE.match(trozo)
        bloques.append((_clave(enc.group(1)) if enc else "", _limpio(_parrafos(trozo))))
    return texto[: cortes[0].start()], bloques


_MESES = {m: i for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(), 1)} | {"setiembre": 9}


def _publicada(nota: str) -> tuple[int, int, int] | None:
    m = re.search(r"(?i)publicad[oa]s?,?\s+(?:en\s+el\s+Diario\s+Oficial\s+El\s+Peruano,?\s+)?el\s+(\d{1,2})(?:\s+(?:de\s+)?([a-z]+)\s+(?:de\s+|del\s+)?|[-./](\d{1,2})[-./])(\d{4})", nota)
    mes = m and (_MESES.get(m[2].lower()) if m[2] else int(m[3]))
    return (int(m[4]), mes, int(m[1])) if mes else None


def _ley_de(nota: str) -> str | None:
    m = re.search(r"\[(H\d+)\]", nota)
    return m.group(1) if m else None


def _fuente(m: re.Match, plana: str) -> str:
    """«el Artículo 1 de la Ley Nº 32377 [H…], publicada el 07 junio 2025. La citada ley entra en vigencia…»."""
    vig = " ".join(x.strip(" .") for x in re.split(r"(?<=[a-z\])\d])\.\s+", m.group("alcance"))
                   if re.search(r"(?i)\bentr[aóe]\w*\s+en\s+(?:vigencia|vigor)|\bregir[áa]|\brige\b", x) and "correspondiendo" not in x)
    norma = m.group("disp").strip()
    articulo = re.match(r"(?i)de conformidad con (el|la|los|las)", plana).group(1).lower()
    publicada = "publicada" if re.search(r"(?i)\b(?:Ley|Resoluci[óo]n)\b", norma) and not re.search(r"(?i)\bDecreto\b", norma) else "publicado"
    return f"{articulo} {norma}, {publicada} el {m.group('fecha')}" + (f". {vig}" if vig else "")


def _redactado_debajo(nota: str) -> str | None:
    """«…se dispuso la modificación del numeral 4, quedando redactado el presente artículo de la siguiente manera:» y el texto debajo."""
    plana = re.sub(r"\s+", " ", nota).strip()
    m = _CAMBIO_RE.match(plana)
    fin = re.search(r"(?i),?\s*quedando\s+redactad[oa]\s+(?:el|la)\s+(?:presente|referid[oa])\s+(art[íi]culo|numeral|literal|inciso|p[áa]rrafo)\b[^:]{0,20}de\s+la\s+siguiente\s+manera\s*:$", plana)
    if not m or not fin or m.group("accion").lower() != "modific":
        return None
    return f"{fin.group(1).capitalize()} modificado por {_fuente(m, plana)}, cuyo texto es el siguiente:"


def _incorporar(alcance: str, fuente: str, actual: str, existentes: set[str], tomar: Callable[[str], str | None]) -> str | None:
    """«se incorporan los artículos 33-C, 33-D y 33-E en la Ley 26979», anotado en el artículo 33-B del TUO.

    El TUO puede tener otra numeración que la ley: solo se agregan si siguen al artículo donde está la nota y ese número está libre.
    """
    m = re.match(rf"(?i)(?:art[íi]culos?\s+)((?:{_NUM}(?:\s*,\s*|\s+y\s+)?)+)\s*(?:en|a|al)\b", alcance)
    if not m:
        return None
    piezas = []
    for n in (_clave(x) for x in re.findall(_NUM, m.group(1))):
        base = int(re.match(r"\d+", n).group())
        texto = tomar(n)
        if n in existentes or not texto or _ELIPSIS_RE.search(texto) or base - int(re.match(r"\d+", actual).group()) not in (0, 1) or ("-" in n) == (base != int(re.match(r"\d+", actual).group())):
            return None
        cuerpo = texto[_ENCABEZADO_RE.match(texto).end() :].strip()
        piezas.append(f"“Artículo {n}.- {cuerpo}” (*)\n\n(*) Artículo incorporado por {fuente}.")
    return "\n\n".join(piezas)


def _reescribir(nota: str, actual: str, tomar: Callable[[str, str | None], str | None], existentes: set[str]) -> str | None:
    plana = re.sub(r"\s+", " ", nota).strip()
    m = _CAMBIO_RE.match(plana)
    if not m or not actual or re.search(r"(?i)\bprogresiva(?:mente)?\b", plana):  # por etapas: hay que mirar la ley
        return None
    alcance = m.group("alcance")
    fuente = _fuente(m, plana)
    if m.group("accion").lower() == "incorpor":
        return _incorporar(alcance, fuente, actual, existentes, lambda n: tomar(n, _ley_de(nota)))
    madre = re.search(rf"(?i)\bart[íi]culo\s+({_NUM})\s*,?\s+(?:de\b|del\b|en\b|y\s+(?:el|la)\b)", alcance)
    if not madre:
        return None
    corresponde = re.search(rf"(?i)correspondiendo\s+al?\s+(?:presente\b|art[íi]culo\s+({_NUM}))", alcance)
    destino = _clave(corresponde.group(1)) if corresponde and corresponde.group(1) else (actual if corresponde else _clave(madre.group(1)))
    if destino != actual:
        return None
    parte = alcance[: madre.start()].strip(" ,")
    parcial = bool(_PARTE_RE.search(parte))
    if parcial and m.group("accion").lower() != "modific":
        return None
    if m.group("accion").lower() == "derog":
        return f"(*) Artículo derogado por {fuente}."
    nuevo = tomar(_clave(madre.group(1)), _ley_de(nota))
    if not nuevo:
        return None
    if parcial and not _ELIPSIS_RE.search(nuevo):  # sin «[…]» no se sabe qué parte del artículo sigue igual
        return None
    enc = _ENCABEZADO_RE.match(nuevo)
    cuerpo = nuevo[enc.end() :].strip() if enc else nuevo
    if (en_ley := _clave(madre.group(1))) != actual:  # el numeral 114.1 de la ley es el 125.1 del TUO, según la propia nota
        cuerpo = re.sub(rf"(?m)^(\W*){re.escape(en_ley)}\.(?=\d)", rf"\g<1>{actual}.", cuerpo)
    separa = "\n\n" if _ELIPSIS_RE.match(cuerpo) else " "  # «Artículo 57. […]»: los puntos no son su título
    return f"(*) Artículo modificado por {fuente}, cuyo texto es el siguiente:\n\n“Artículo {actual}.-{separa}{cuerpo}”"


_ANUNCIO_RE = re.compile(
    r"(?m)^(?P<nota>[^\S\n]*\((?:\*+|\d{1,2})\)[^\n]*?),?[^\S\n]*(?:"
    r"cuyo[^\S\n]+tex?to[^\S\n]+(?:es|ser[áa]|fue)[^\S\n]+el[^\S\n]+siguiente|"
    r"quedando[^\S\n]+(?:subsistente|redactad[oa]s?)\b[^\n:]{0,60}?[^\S\n](?:con[^\S\n]+el[^\S\n]+(?:siguiente[^\S\n]+(?:contenido|texto)|texto[^\S\n]+siguiente)|de[^\S\n]+la[^\S\n]+siguiente[^\S\n]+(?:manera|forma))|"
    r"quedando[^\S\n]+el[^\S\n]+presente[^\S\n]+art[íi]culo[^\S\n]+redactado[^\S\n]+de[^\S\n]+la[^\S\n]+siguiente[^\S\n]+manera|"
    r"con[^\S\n]+el[^\S\n]+siguiente[^\S\n]+texto|en[^\S\n]+los[^\S\n]+(?:t[ée]rminos[^\S\n]+siguientes|siguientes[^\S\n]+t[ée]rminos))"
    r"[^\S\n]*[.:]*[^\S\n]*[.:]?[^\S\n]*(?:\(\*+\)[^\S\n]*(?:RECTIFICADO|NOTA)[^\n]*)?$(?=(?:[^\S\n]*\n)+[^\S\n]*[\"“])",
    re.IGNORECASE)


def uniformar_anuncios(texto: str) -> str:
    """«…cuyo texto será el siguiente:», «…quedando redactado de la siguiente forma:» se leen como «…cuyo texto es el siguiente:»."""
    texto = re.sub(  # antes que nada: la nota que dice «se dispuso la modificación…, quedando redactado el presente artículo…» dice qué se copia debajo
        r"(?m)^([ \t]*\((?:\*+|\d{1,2})\)[ \t]*)(De conformidad con\b[^\n]*quedando redactad[^\n]*:)[ \t]*$",
        lambda m: m.group(1) + (_redactado_debajo(m.group(2)) or m.group(2)), texto)
    texto = _ANUNCIO_RE.sub(lambda m: m.group(0) if m.group(0).rstrip().endswith("cuyo texto es el siguiente:")
                            else re.sub(r"[\s,]+$", "", m.group("nota")) + ", cuyo texto es el siguiente:", texto)
    texto = re.sub(  # «…se incorpora el séptimo párrafo en el presente literal d), cuyo texto es el siguiente:» y debajo se copia el literal d) entero
        r"(?m)^([ \t]*\((?:\*+|\d{1,2})\)[ \t]*)(De conformidad con [^\n]+?,?[ \t]+public[^\n]+?),?[ \t]+se[ \t]+(?:incorpora|modifica)[^\n]*\ben[ \t]+el[ \t]+presente[ \t]+"
        r"(literal|numeral|inciso)[ \t]+(\w+)\)?[ \t]*,?[ \t]*cuyo[ \t]+texto[ \t]+es[ \t]+el[ \t]+siguiente:[ \t]*$(?=\s*[\"“]\s*\4[).])",
        lambda m: f"{m.group(1)}{m.group(3).capitalize()} modificado por {re.sub(r'^De conformidad con ', '', m.group(2))}, cuyo texto es el siguiente:", texto)
    return texto


_ESTRUCTURA_RE = re.compile(r"^[ \t]*[\"“«]?[ \t]*(?:LIBRO|SECCI[ÓO]N|T[ÍI]TULO|SUBCAP[ÍI]TULO|CAP[ÍI]TULO|DISPOSICI[ÓO]N|DISPOSICIONES)\b", re.IGNORECASE)


def _al_final(salida: list[str], pendientes: list[str]) -> None:
    """Pone las reformas parciales cuando acaba el artículo: la nota suele ir en medio y lo que sigue también es del artículo."""
    if not pendientes:
        return
    k = len(salida)
    while k and (not salida[k - 1].strip() or _ESTRUCTURA_RE.match(salida[k - 1]) or (salida[k - 1].isupper() and len(salida[k - 1].strip()) > 5)):
        k -= 1
    salida[k:k] = [x for p in dict.fromkeys(pendientes) for x in ("", p, "")]
    pendientes.clear()


def integrar(texto: str, leer_ley: Callable[[str], str | None] | None = None, aparte: frozenset[tuple[str, str]] = frozenset()) -> str:
    """Devuelve el texto con las reformas anotadas puestas en su artículo y sin el apéndice «TEXTO MODIFICATORIO».

    `aparte`: pares (artículo, número de la ley) que ya se aplican a mano y no hay que volver a aplicar.
    """
    cuerpo, bloques = _apendice(uniformar_anuncios(texto))
    usados: set[int] = set()
    leyes: dict[str, list[tuple[str, str]]] = {}

    def tomar(numero: str, ley: str | None) -> str | None:
        k = next((i for i, (n, _) in enumerate(bloques) if n == numero and i not in usados), None)
        propios: list[tuple[str, str]] = []
        if ley and leer_ley:
            if ley not in leyes:
                leyes[ley] = articulos_citados(leer_ley(ley) or "")
            propios = [t for t in leyes[ley] if t[0] == numero]
        if len(propios) == 1:  # el texto de la propia ley manda sobre la copia del apéndice
            return _parrafos(propios[0][1])
        if k is not None and sum(n == numero for n, _ in bloques) == 1:
            usados.add(k)
            return bloques[k][1]
        return None

    lineas = cuerpo.split("\n")

    def hay_posterior(i: int, nota: str) -> bool:
        """El artículo ya trae, puesta en su sitio, una reforma más nueva que esta: el texto de la ley anterior la borraría."""
        a = next((k for k in range(i, -1, -1) if _ENCABEZADO_RE.match(lineas[k]) and not re.match(r"[ \t]*[\"“«]", lineas[k])), 0)
        b = next((k for k in range(i + 1, len(lineas)) if _ENCABEZADO_RE.match(lineas[k]) and not re.match(r"[ \t]*[\"“«]", lineas[k])), len(lineas))
        propia = _publicada(re.sub(r"\s+", " ", nota))
        for k in range(a, b):
            if not re.match(r"[ \t]*\((?:\*+|\d{1,2})\)", lineas[k]):
                continue
            entera = re.split(r"\n[ \t\xa0]*(?:\n|\((?:\*+|\d{1,2})\))", "\n".join(lineas[k:b]), maxsplit=1)[0].replace("\n", " ")  # el formato parte la nota en renglones
            if not re.search(r"(?i)^[ \t]*\(\S+\)\s*De\s+conformidad\s+con\b", entera) and (f := _publicada(entera)) and propia and f > propia:
                return True
        return False

    salida: list[str] = []
    existentes = {_clave(m.group(1)) for ln in lineas if (m := _ENCABEZADO_RE.match(ln))}
    actual = ""
    pendientes: list[str] = []
    i = 0
    while i < len(lineas):
        ln = lineas[i]
        if (enc := _ENCABEZADO_RE.match(ln)) and not re.match(r"[ \t]*[\"“«]", ln):
            _al_final(salida, pendientes)
            actual = _clave(enc.group(1))
        elif pendientes and re.match(r"[ \t]*(?:[ÚU]NICA[ \t]+)?DISPOSICI(?:[ÓO]N|ONES)[ \t]+[A-ZÁÉÍÓÚ, \t]+(?:\([*\d]+\)[ \t]*)*$", ln):
            _al_final(salida, pendientes)  # las del último artículo no pueden acabar en las disposiciones finales
        if not _NOTA_RE.match(ln):
            salida.append(ln)
            i += 1
            continue
        j = i + 1
        while j < len(lineas) and lineas[j].strip() and not lineas[j - 1].rstrip().endswith(":") and not re.match(r"[ \t]*\((?:\*+|\d{1,2})\)", lineas[j]) and not _ENCABEZADO_RE.match(lineas[j]) and not (
                _ESTRUCTURA_RE.match(lineas[j]) and lineas[j].isupper()):
            j += 1
        bloque = "\n".join(lineas[i:j])
        nota = _NOTA_RE.sub("", bloque, count=1)
        a_mano = any(a == actual and re.search(rf"\b{re.escape(ley)}\b", nota) for a, ley in aparte)
        nueva = None if a_mano or hay_posterior(i, nota) or re.search(r"(?i)texto\s+es\s+el\s+siguiente\s*:?\s*$", nota) else _reescribir(nota, actual, tomar, existentes)
        if nueva and (pendientes or _ELIPSIS_RE.search(nueva)):  # las que siguen también esperan, para no cambiar el orden
            pendientes.append(nueva)
        elif nueva:
            salida += ["", nueva, ""]
        salida += lineas[i:j]
        i = j
    _al_final(salida, pendientes)
    return "\n".join(salida)
