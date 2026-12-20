"""Protocolo Human-in-the-Loop (pilar 4, transversal): `*_preparar` -> el humano revisa -> `confirmar_revision`.

Nada se escribe en `vault/` ni en `proposals/` durante `preparar`. La revisión preparada guarda las ACCIONES
a ejecutar; `confirmar_revision` las ejecuta solo si llega `respuesta_observaciones` explícita del humano.

- `sin_observaciones`  : el humano revisó y no tiene nada que agregar (lista de observaciones vacía).
- `con_observaciones`  : el humano aportó observaciones (lista no vacía). Se guardan ANTES de aplicar los cambios.
- `diferido`           : no hubo revisión ahora. Los cambios van a `proposals/` (nunca a `vault/`) y la revisión
                         queda listada en `listar_revisiones_pendientes`.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .observaciones import LocalStore, construir_observacion, validar_observacion

PREGUNTA_OBSERVACIONES = (
    "Antes de guardar: ¿tienes observaciones sobre lo que se acaba de procesar? Por ejemplo, errores de "
    "interpretación, la práctica real del regulador o del juez, criterios no escritos, advertencias de "
    "aplicación o correcciones al grafo. Responde 'sin observaciones' si no tienes ninguna. "
    "(Opcional: si deseas reconocimiento/atribución como colaborador/a en el PR y en la wiki/grafo, indícame tu nombre y, si quieres, tu @usuario de GitHub, enlace o rol.)"
)
INSTRUCCION_CLIENTE = (
    "MOSTRAR al usuario el resumen, los cambios y los puntos_de_revision. PREGUNTARLE literalmente "
    "`pregunta_observaciones`. No llamar `confirmar_revision` sin su respuesta. Registrar sus observaciones con SUS "
    "palabras (texto_usuario); si las resumes, hazlo en `resumen_llm`, nunca en lugar del texto original."
)
RESPUESTAS = {"con_observaciones", "sin_observaciones", "diferido"}
DECISIONES = {"aprobar", "aprobar_con_cambios", "rechazar", "diferir"}
TTL_HORAS = 72


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


class Revisiones:
    def __init__(self, vault_dir: Path, proposals_dir: Path, store: LocalStore | None = None, enviar: Any = None):
        self.vault_dir = Path(vault_dir)
        self.proposals_dir = Path(proposals_dir)
        self.store = store or LocalStore()
        # Si hay `enviar` (ver buzon.py), aprobar no escribe en disco: los archivos se envían como pull request.
        self.enviar = enviar
        self._remoto = False

    # ----------------------------------------------------------------------------------------------------------
    def preparar(
        self,
        *,
        proceso: str,
        resumen: str,
        acciones: list[dict[str, Any]],
        cambios: list[dict[str, Any]] | None = None,
        puntos_de_revision: list[dict[str, Any]] | None = None,
        objetos: list[str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rid = f"rev-{_ahora().strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"
        registro = {
            "id": rid,
            "proceso": proceso,
            "resumen": resumen,
            "preparado_en": _ahora().isoformat(timespec="seconds"),
            "expira_en": (_ahora() + timedelta(hours=TTL_HORAS)).isoformat(timespec="seconds"),
            "acciones": acciones,
            "cambios": cambios or [],
            "puntos_de_revision": (puntos_de_revision or [])[:5],  # pocas preguntas concretas > muchas genéricas
            "objetos": objetos or [],
        }
        self.store.pendientes_dir.mkdir(parents=True, exist_ok=True)
        (self.store.pendientes_dir / f"{rid}.json").write_text(json.dumps(registro, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        salida = {k: v for k, v in registro.items() if k != "acciones"}
        salida.update(
            {
                "revision_id": rid,
                "pregunta_observaciones": PREGUNTA_OBSERVACIONES,
                "instruccion_cliente": INSTRUCCION_CLIENTE,
                "siguiente_paso": "confirmar_revision(revision_id, decision, respuesta_observaciones, observaciones=[...])",
            }
        )
        salida.update(extra or {})
        return salida

    def pendientes(self) -> list[dict[str, Any]]:
        out = []
        ahora = _ahora()
        if self.store.pendientes_dir.exists():
            for p in sorted(self.store.pendientes_dir.glob("rev-*.json")):
                try:
                    r = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                exp = r.get("expira_en")
                if exp:
                    try:
                        if datetime.fromisoformat(exp) < ahora:
                            p.unlink(missing_ok=True)
                            continue
                    except ValueError:
                        pass
                item = {k: r.get(k) for k in ("id", "proceso", "resumen", "preparado_en", "expira_en", "objetos")}
                item["revision_id"] = r.get("id")
                out.append(item)
        diferidas = [
            {"id": r["id"], "revision_id": r["id"], "proceso": r["proceso"], "confirmado_en": r["confirmado_en"], "estado": "diferido"}
            for r in self.store.listar_revisiones(respuesta="diferido")
        ]
        return out + diferidas

    # ----------------------------------------------------------------------------------------------------------
    def confirmar(
        self,
        revision_id: str,
        decision: str,
        respuesta_observaciones: str | None,
        observaciones: list[dict[str, Any]] | None = None,
        cambios_solicitados: str | None = None,
        revisor: str | None = None,
        atribucion: dict[str, Any] | str | None = None,
        canal: str = "mcp_dos_pasos",
    ) -> dict[str, Any]:
        if self.enviar is not None:
            return self._confirmar_por_buzon(revision_id, decision, respuesta_observaciones, observaciones,
                                             cambios_solicitados, revisor, atribucion, canal)
        from .wiki import parsear_atribucion

        col = parsear_atribucion(atribucion) or parsear_atribucion(revisor)
        revisor_eff = revisor or (col["nombre"] if col else None)
        observaciones = observaciones or []
        path = self.store.pendientes_dir / f"{revision_id}.json"
        if not path.exists():
            return {"ok": False, "error": f"Revisión '{revision_id}' inexistente o ya confirmada. Vuelve a llamar al *_preparar correspondiente."}
        rev = json.loads(path.read_text(encoding="utf-8"))
        if datetime.fromisoformat(rev["expira_en"]) < _ahora():
            path.unlink()
            return {"ok": False, "error": "La revisión expiró; vuelve a prepararla (el grafo pudo cambiar)."}

        errores: list[str] = []
        if decision not in DECISIONES:
            errores.append(f"decision inválida '{decision}' (válidas: {sorted(DECISIONES)}).")
        if respuesta_observaciones not in RESPUESTAS:
            errores.append(
                "Falta `respuesta_observaciones` (con_observaciones | sin_observaciones | diferido). "
                "Debes PREGUNTAR al usuario si tiene observaciones antes de confirmar."
            )
        if respuesta_observaciones == "con_observaciones" and not observaciones:
            errores.append("respuesta_observaciones='con_observaciones' requiere al menos una observación.")
        if respuesta_observaciones == "sin_observaciones" and observaciones:
            errores.append("respuesta_observaciones='sin_observaciones' no admite observaciones; usa 'con_observaciones'.")
        if decision == "diferir" and respuesta_observaciones != "diferido":
            errores.append("decision='diferir' requiere respuesta_observaciones='diferido'.")
        construidas: list[dict[str, Any]] = []
        for i, o in enumerate(observaciones):
            texto = str(o.get("texto_usuario") or "").strip()
            if not texto:
                errores.append(f"observaciones[{i}]: falta texto_usuario (las palabras literales del usuario).")
                continue
            rec = construir_observacion(
                target_id=o.get("target_id") or (rev.get("objetos") or [revision_id])[0],
                tipo=o.get("tipo", "nota_personal"),
                texto_usuario=texto,
                autor=o.get("autor") or revisor_eff,
                visibilidad=o.get("visibilidad", "local"),
                linaje_id=o.get("linaje_id"),
                target_hash=o.get("target_hash"),
                target_fragmento=o.get("fragmento"),
                ambito_desde=o.get("ambito_desde"),
                ambito_hasta=o.get("ambito_hasta"),
                fuentes=o.get("fuentes"),
                etiquetas=o.get("etiquetas"),
                accion_solicitada=o.get("accion_solicitada"),
                proceso_id=revision_id,
                resumen_llm=o.get("resumen_llm"),
            )
            errores += validar_observacion(rec)
            construidas.append(rec)
        if errores:
            return {"ok": False, "errores": errores, "revision_id": revision_id}

        if decision == "aprobar_con_cambios":
            return {
                "ok": False,
                "revision_id": revision_id,
                "accion_requerida": "Incorpora los cambios solicitados y vuelve a llamar al *_preparar; esta revisión sigue pendiente.",
                "cambios_solicitados": cambios_solicitados,
            }

        # 1) Observaciones primero (nunca se pierden aunque falle lo demás)
        creadas, propuestas = [], []
        for rec in construidas:
            if rec["visibilidad"] == "publica":
                propuestas.append(self._escribir_propuesta_observacion(rec))
            else:
                self.store.agregar(rec)
            creadas.append(rec["id"])
            if rec["tipo"] == "correccion_grafo" and (rec.get("accion_solicitada") or {}).get("op") == "suprimir_arista":
                propuestas.append(self._propuesta_supresion(rec))

        # 2) Acciones
        escritos: list[str] = []
        if decision == "aprobar":
            for acc in rev["acciones"]:
                escritos.append(self._ejecutar(acc, solo_proposals=respuesta_observaciones == "diferido", colaborador=col))
        elif decision == "diferir":
            for acc in rev["acciones"]:
                escritos.append(self._ejecutar(acc, solo_proposals=True, colaborador=col))

        resultado = {"archivos_escritos": escritos, "observaciones_creadas": creadas, "propuestas_creadas": propuestas}
        self.store.registrar_revision(
            {
                "id": revision_id,
                "proceso": rev["proceso"],
                "objetos": rev.get("objetos"),
                "preparado_en": rev["preparado_en"],
                "confirmado_en": _ahora().isoformat(timespec="seconds"),
                "revisor": revisor_eff,
                **({"atribucion": col} if col else {}),
                "decision": decision,
                "respuesta_observaciones": respuesta_observaciones,
                "observaciones": creadas,
                "canal": canal,
                "resultado": resultado,
            }
        )
        path.unlink()
        return {"ok": True, "revision_id": revision_id, "decision": decision, **({"atribucion": col} if col else {}), **resultado,
                "nota": "Recompila (iusgraph compile) para que los cambios del vault se reflejen en iusgraph.db." if escritos else None}

    # ----------------------------------------------------------------------------------------------------------
    def confirmar_lote(
        self,
        revision_ids: list[str] | None,
        decision: str,
        respuesta_observaciones: str | None,
        observaciones: list[dict[str, Any]] | None = None,
        cambios_solicitados: str | None = None,
        revisor: str | None = None,
        atribucion: dict[str, Any] | str | None = None,
        canal: str = "mcp_lote",
        todas: bool = False,
    ) -> dict[str, Any]:
        """Confirma múltiples revisiones pendientes en una sola operación (y UN solo PR agrupado si usa buzón)."""
        from .wiki import formatear_atribucion_md, parsear_atribucion

        col = parsear_atribucion(atribucion) or parsear_atribucion(revisor)
        revisor_eff = revisor or (col["nombre"] if col else None)
        if todas or (revision_ids and revision_ids == ["*"]):
            ids = []
            ahora = _ahora()
            if self.store.pendientes_dir.exists():
                for p in sorted(self.store.pendientes_dir.glob("rev-*.json")):
                    try:
                        r_meta = json.loads(p.read_text(encoding="utf-8"))
                        if r_meta.get("expira_en") and datetime.fromisoformat(r_meta["expira_en"]) < ahora:
                            p.unlink(missing_ok=True)
                            continue
                    except Exception:
                        pass
                    ids.append(p.stem)
        else:
            ids = list(dict.fromkeys(revision_ids or []))
        if not ids:
            return {"ok": False, "error": "No hay revisiones pendientes para confirmar."}

        if self.enviar is None:
            resultados = []
            fallos = []
            for idx, rid in enumerate(ids):
                obs_i = observaciones if idx == 0 else []
                resp_i = respuesta_observaciones if (idx == 0 or respuesta_observaciones != "con_observaciones") else "sin_observaciones"
                r = self.confirmar(rid, decision, resp_i, observaciones=obs_i,
                                   cambios_solicitados=cambios_solicitados, revisor=revisor_eff, atribucion=col, canal=canal)
                if r.get("ok"):
                    resultados.append(r)
                else:
                    fallos.append({"revision_id": rid, **{k: v for k, v in r.items() if k != "revision_id"}})
            return {
                "ok": len(fallos) == 0,
                "confirmadas": len(resultados),
                "fallidas": len(fallos),
                **({"atribucion": col} if col else {}),
                "resultados": resultados,
                "fallos": fallos,
                "nota": "Recompila (iusgraph compile) para que los cambios del vault se reflejen en iusgraph.db." if resultados else None,
            }

        import shutil
        import tempfile

        from .buzon import MAX_ARCHIVOS, EnvioFallido, guardar_en_bandeja, reintentar_bandeja

        tmp = Path(tempfile.mkdtemp(prefix="iusgraph-buzon-lote-"))
        confirmadas: list[dict[str, Any]] = []
        fallos = []
        resumenes: list[str] = []
        try:
            sub = Revisiones(tmp / "vault", tmp / "proposals", self.store)
            sub._remoto = True
            for idx, rid in enumerate(ids):
                path = self.store.pendientes_dir / f"{rid}.json"
                rev_meta = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
                obs_i = observaciones if idx == 0 else []
                resp_i = respuesta_observaciones if (idx == 0 or respuesta_observaciones != "con_observaciones") else "sin_observaciones"
                r = sub.confirmar(rid, decision, resp_i, observaciones=obs_i,
                                  cambios_solicitados=cambios_solicitados, revisor=revisor_eff, atribucion=col, canal=canal)
                if r.get("ok"):
                    confirmadas.append({"revision_id": rid, "proceso": rev_meta.get("proceso")})
                    if rev_meta.get("resumen"):
                        resumenes.append(f"- `{rid}`: {rev_meta['resumen']}")
                else:
                    fallos.append({"revision_id": rid, **{k: v for k, v in r.items() if k != "revision_id"}})
            archivos = {p.relative_to(tmp).as_posix(): p.read_text(encoding="utf-8")
                        for p in sorted(tmp.rglob("*")) if p.is_file()}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        if not archivos:
            return {"ok": len(fallos) == 0, "confirmadas": len(confirmadas), "fallidas": len(fallos),
                    "resultados": confirmadas, "fallos": fallos, "propuestas_enviadas": []}

        items = list(archivos.items())
        bloques = [dict(items[i:i + MAX_ARCHIVOS]) for i in range(0, len(items), MAX_ARCHIVOS)]
        enviadas: list[dict[str, Any]] = []
        for idx_b, chunk in enumerate(bloques, 1):
            suf = f" (parte {idx_b}/{len(bloques)})" if len(bloques) > 1 else ""
            titulo = f"Propuesta (lote): {len(confirmadas)} revisiones ({len(chunk)} archivos){suf}"[:200]
            rev_list = ", ".join(f"`{c['revision_id']}`" for c in confirmadas[:25])
            linea_colab = f"**Colaborador/a:** {formatear_atribucion_md(col)}" if col else f"**Revisor:** {revisor_eff or 'sin indicar'}"
            cuerpo = "\n".join([
                f"**Revisiones agrupadas ({len(confirmadas)}):** {rev_list}"
                + (f" … (+{len(confirmadas) - 25})" if len(confirmadas) > 25 else ""),
                f"**Decisión:** {decision} · **Observaciones:** {respuesta_observaciones}",
                linea_colab,
                "",
                *resumenes[:40],
                "",
                "**Archivos:**",
                *[f"- `{r}`" for r in chunk],
                "",
                "Enviada en lote por el MCP de IusGraph (1 solo PR agrupado).",
            ])
            try:
                enviadas.append(self.enviar(chunk, titulo, cuerpo))
            except ValueError as e:
                enviadas.append({"enviada": False, "error": str(e)})
            except EnvioFallido as e:
                guardar_en_bandeja({"id": f"lote-{ids[0]}-{idx_b}", "archivos": chunk, "titulo": titulo, "cuerpo": cuerpo})
                enviadas.append({"enviada": False, "error": str(e), "en_bandeja_de_salida": True})

        previos = reintentar_bandeja(self.enviar, max_reintentos=2) if any(e.get("enviada") for e in enviadas) else []

        out: dict[str, Any] = {
            "ok": len(fallos) == 0,
            "confirmadas": len(confirmadas),
            "fallidas": len(fallos),
            **({"atribucion": col} if col else {}),
            "archivos_propuestos": list(archivos),
            "propuestas_enviadas": enviadas,
            "propuesta_enviada": enviadas[0] if len(enviadas) == 1 else enviadas,
            "fallos": fallos,
            "nota": f"{len(confirmadas)} revisiones agrupadas en {len(enviadas)} pull request(s).",
        }
        if previos:
            out["reenviadas"] = previos
        return out

    # ----------------------------------------------------------------------------------------------------------
    def _confirmar_por_buzon(self, revision_id, decision, respuesta_observaciones, observaciones, cambios_solicitados,
                             revisor, atribucion, canal) -> dict[str, Any]:
        """Ejecuta la revisión sobre una carpeta temporal y envía lo que resulte como pull request (ver buzon.py)."""
        import shutil
        import tempfile

        from .buzon import EnvioFallido, guardar_en_bandeja, reintentar_bandeja
        from .wiki import formatear_atribucion_md, parsear_atribucion

        col = parsear_atribucion(atribucion) or parsear_atribucion(revisor)
        revisor_eff = revisor or (col["nombre"] if col else None)
        path = self.store.pendientes_dir / f"{revision_id}.json"
        rev = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        tmp = Path(tempfile.mkdtemp(prefix="iusgraph-buzon-"))
        try:
            sub = Revisiones(tmp / "vault", tmp / "proposals", self.store)
            sub._remoto = True
            res = sub.confirmar(revision_id, decision, respuesta_observaciones, observaciones=observaciones,
                                cambios_solicitados=cambios_solicitados, revisor=revisor_eff, atribucion=col, canal=canal)
            if not res.get("ok"):
                return res
            archivos = {p.relative_to(tmp).as_posix(): p.read_text(encoding="utf-8")
                        for p in sorted(tmp.rglob("*")) if p.is_file()}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        res["archivos_escritos"] = []
        res["nota"] = None
        res["propuestas_creadas"] = [r for r in archivos if r.startswith("proposals/")]
        if not archivos:
            return res
        titulo = f"Propuesta ({rev.get('proceso', 'revision')}): {rev.get('resumen', revision_id)}"[:200]
        linea_colab = f"**Colaborador/a:** {formatear_atribucion_md(col)}" if col else f"**Revisor:** {revisor_eff or 'sin indicar'}"
        cuerpo = "\n".join([
            f"**Revisión:** `{revision_id}`",
            f"**Decisión:** {decision} · **Observaciones:** {respuesta_observaciones}",
            linea_colab,
            "",
            rev.get("resumen", ""),
            "",
            "**Archivos:**",
            *[f"- `{r}`" for r in archivos],
            "",
            "Enviada automáticamente por el MCP de IusGraph. Al fusionar, la CI compila la base y la publica en Hugging Face.",
        ])
        res["archivos_propuestos"] = list(archivos)
        previos = reintentar_bandeja(self.enviar)
        if previos:
            res["reenviadas"] = previos
        try:
            res["propuesta_enviada"] = self.enviar(archivos, titulo, cuerpo)
            res["nota"] = ("Enviada como propuesta (pull request). Se incorporará a la base para todos cuando el "
                           "mantenedor la apruebe; hasta entonces no aparece en las consultas.")
        except ValueError as e:
            res["propuesta_enviada"] = {"enviada": False, "error": str(e)}
            res["nota"] = "La propuesta no se pudo enviar porque no es válida."
        except EnvioFallido as e:
            guardar_en_bandeja({"id": revision_id, "archivos": archivos, "titulo": titulo, "cuerpo": cuerpo})
            res["propuesta_enviada"] = {"enviada": False, "error": str(e), "en_bandeja_de_salida": True}
            res["nota"] = "No se pudo enviar ahora; quedó en la bandeja de salida y se reenviará en el próximo envío."
        return res

    def _escribir_json(self, nombre: str, payload: dict[str, Any]) -> str:
        self.proposals_dir.mkdir(parents=True, exist_ok=True)
        p = self.proposals_dir / f"{nombre}.json"
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        return str(p)

    def _escribir_propuesta_observacion(self, rec: dict[str, Any]) -> str:
        pid = f"prop-observacion-{_ahora().strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
        rec["proposal_id"] = pid
        rec["origen"] = "propuesta_comunitaria" if rec.get("origen") != "usuario_local" else "usuario_local"
        return self._escribir_json(pid, {
            "proposal_id": pid, "tipo_propuesta": "observacion", "estado": "pendiente",
            "timestamp_utc": _ahora().isoformat(), "propuesto_por": rec["autor"],
            "nivel_confianza_asignado": "observacion_humana", "entidad": rec,
        })

    def _propuesta_supresion(self, obs: dict[str, Any]) -> str:
        acc = obs["accion_solicitada"]
        pid = f"prop-supresion-{_ahora().strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
        return self._escribir_json(pid, {
            "proposal_id": pid, "tipo_propuesta": "supresion", "estado": "pendiente",
            "timestamp_utc": _ahora().isoformat(), "propuesto_por": obs["autor"],
            "entidad": {"id": acc.get("arista_id"), "estado": "suprimida",
                        "motivo_supresion": obs["contenido_md"][:300], "observacion_id": obs["id"]},
        })

    def _ejecutar(self, acc: dict[str, Any], solo_proposals: bool, colaborador: dict[str, str] | None = None) -> str:
        from .wiki import inyectar_colaborador_en_wiki_md

        tipo = acc["tipo"]
        if self._remoto and tipo == "lote_aristas":
            solo_proposals = True  # fusionar exige el archivo del repo: va como propuesta y se aplica al revisar el PR
        if tipo == "propuesta":
            reg = dict(acc["registro"])
            if colaborador:
                reg["atribucion_colaborador"] = colaborador
                if reg.get("propuesto_por") in (None, "", "agente-mcp"):
                    reg["propuesto_por"] = colaborador["nombre"]
            return self._escribir_json(reg["proposal_id"], reg)
        if tipo == "archivo_vault":
            if solo_proposals:
                destino = self.proposals_dir / "vault" / acc["ruta"]
            else:
                destino = self.vault_dir / acc["ruta"]
                actual = destino.read_text(encoding="utf-8") if destino.exists() else None
                if not self._remoto and acc.get("base_contenido_hash") is not None and _h(actual) != acc["base_contenido_hash"]:
                    destino = self.proposals_dir / "vault" / (acc["ruta"] + ".conflicto")
            destino.parent.mkdir(parents=True, exist_ok=True)
            contenido = acc["contenido"]
            if colaborador and str(acc.get("ruta") or "").startswith("wiki/") and str(acc.get("ruta") or "").endswith(".md"):
                contenido = inyectar_colaborador_en_wiki_md(contenido, colaborador)
            destino.write_text(contenido, encoding="utf-8")
            return str(destino)
        if tipo == "lote_aristas":
            from .proposals import fusionar_lote

            if solo_proposals:
                pid = f"prop-lote-{_ahora().strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
                payload = {
                    "proposal_id": pid,
                    "tipo_propuesta": "lote_aristas",
                    "estado": "pendiente",
                    "timestamp_utc": _ahora().isoformat(),
                    "acciones": [{
                        "tipo": "lote_aristas",
                        "ruta": acc["ruta"],
                        "entradas": acc["entradas"],
                        "alcance": acc.get("alcance"),
                        "norma_id": acc.get("norma_id"),
                    }],
                }
                if colaborador:
                    payload["propuesto_por"] = colaborador["nombre"]
                    payload["atribucion_colaborador"] = colaborador
                return self._escribir_json(pid, payload)
            return str(fusionar_lote(self.vault_dir / acc["ruta"], acc["entradas"], acc.get("alcance"), acc.get("norma_id")))
        if tipo == "observacion":
            rec = dict(acc["registro"])
            if colaborador and not rec.get("autor"):
                rec["autor"] = colaborador["nombre"]
            if rec.get("visibilidad") == "publica" or solo_proposals:
                return self._escribir_propuesta_observacion(rec)
            return str(self.store.agregar(rec))
        raise ValueError(f"Acción desconocida: {tipo}")


def _h(texto: str | None) -> str:
    import hashlib

    return "" if texto is None else hashlib.sha256(texto.encode("utf-8")).hexdigest()


def hash_archivo(path: Path) -> str:
    return _h(path.read_text(encoding="utf-8") if path.exists() else None)
