"""Fuentes oficiales de Colombia y Chile (la lectura de cada sitio está en ``fuentes_vivo``)."""

from __future__ import annotations

from typing import Any, Iterable

from .. import fuentes_vivo
from .base import ArticuloFuente, Conector, FuenteNoDisponible, NormaFuente


class _EnVivo(Conector):
    pais = ""
    emisor = ""
    oficial = True

    def buscar(self, **o: Any) -> dict[str, Any]:
        return fuentes_vivo.buscar_norma_externa(self.pais, **o)

    def obtener(self, **o: Any) -> Iterable[NormaFuente]:
        fuentes_vivo.olvidar_respuestas()
        datos = fuentes_vivo.obtener_norma_externa(self.pais, incluir_texto=True, **o)
        if datos.get("encontrada") is False or datos.get("disponible") is False or datos.get("error"):
            raise FuenteNoDisponible(str(datos.get("error") or datos.get("motivo") or datos.get("nota") or datos))
        if datos.get("norma_reemplazada") and not o.get("fecha"):  # con una fecha se pide a propósito el texto de entonces
            raise FuenteNoDisponible(f"{datos['aviso']} Si necesitas el texto antiguo, pídelo con la fecha en que regía.")
        # Un artículo que nunca se modificó rige desde que se publicó la ley. De los demás la fuente no da la fecha del
        # cambio: quedan con la del texto consultado, que es lo único comprobado
        publicada = datos.get("fecha_publicacion")
        arts = []
        for i, a in enumerate(datos.get("articulos") or [], 1):
            extra = {"id_parte_bcn": str(a["id_parte_bcn"])} if a.get("id_parte_bcn") else {}
            arts.append(ArticuloFuente(numero=str(a.get("numero") or i).strip(), titulo=str(a.get("titulo") or "").strip(),
                                       texto=str(a.get("texto") or "").strip(), estado=str(a.get("estado") or "VIGENTE").upper(),
                                       vigente_desde=a.get("version_desde") or (publicada if a.get("modificado") is False else None), notas=list(a.get("notas_vigencia") or []), extra=extra))
        titulo = datos.get("titulo") or datos.get("titulo_pagina") or ""
        yield NormaFuente(
            jurisdiccion=self.pais, titulo=titulo, articulos=arts, fecha_publicacion=publicada,
            norma_id=datos.get("norma_id_sugerido"), tipo="LEY_ESTATUTARIA" if titulo.lower().startswith("ley estatutaria") else datos.get("tipo") or o.get("tipo"), numero=datos.get("numero"),
            version_a=datos.get("version_a"), derogada=bool(datos.get("norma_derogada") or datos.get("norma_reemplazada")), emisor=self.emisor,
            fuente=datos.get("fuente") or "", fuente_oficial=datos.get("fuente_oficial") or "",
            extra={"id_bcn": str(datos["id_norma"])} if self.pais == "cl" and datos.get("id_norma") else {},
        )


class BcnChile(_EnVivo):
    nombre = "bcn_cl"
    pais = "cl"
    emisor = "Congreso Nacional de Chile"
    descripcion = "Chile: BCN LeyChile (necesita una clave gratuita en IUSGRAPH_BCN_API_KEY)"
    opciones = {"id_norma": "ID en LeyChile", "tipo": "ley, dl, dfl, decreto", "numero": "", "nombre": "", "fecha": "versión a esa fecha"}


class SenadoColombia(_EnVivo):
    nombre = "senado_co"
    pais = "co"
    emisor = "Congreso de la República de Colombia"
    descripcion = "Colombia: Secretaría del Senado (Constitución, leyes y algunos decretos)"
    opciones = {"tipo": "ley, decreto, acto legislativo", "numero": "", "anio": "", "nombre": "constitucion, codigo civil…"}
