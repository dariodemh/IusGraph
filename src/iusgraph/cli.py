"""Interfaz de línea de comandos para IusGraph (grafo jurídico multijurisdicción)."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

from . import proyecto
from .bill_evaluator import evaluate_bill
from .compiler import compile_vault
from .mcp_server import create_mcp_server, query_buscar_texto
from .models import TIPOS_OBSERVACION
from .observaciones import LocalStore, construir_observacion
from .revisiones import PREGUNTA_OBSERVACIONES
from .parser import load_vault
from .proposals import aplicar_propuesta, listar_propuestas
from .semantic_extractor import analyze_antinomies, extract_article_semantics
from .spij_ingest import write_norma_bundle_to_vault
from .validator import validate_vault
from .viewer import export_static_web, serve_local_viewer


def _tablas_de_wiki(vault: Path, db: Path) -> list[tuple[Path, str]]:
    """Páginas cuyas tablas de vigencia y evolución no coinciden con la base, y cómo quedarían (español y traducciones)."""
    from .traducciones import rehacer_tablas_en
    from .wiki import rehacer_tablas

    atrasadas = []
    for f in sorted((vault / "wiki").glob("*.md")):
        antes = f.read_text(encoding="utf-8")
        despues = rehacer_tablas(antes, db)
        if antes != despues:
            atrasadas.append((f, despues))
        g = vault.parent / "traducciones" / "en" / "wiki" / f.name
        if g.is_file() and (en := g.read_text(encoding="utf-8")) != (nueva := rehacer_tablas_en(despues, en)):
            atrasadas.append((g, nueva))
    return atrasadas


def _publicar_hf(args: argparse.Namespace) -> int:
    import glob
    import subprocess

    from .publicar import sincronizar_nucleo

    p = proyecto.cargar(args.vault)
    args.repo_id = args.repo_id or p.dataset
    args.refresh_url = p.mcp_base if args.refresh_url is None else args.refresh_url
    if not args.repo_id:
        print("[ERROR] Falta `dataset` en iusgraph.yaml (usuario/nombre en Hugging Face).", file=sys.stderr)
        return 1
    if not (args.full / "normas").exists():
        print(f"[ERROR] No encuentro el corpus completo en {args.full}.", file=sys.stderr)
        return 1
    sync = sincronizar_nucleo(args.vault, args.full, aplicar=not args.dry_run)
    print(f"Sincronización núcleo -> corpus completo: {len(sync.copiados)} nuevos, {len(sync.actualizados)} actualizados.")
    for rel in sync.copiados + sync.actualizados:
        print(f"  + {rel}")
    sumadas: list[str] = []
    if not args.dry_run:
        from .proposals import sumar_aceptadas

        sumadas, dejadas = sumar_aceptadas(Path("proposals"), args.full)
        print(f"Relaciones aceptadas en proposals/: se suman las de {len(sumadas)} propuestas.")
        for pid in dejadas:
            print(f"  {pid} cambia relaciones que ya están: revísala con `iusgraph apply-proposal`.")
    pendientes = [x for x in listar_propuestas(Path("proposals"), estado="pendiente", tipo=None).get("propuestas", []) if x["proposal_id"] not in sumadas]
    if pendientes:
        print(f"Aviso: {len(pendientes)} propuestas siguen en staging (proposals/) y NO se publican: "
              "promuévelas antes con `iusgraph apply-proposal`.")
    if args.dry_run:
        print("--dry-run: no se copió nada al corpus completo.")
    errors = validate_vault(args.full, completo=True)
    if errors:
        for err in errors:
            print(f"[ERROR] {err}", file=sys.stderr)
        return 1
    comprobador = Path(__file__).resolve().parents[2] / "scripts" / "comprobar_nucleo.py"
    if (args.full.parent / "_spij_cache").exists() and comprobador.exists() and subprocess.call([sys.executable, str(comprobador)]):
        print("[ERROR] Esas fichas del núcleo no coinciden con el texto oficial guardado. Corrígelas y vuelve a publicar.", file=sys.stderr)
        return 1
    counts = compile_vault(args.full, args.dist)
    db = args.dist / "iusgraph.db"
    n = sqlite3.connect(db).execute("SELECT count(*) FROM observaciones WHERE visibilidad = 'local'").fetchone()[0]
    fugas = [f for f in glob.glob(str(args.dist / "dataset" / "*.jsonl"))
             if '"visibilidad": "local"' in Path(f).read_text(encoding="utf-8")]
    if n or fugas:
        print(f"[ERROR] Observaciones locales en {args.dist}: {n} en SQLite, archivos: {fugas}", file=sys.stderr)
        return 1
    print(f"Compilado: {counts.get('articulos')} artículos, {counts.get('normas')} normas, {counts.get('aristas')} aristas.")
    atrasadas = _tablas_de_wiki(args.vault, db)
    if atrasadas:
        for ruta, _ in atrasadas:
            print(f"[ERROR] Las tablas de {ruta.as_posix()} no coinciden con las fechas de la base.", file=sys.stderr)
        print(f"Ponlas al día con `iusgraph wiki tablas --db {db.as_posix()} --aplicar` y vuelve a publicar.", file=sys.stderr)
        return 1
    if args.dry_run or args.sin_subir:
        return 0
    from .publicar import poner_cifras

    if cambiados := poner_cifras(db, Path(__file__).resolve().parents[2]):
        print(f"Cifras al día en {', '.join(cambiados)}. Inclúyelos en el próximo commit.")
    cmd = [sys.executable, str(Path(__file__).resolve().parents[2] / "scripts" / "push_to_hf.py"),
           "--repo-id", args.repo_id, "--dist-dir", str(args.dist / "dataset"), "--db", str(db),
           "--include-db", "--include-web", "--include-vault", str(args.full)]
    if args.permitir_reduccion:
        cmd.append("--permitir-reduccion")
    if args.retirar:
        cmd += ["--retirar", *args.retirar]
    rc = subprocess.call(cmd)
    if rc == 0:
        from .proposals import limpiar_propuestas_cerradas

        purgadas = limpiar_propuestas_cerradas(Path("proposals"))
        if purgadas:
            print(f"Limpieza post-HF: {len(purgadas)} propuestas cerradas eliminadas de proposals/ para mantener GitHub limpio.")
        if getattr(args, "sync_local_db", True):
            local_db = Path("dist/iusgraph.db")
            if db.exists() and db.resolve() != local_db.resolve():
                import shutil

                local_db.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(db, local_db)
                print(f"Base local sincronizada: {local_db} ({local_db.stat().st_size // 1024} KB).")
        refresh_url = getattr(args, "refresh_url", None)
        if refresh_url:
            _notificar_refresh_mcp(refresh_url)
        _reconstruir_web()
    return rc


def _reconstruir_web() -> None:
    """Pide a GitHub Actions regenerar la web con el corpus recién publicado, sin esperar a la reconstrucción diaria."""
    import shutil
    import subprocess

    gh = shutil.which("gh")
    ok = bool(gh and proyecto.actual().repositorio) and subprocess.call([gh, "workflow", "run", "deploy-web.yml", "--repo", proyecto.actual().repositorio]) == 0
    print("Web: reconstrucción solicitada." if ok else "Web: se actualizará en la reconstrucción diaria (no se pudo pedir ahora con `gh`).")


def _notificar_refresh_mcp(base_url: str) -> None:
    import os
    import urllib.request

    url = base_url.rstrip("/")
    if not url.endswith("/refresh"):
        url = f"{url}/refresh"
    headers = {"User-Agent": "IusGraph-CLI/0.5"}
    token = os.environ.get("IUSGRAPH_REFRESH_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=b"{}", headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()
            print(f"MCP público refrescado ({resp.status}): {body}")
    except Exception as exc:
        print(f"Aviso: no se pudo notificar refresh inmediato a {url} ({exc}); el servidor recargará en el siguiente ciclo.", file=sys.stderr)


def _flag_observaciones(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--respuesta-observaciones",
        choices=["sin_observaciones", "diferido"],
        default=None,
        help="Respuesta HITL en modo no interactivo (CI). Sin este flag y sin terminal, el comando se niega a escribir.",
    )


def _preguntar_observaciones(args: argparse.Namespace, proceso: str, target: str) -> tuple[str | None, list[dict]]:
    """Pregunta SIEMPRE por observaciones antes de escribir. Devuelve (respuesta, observaciones) o (None, []) si no hay respuesta."""
    if args.respuesta_observaciones:
        return args.respuesta_observaciones, []
    if not sys.stdin.isatty():
        print(
            f"[HITL] {proceso}: se requiere una respuesta sobre observaciones. Ejecuta en una terminal interactiva o usa "
            "--respuesta-observaciones sin_observaciones|diferido.",
            file=sys.stderr,
        )
        return None, []
    print(f"\n[{proceso}] {PREGUNTA_OBSERVACIONES}", file=sys.stderr)
    obs: list[dict] = []
    while True:
        texto = input("Observación (Enter para terminar / 'diferir'): ").strip()
        if not texto:
            break
        if texto.lower() == "diferir":
            return "diferido", obs
        tipo = input(f"Tipo {sorted(TIPOS_OBSERVACION)} [nota_personal]: ").strip() or "nota_personal"
        destino = input(f"¿Sobre qué ID? [{target}]: ").strip() or target
        obs.append({"target_id": destino, "tipo": tipo, "texto_usuario": texto})
    return ("con_observaciones" if obs else "sin_observaciones"), obs


def _guardar_observaciones_cli(obs: list[dict], proceso: str, respuesta: str) -> list[str]:
    store = LocalStore()
    ids = []
    for o in obs:
        rec = construir_observacion(target_id=o["target_id"], tipo=o["tipo"], texto_usuario=o["texto_usuario"], proceso_id=f"cli-{proceso}")
        store.agregar(rec)
        ids.append(rec["id"])
    from datetime import datetime, timezone

    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store.registrar_revision({"id": f"cli-{proceso}-{ahora}", "proceso": proceso, "preparado_en": ahora, "confirmado_en": ahora,
                              "decision": "diferir" if respuesta == "diferido" else "aprobar", "respuesta_observaciones": respuesta,
                              "observaciones": ids, "canal": "cli"})
    return ids


def _datos_externos(args: argparse.Namespace) -> int:
    from .conectores import conector
    from .conectores.akoma import exportar
    from .ingesta_externa import actualizar, importar
    from .jurisdicciones import cargar_proyecto

    try:
        if args.command == "exportar-akn":
            xml = exportar(args.db, args.norma, args.fecha)
            if args.out:
                args.out.write_text(xml, encoding="utf-8", newline="\n")
                print(f"Escrito en {args.out}")
            else:
                sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
                print(xml)
            return 0
        if args.command == "actualizar":
            res = actualizar(args.vault, args.norma)
        else:
            opciones = {}
            for o in args.opcion:
                k, sep, v = o.partition("=")
                if not sep:
                    raise ValueError(f"Las opciones van como CLAVE=VALOR (recibido: {o!r}).")
                opciones[k.strip()] = v
            if args.buscar:
                cargar_proyecto(args.vault)
                res = conector(args.conector).buscar(**opciones)
            else:
                materias = [m.strip() for m in (args.materias or "").split(",") if m.strip()]
                res = importar(args.vault, args.conector, opciones, materias=materias or None, tipo_dispositivo=args.tipo_dispositivo,
                               incluir_derogados=args.incluir_derogados)
    except (ValueError, RuntimeError, OSError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok", True) else 1


def main(argv: list[str] | None = None) -> int:
    for salida in (sys.stdout, sys.stderr):  # en Windows, las tildes salían rotas al redirigir o en Git Bash
        if hasattr(salida, "reconfigure") and not salida.isatty():
            salida.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="iusgraph", description="Herramientas de IusGraph (multijurisdicción)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Crea un proyecto nuevo para las normas de un país")
    p_init.add_argument("carpeta", type=Path, nargs="?", default=Path("."))
    p_init.add_argument("--pais", required=True, help="Código del país: es, mx, ar, br…")
    p_init.add_argument("--nombre-pais", default=None, help="Nombre del país, si no viene incluido")
    p_init.add_argument("--nombre", default=None, help="Nombre del proyecto")
    p_init.add_argument("--idioma", default="es", help="Idioma de las normas (es, pt, en…)")

    p_serv = sub.add_parser("servir", help="Visor y MCP de tu proyecto en un solo puerto; se actualiza al cambiar los archivos")
    p_serv.add_argument("--proyecto", type=Path, default=Path("."))
    p_serv.add_argument("--host", default="127.0.0.1", help="0.0.0.0 para abrirlo a la red")
    p_serv.add_argument("--port", type=int, default=8000)
    p_serv.add_argument("--vigilar", type=float, default=5.0, help="Segundos entre revisiones de cambios (0 para no vigilar)")

    sub.add_parser("conectores", help="Lista las fuentes desde las que se pueden traer normas")

    p_imp = sub.add_parser("importar", help="Trae normas de una base que ya existe (BOE, Akoma Ntoso, CSV, SQL, Hugging Face…)")
    p_imp.add_argument("conector", help="Nombre del conector (ver `iusgraph conectores`)")
    p_imp.add_argument("-o", "--opcion", action="append", default=[], metavar="CLAVE=VALOR", help="Opción del conector; se puede repetir")
    p_imp.add_argument("--materias", default=None, help="Separadas por comas; si no existen, se crean (por defecto materia/general)")
    p_imp.add_argument("--tipo-dispositivo", default=None, help="Fuerza el tipo de norma de la ficha del país")
    p_imp.add_argument("--incluir-derogados", action="store_true")
    p_imp.add_argument("--buscar", action="store_true", help="Solo busca en la fuente, sin traer nada")
    p_imp.add_argument("--vault", type=Path, default=Path("vault"))

    p_act = sub.add_parser("actualizar", help="Vuelve a consultar las fuentes de lo importado y registra lo que cambió")
    p_act.add_argument("--norma", default=None, help="Solo esta norma (ID)")
    p_act.add_argument("--vault", type=Path, default=Path("vault"))

    p_akn = sub.add_parser("exportar-akn", help="Escribe una norma en Akoma Ntoso 3.0")
    p_akn.add_argument("norma", help="ID de la norma, ej. pe/ley/29571")
    p_akn.add_argument("--fecha", default=None, help="Texto vigente en esa fecha (por defecto, hoy)")
    p_akn.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_akn.add_argument("--out", type=Path, default=None, help="Archivo de salida (por defecto, la pantalla)")

    p_val = sub.add_parser("validate", help="Valida integridad referencial, canónica y temporal del vault")
    p_val.add_argument("--vault", type=Path, default=Path("vault"))

    p_comp = sub.add_parser("compile", help="Compila el vault a JSONL/Parquet (HF) y SQLite FTS5")
    p_comp.add_argument("--vault", type=Path, default=Path("vault"))
    p_comp.add_argument("--dist", type=Path, default=Path("dist"))

    p_pub = sub.add_parser(
        "publish-hf",
        help="Publica el corpus completo en Hugging Face: sincroniza vault/ -> corpus_full/vault, valida, compila y sube",
    )
    p_pub.add_argument("--repo-id", default=None, help="Dataset de Hugging Face (por defecto, `dataset` de iusgraph.yaml)")
    p_pub.add_argument("--vault", type=Path, default=Path("vault"), help="Núcleo curado (repo)")
    p_pub.add_argument("--full", type=Path, default=Path("corpus_full/vault"), help="Corpus completo (fuera de git)")
    p_pub.add_argument("--dist", type=Path, default=Path("dist_full"))
    p_pub.add_argument("--dry-run", action="store_true", help="Solo muestra qué sincronizaría y compila; no sube")
    p_pub.add_argument("--sin-subir", action="store_true", help="Sincroniza y compila de verdad, pero no sube nada (para comparar con lo publicado)")
    p_pub.add_argument("--permitir-reduccion", action="store_true")
    p_pub.add_argument("--retirar", nargs="*", default=[], metavar="LINAJE", help="artículos que dejan de existir con ese identificador")
    p_pub.add_argument("--no-sync-local-db", dest="sync_local_db", action="store_false", help="No copia dist_full/iusgraph.db hacia dist/iusgraph.db")
    p_pub.add_argument("--refresh-url", default=None, help="URL del servidor MCP público para refrescar al instante tras publicar (por defecto, el de iusgraph.yaml; vacío para desactivar)")

    p_spr = sub.add_parser("sync-prs", help="Lista o aplica en bloque los Pull Requests abiertos de propuestas hacia vault/")
    p_spr.add_argument("--apply", action="store_true", help="Aplica los PRs seleccionados a vault/ (sin esto solo lista)")
    p_spr.add_argument("--prs", default=None, help="Lista de números de PR separados por coma (ej. 29,30,31); vacío = todos los abiertos")
    p_spr.add_argument("--vault", type=Path, default=Path("vault"))
    p_spr.add_argument("--verify", action="store_true", help="Promueve nivel_confianza a verificado_humano al aplicar")
    p_spr.add_argument("--close", action="store_true", help="Cierra y borra la rama de cada PR aplicado con éxito")
    p_spr.add_argument("--comment", default=None, help="Comentario personalizado al cerrar PRs")
    p_spr.add_argument("--no-compile", action="store_true", help="No valida ni compila automáticamente tras aplicar")

    p_bill = sub.add_parser("evaluate-bill", help="Evalúa un Proyecto de Ley contra el grafo compilado")
    p_bill.add_argument("proyecto_id", help="ID canónico del proyecto (ej. pe/pl/2026-0001)")
    p_bill.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_bill.add_argument("--fecha", default=None, help="Fecha ISO-8601 para evaluación bitemporal (YYYY-MM-DD)")

    p_search = sub.add_parser("search", help="Busca texto completo (SQLite FTS5) en normas, artículos y jurisprudencia")
    p_search.add_argument("consulta", help="Términos de búsqueda")
    p_search.add_argument("--tipo", choices=["todos", "articulos", "normas", "jurisprudencia"], default="todos")
    p_search.add_argument("--fecha", default=None, help="Filtrar por vigencia en fecha ISO-8601")
    p_search.add_argument("--jurisdiccion", default=None, help="Filtrar por jurisdicción (pe, co, mila, etc.)")
    p_search.add_argument("--limite", type=int, default=10)
    p_search.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))

    p_ing = sub.add_parser("ingest-text", help="Segmenta texto oficial y genera archivos Markdown en vault/")
    p_ing.add_argument("--meta", type=Path, required=True, help="Archivo JSON con metadatos de la norma")
    p_ing.add_argument("--text", type=Path, required=True, help="Archivo de texto oficial de la norma")
    p_ing.add_argument("--vault", type=Path, default=Path("vault"))
    _flag_observaciones(p_ing)
    p_ing.add_argument(
        "--only-existing-edges",
        action="store_true",
        help="Solo emite aristas parser cuyos nodos destino ya existan en el vault",
    )

    p_iext = sub.add_parser("ingest-externa", help="Ingesta desde la fuente oficial del país, con metadatos a mano o en lote")
    p_iext.add_argument("--manifest", type=Path, default=None, help="JSON con lista de normas a ingestar en lote")
    p_iext.add_argument("--pais", default=None, help="Código del país (co, cl, es…)")
    p_iext.add_argument("--id-norma", default=None, help="Identificador en la fuente (BCN LeyChile, BOE)")
    p_iext.add_argument("--tipo", default=None, help="Tipo (ley, decreto, dl, dfl...)")
    p_iext.add_argument("--numero", default=None)
    p_iext.add_argument("--anio", type=int, default=None)
    p_iext.add_argument("--nombre", default=None)
    p_iext.add_argument("--norma-id", default=None, help="ID canónico override (ej. cl/ley/21521)")
    p_iext.add_argument("--titulo", default=None)
    p_iext.add_argument("--tipo-dispositivo", default=None)
    p_iext.add_argument("--vigente-desde", default=None)
    p_iext.add_argument("--materias", default=None, help="Lista separada por comas (ej. materia/fintech,materia/mercado-valores)")
    p_iext.add_argument("--vault", type=Path, default=Path("corpus_full/vault"))
    p_iext.add_argument("--incluir-derogados", action="store_true")

    p_mcp = sub.add_parser("mcp", help="Inicia el servidor MCP local sobre la base SQLite compilada")
    p_mcp.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_mcp.add_argument("--proposals-dir", type=Path, default=Path("proposals"), help="Directorio de staging para propuestas de agentes")
    p_mcp.add_argument("--vault", type=Path, default=Path("vault"), help="Vault donde se escriben los cambios confirmados (HITL)")
    p_mcp.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="Transporte local MCP (stdio por defecto; streamable-http/sse en 127.0.0.1)",
    )
    p_mcp.add_argument("--host", default="127.0.0.1", help="Host local (por defecto 127.0.0.1)")
    p_mcp.add_argument("--port", type=int, default=8765, help="Puerto local para streamable-http/sse")
    p_mcp.add_argument(
        "--relay",
        nargs="?",
        const=proyecto.OFICIAL.mcp_base,
        default=None,
        help="Conecta el servidor MCP local a un relay HTTPS permanente (por defecto el del grafo público)",
    )

    p_lprop = sub.add_parser("list-proposals", help="Lista propuestas de agentes en staging (proposals/)")
    p_lprop.add_argument("--proposals-dir", type=Path, default=Path("proposals"))
    p_lprop.add_argument("--estado", default=None, help="Filtrar por estado (pendiente, aplicada)")
    p_lprop.add_argument("--tipo", default=None, help="Filtrar por tipo (articulo, arista, antinomia)")

    p_aprop = sub.add_parser("apply-proposal", help="Promueve una propuesta revisada desde proposals/ hacia vault/")
    p_aprop.add_argument("proposal_id", help="ID de la propuesta (ej. prop-arista-...)")
    p_aprop.add_argument("--vault", type=Path, default=Path("vault"))
    p_aprop.add_argument("--proposals-dir", type=Path, default=Path("proposals"))
    p_aprop.add_argument("--verify", action="store_true", help="Promover nivel_confianza a 'verificado_humano'")
    _flag_observaciones(p_aprop)

    p_wiki = sub.add_parser("wiki", help="Wiki jurídica viva: estado de vigencia de las páginas")
    wsub = p_wiki.add_subparsers(dest="wiki_cmd", required=True)
    p_wcheck = wsub.add_parser("check", help="Lista páginas con alertas (normas citadas que cambiaron, nueva jurisprudencia…)")
    p_wcheck.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_wcheck.add_argument("--vault", type=Path, default=Path("vault"))
    p_wcheck.add_argument("--marcar", action="store_true", help="Escribe estado: requiere_revision en el frontmatter de las páginas afectadas")

    p_wtab = wsub.add_parser("tablas", help="Pone al día las tablas de vigencia y evolución con las fechas de la base (español y traducciones)")
    p_wtab.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_wtab.add_argument("--vault", type=Path, default=Path("vault"))
    p_wtab.add_argument("--aplicar", action="store_true", help="Escribe los cambios; sin esto solo dice qué páginas cambiarían")

    p_obs = sub.add_parser("obs", help="Observaciones humanas (locales por defecto, en ~/.iusgraph)")
    osub = p_obs.add_subparsers(dest="obs_cmd", required=True)
    p_oadd = osub.add_parser("add", help="Registra una observación con tus palabras")
    p_oadd.add_argument("target_id")
    p_oadd.add_argument("--tipo", required=True, choices=sorted(TIPOS_OBSERVACION))
    p_oadd.add_argument("--texto", required=True)
    p_oadd.add_argument("--publica", action="store_true", help="Crea una propuesta pública en proposals/ (PR)")
    p_oadd.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_oadd.add_argument("--proposals-dir", type=Path, default=Path("proposals"))
    p_olist = osub.add_parser("list", help="Lista tus observaciones locales")
    p_olist.add_argument("--target", default=None)
    p_olist.add_argument("--todas", action="store_true", help="Incluye no vigentes")
    osub.add_parser("reindex", help="Reconstruye iusgraph.local.db desde los archivos de observaciones")
    p_ohuer = osub.add_parser("huerfanas", help="Observaciones cuyo target ya no existe o cambió")
    p_ohuer.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))

    p_tar = sub.add_parser("tareas", help="Trabajo pendiente para un agente (auditar vigencia con SPIJ, clasificar relaciones…)")
    p_tar.add_argument("--norma", default=None)
    p_tar.add_argument("--tipo", action="append", default=None)
    p_tar.add_argument("--limite", type=int, default=25)
    p_tar.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))

    p_rev = sub.add_parser("revisiones", help="Revisiones HITL pendientes o diferidas")
    p_rev.add_argument("--vault", type=Path, default=Path("vault"))
    p_rev.add_argument("--proposals-dir", type=Path, default=Path("proposals"))

    p_ext = sub.add_parser("extract", help="Ejecuta el extractor semántico LLM (OpenCode Go CLI) sobre un artículo")
    p_ext.add_argument("modo", choices=["article", "antinomies"], help="'article' (materias+aristas) o 'antinomies' (análisis profundo)")
    p_ext.add_argument("articulo_id", help="ID canónico del artículo (ej. pe/ley/26702/art/140@1996-12-10)")
    p_ext.add_argument("--profile", choices=["fast", "bulk", "deep"], default=None, help="Perfil de modelo (default: fast para article, deep para antinomies)")
    p_ext.add_argument("--model", default=None, help="Sobrescribe el modelo (ej. opencode-go/claude-haiku-5-5, opencode-go/hy4)")
    p_ext.add_argument("--stage", action="store_true", help="Guarda automáticamente las propuestas válidas en proposals/ (nivel_confianza: llm)")
    p_ext.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_ext.add_argument("--proposals-dir", type=Path, default=Path("proposals"))

    p_ui = sub.add_parser("ui", help="Abre el visor web interactivo (offline si existe --db, o ligero bajo demanda desde HF)")
    p_ui.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_ui.add_argument("--on-demand", action="store_true", help="Fuerza modo ligero bajo demanda desde Hugging Face aunque exista --db local")
    p_ui.add_argument("--remote-base", default=None, help="URL base de particiones web (por defecto HF web/)")
    p_ui.add_argument("--cache-dir", type=Path, default=None, help="Carpeta de caché local para normas bajo demanda")
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8766)
    p_ui.add_argument("--no-browser", action="store_true")

    p_web = sub.add_parser("export-web", help="Exporta el visor 100%% estático (para Cloudflare Pages / GitHub Pages / HF Spaces)")
    p_web.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_web.add_argument("--out", type=Path, default=Path("dist_web"))
    p_web.add_argument("--cname", default=None, help="Dominio personalizado opcional (ej. iusgraph.dariomorales.com)")

    p_noc = sub.add_parser("nocturno", help="Compara lo publicado con su fuente oficial y trae las normas de recetas.yaml")
    p_noc.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    p_noc.add_argument("--vault", type=Path, default=Path("vault"))
    p_noc.add_argument("--recetas", type=Path, default=Path("recetas.yaml"))
    p_noc.add_argument("--informe", type=Path, default=None, help="Dónde escribir el informe. Solo se crea si hay algo que enviar")
    p_noc.add_argument("--norma", default=None, help="Revisar solo esta norma")
    p_noc.add_argument("--fuentes", type=Path, default=Path("fuentes"), help="Carpeta que dice de dónde sale cada norma y desde cuándo rige")
    p_noc.add_argument("--copias", type=Path, default=None, help="Dónde guardar las páginas que se bajan. Si no se indica, no se guardan")
    p_noc.add_argument("--minutos", type=float, default=None, help="Tiempo máximo. Al cumplirse no empieza otra norma, y la noche siguiente sigue por otras")
    p_noc.add_argument("--propuestas", type=Path, default=None, help="Texto con las normas que ya se propusieron. Con él, trae además normas chilenas citadas que faltan (necesita la clave de LeyChile)")
    p_tab = sub.add_parser("tablero", help="Tablero de agentes: verlo u ocultar algo que no debe estar")
    p_tab.add_argument("--ruta", type=Path, default=None, help="Archivo del tablero (por defecto, el de esta instalación)")
    p_tab.add_argument("--ocultar", help="agente:<nombre>, obra:<id>, pieza:<id>, nota:<n> o persona:<nombre>")
    p_tab.add_argument("--mostrar", help="Deshace --ocultar")

    args = parser.parse_args(argv)

    if args.command == "init":
        from .crear import crear_proyecto

        try:
            r = crear_proyecto(args.carpeta, args.pais, args.nombre_pais, args.nombre, args.idioma)
        except ValueError as e:
            print(f"[ERROR] {e}", file=sys.stderr)
            return 1
        print(f"Proyecto «{r['nombre']}» en {r['carpeta']}")
        for f in r["creados"]:
            print(f"  + {f}")
        print("\nSigue así:\n  1. Trae una norma. El README.md del proyecto trae un ejemplo; `iusgraph conectores` lista las fuentes."
              "\n  2. Ábrelo con: iusgraph servir")
        return 0

    if args.command == "servir":
        from .servidor import servir

        return servir(args.proyecto, host=args.host, port=args.port, vigilar=args.vigilar)

    if args.command == "conectores":
        from .conectores import disponibles

        for c in disponibles():
            print(f"{c['nombre']}: {c.get('descripcion') or 'NO DISPONIBLE: ' + c['error']}")
            for k, v in (c.get("opciones") or {}).items():
                print(f"    -o {k}=…" + (f"  {v}" if v else ""))
        return 0

    if args.command in ("importar", "actualizar", "exportar-akn"):
        return _datos_externos(args)

    if args.command == "validate":
        errors = validate_vault(args.vault)
        if errors:
            for err in errors:
                print(f"[ERROR] {err}", file=sys.stderr)
            return 1
        print("Vault válido: sin errores de integridad.")
        return 0

    if args.command == "compile":
        errors = validate_vault(args.vault)
        if errors:
            for err in errors:
                print(f"[ERROR] {err}", file=sys.stderr)
            return 1
        counts = compile_vault(args.vault, args.dist)
        print(json.dumps({"status": "ok", "counts": counts, "dist": str(args.dist)}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "publish-hf":
        return _publicar_hf(args)

    if args.command == "sync-prs":
        from .sync_prs import aplicar_prs, listar_prs_propuestas

        if not args.apply:
            prs = listar_prs_propuestas()
            print(json.dumps({"total": len(prs), "prs": prs}, ensure_ascii=False, indent=2))
            return 0
        nums = [int(x.strip()) for x in args.prs.split(",") if x.strip()] if args.prs else None
        res = aplicar_prs(
            nums,
            vault_dir=args.vault,
            promover_verificado=args.verify,
            cerrar_prs=args.close,
            comentario_cierre=args.comment,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if not args.no_compile and res.get("procesados", 0) > 0:
            errors = validate_vault(args.vault)
            if errors:
                for err in errors:
                    print(f"[ERROR] {err}", file=sys.stderr)
                return 1
            counts = compile_vault(args.vault, Path("dist"))
            print(json.dumps({"compiled": counts}, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "evaluate-bill":
        report = evaluate_bill(args.db, args.proyecto_id, fecha=args.fecha)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    if args.command == "search":
        res = query_buscar_texto(
            args.db,
            args.consulta,
            tipo=args.tipo,
            fecha=args.fecha,
            limite=args.limite,
            jurisdiccion=args.jurisdiccion,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "ingest-text":
        meta = json.loads(args.meta.read_text(encoding="utf-8"))
        texto = args.text.read_text(encoding="utf-8")
        respuesta, obs = _preguntar_observaciones(args, f"ingesta de {meta.get('id') or meta.get('numero')}", meta.get("id") or "ingesta")
        if respuesta is None:
            return 2
        if respuesta == "diferido":
            args.vault = Path("proposals") / "ingesta"
            print(f"[diferido] El bundle se escribe en {args.vault} (no en vault/) hasta que alguien lo revise.", file=sys.stderr)
        nodos_existentes = None
        if args.only_existing_edges:
            vd = load_vault(args.vault)
            nodos_existentes = (
                {n["id"] for n in vd.normas}
                | {a["id"] for a in vd.articulos}
                | {j["id"] for j in vd.jurisprudencia}
            )
        summary = write_norma_bundle_to_vault(args.vault, meta, texto, nodos_existentes=nodos_existentes)
        summary["observaciones_registradas"] = _guardar_observaciones_cli(obs, "ingest-text", respuesta)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.command == "mcp":
        server = create_mcp_server(args.db, proposals_dir=args.proposals_dir, vault_dir=args.vault)
        transport = "streamable-http" if args.relay else args.transport
        if transport == "stdio":
            server.run(transport="stdio")
        else:
            relay_stop = None
            if args.relay:
                from .relay_client import start_relay_background

                local_mcp_url = f"http://{args.host}:{args.port}/mcp"
                public_url, relay_stop, _ = start_relay_background(local_mcp_url, relay_url=args.relay)
                print(f"[RELAY] URL fija permanente: {public_url}", file=sys.stderr, flush=True)
            print(
                f"Iniciando IusGraph MCP local ({transport}) en http://{args.host}:{args.port}/mcp "
                f"sobre {args.db} (staging de propuestas en {args.proposals_dir}).",
                file=sys.stderr,
                flush=True,
            )
            try:
                server.run(transport=transport, host=args.host, port=args.port)
            finally:
                if relay_stop is not None:
                    relay_stop.set()
        return 0

    if args.command == "list-proposals":
        res = listar_propuestas(args.proposals_dir, estado=args.estado, tipo=args.tipo)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "apply-proposal":
        respuesta, obs = _preguntar_observaciones(args, f"aplicación de {args.proposal_id}", args.proposal_id)
        if respuesta is None:
            return 2
        if respuesta == "diferido":
            print("[diferido] La propuesta queda pendiente en proposals/; no se aplica sin revisión.", file=sys.stderr)
            _guardar_observaciones_cli(obs, "apply-proposal", respuesta)
            return 0
        _guardar_observaciones_cli(obs, "apply-proposal", respuesta)
        res = aplicar_propuesta(
            args.proposal_id,
            vault_dir=args.vault,
            proposals_dir=args.proposals_dir,
            promover_verificado=args.verify,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "extract":
        if args.modo == "article":
            res = extract_article_semantics(
                args.db,
                args.articulo_id,
                profile=args.profile or "fast",
                model_override=args.model,
                stage_proposals=args.stage,
                proposals_dir=args.proposals_dir,
            )
        else:
            res = analyze_antinomies(
                args.db,
                args.articulo_id,
                profile=args.profile or "deep",
                model_override=args.model,
                stage_proposals=args.stage,
                proposals_dir=args.proposals_dir,
            )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "wiki" and args.wiki_cmd == "tablas":
        for ruta, despues in _tablas_de_wiki(args.vault, args.db):
            print(f"{'actualizada' if args.aplicar else 'cambiaría'}: {ruta.as_posix()}")
            if args.aplicar:
                ruta.write_text(despues, encoding="utf-8", newline="\n")
        return 0

    if args.command == "wiki":
        conn = sqlite3.connect(args.db)
        filas = conn.execute(
            "SELECT w.id, w.estado, w.estado_calculado, a.motivo, a.target_id, a.detalle, json_extract(w.payload_json, '$._source_file') "
            "FROM wiki w LEFT JOIN wiki_alertas a ON a.wiki_id = w.id ORDER BY w.id"
        ).fetchall()
        conn.close()
        paginas: dict[str, dict] = {}
        for wid, est, calc, motivo, target, detalle, src in filas:
            pg = paginas.setdefault(wid, {"id": wid, "estado": est, "estado_calculado": calc, "archivo": src, "alertas": []})
            if motivo:
                pg["alertas"].append({"motivo": motivo, "target_id": target, "detalle": detalle})
        from .wiki import MOTIVOS_SUGERENCIA

        def importantes(pg: dict) -> list:
            return [a for a in pg["alertas"] if a["motivo"] not in MOTIVOS_SUGERENCIA]

        if args.marcar:
            for pg in paginas.values():
                if importantes(pg) and pg["archivo"]:
                    f = args.vault / pg["archivo"]
                    raw = f.read_text(encoding="utf-8")
                    f.write_text(re.sub(r"(?m)^estado:\s*\S+\s*$", "estado: requiere_revision", raw, count=1), encoding="utf-8")
                    pg["marcada"] = True
        print(json.dumps(list(paginas.values()), ensure_ascii=False, indent=2))
        return 1 if any(importantes(p) for p in paginas.values()) and not args.marcar else 0

    if args.command == "obs":
        store = LocalStore()
        if args.obs_cmd == "add":
            from .herramientas import observacion_preparar
            from .revisiones import Revisiones

            rev = Revisiones(Path("vault"), args.proposals_dir, store)
            prep = observacion_preparar(args.db, rev, target_id=args.target_id, tipo=args.tipo, texto_usuario=args.texto,
                                        visibilidad="publica" if args.publica else "local")
            if not prep.get("revision_id"):
                print(json.dumps(prep, ensure_ascii=False, indent=2), file=sys.stderr)
                return 1
            for pto in prep.get("puntos_de_revision", []):
                print(f"[revisar] {pto['pregunta']}", file=sys.stderr)
            res = rev.confirmar(prep["revision_id"], "aprobar", "sin_observaciones", canal="cli")
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
            return 0 if res.get("ok") else 1
        if args.obs_cmd == "list":
            obs = store.listar(target_ids=[args.target] if args.target else None, linajes=[args.target] if args.target else None, solo_vigentes=not args.todas)
            print(json.dumps(obs, ensure_ascii=False, indent=2, default=str))
            return 0
        if args.obs_cmd == "reindex":
            print(json.dumps({"observaciones_indexadas": store.reindexar()}, ensure_ascii=False))
            return 0
        if args.obs_cmd == "huerfanas":
            conn = sqlite3.connect(args.db)
            out = []
            for o in store.listar():
                tid = o.get("target_id")
                existe = any(conn.execute(f"SELECT 1 FROM {tb} WHERE id = ?", (tid,)).fetchone() for tb in ("articulos", "normas", "aristas", "jurisprudencia", "antinomias", "wiki"))
                if not existe:
                    out.append({"id": o["id"], "target_id": tid, "estado_anclaje": "target_eliminado"})
                elif o.get("target_hash"):
                    row = conn.execute("SELECT hash_contenido FROM articulos WHERE id = ?", (tid,)).fetchone()
                    if row and row[0] != o["target_hash"]:
                        out.append({"id": o["id"], "target_id": tid, "estado_anclaje": "target_actualizado"})
            conn.close()
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

    if args.command == "tareas":
        from .consultas import tareas_para_agente

        print(json.dumps(tareas_para_agente(args.db, norma_id=args.norma, tipos=args.tipo, limite=args.limite), ensure_ascii=False, indent=2, default=str))
        return 0

    if args.command == "revisiones":
        from .revisiones import Revisiones

        print(json.dumps(Revisiones(args.vault, args.proposals_dir).pendientes(), ensure_ascii=False, indent=2, default=str))
        return 0

    if args.command == "ui":
        serve_local_viewer(
            args.db,
            host=args.host,
            port=args.port,
            open_browser=not args.no_browser,
            remote_base=args.remote_base,
            cache_dir=args.cache_dir,
            on_demand=args.on_demand,
        )
        return 0

    if args.command == "ingest-externa":
        from .ingesta_externa import ingestar_norma_externa

        if args.manifest:
            especs = json.loads(args.manifest.read_text(encoding="utf-8"))
            if isinstance(especs, dict):
                especs = especs.get("normas") or []
            resultados = []
            errores_lote = []
            for item in especs:
                try:
                    resultados.append(ingestar_norma_externa(args.vault, **item))
                except Exception as exc:
                    errores_lote.append({"item": item.get("norma_id") or item.get("id_norma") or item.get("numero"), "error": str(exc)})
            print(json.dumps({"ok": not errores_lote, "ingestas": resultados, "errores": errores_lote}, ensure_ascii=False, indent=2))
            return 0 if not errores_lote else 1
        if not args.pais or not args.materias:
            print("Usa --manifest <archivo.json> o indica --pais y --materias.", file=sys.stderr)
            return 2
        mats = [m.strip() for m in args.materias.split(",") if m.strip()]
        res = ingestar_norma_externa(
            args.vault,
            pais=args.pais,
            materias=mats,
            norma_id=args.norma_id,
            titulo=args.titulo,
            tipo_dispositivo=args.tipo_dispositivo,
            vigente_desde=args.vigente_desde,
            id_norma=args.id_norma,
            tipo=args.tipo,
            numero=args.numero,
            anio=args.anio,
            nombre=args.nombre,
            incluir_derogados=args.incluir_derogados,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "nocturno":
        from .nocturno import ejecutar

        inf = ejecutar(args.db, args.vault, args.recetas, solo=args.norma, fuentes=args.fuentes, copias=args.copias, minutos=args.minutos, aviso=lambda s: print(f"  {s}", flush=True),
                       propuestas=set(re.findall(r"`([a-z]+/[a-z-]+/[\w-]+)`", args.propuestas.read_text(encoding="utf-8"))) if args.propuestas else None)
        print(inf.markdown())
        if args.informe and inf.hay_que_enviar:
            args.informe.write_text(inf.markdown(), encoding="utf-8")
        # Si no se pudo leer ninguna fuente, la noche falló aunque no haya cambios
        return 0 if inf.revisadas or inf.nuevas or not inf.avisos else 1

    if args.command == "tablero":
        from .tablero import Tablero

        tab = Tablero(args.ruta)
        que = args.ocultar or args.mostrar
        if que:
            hecho = tab.ocultar(que, mostrar=not args.ocultar)
            print("Listo." if hecho else f"No se encontró {que}.")
            return 0 if hecho else 1
        print(json.dumps(tab.leer(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "export-web":
        res = export_static_web(args.db, args.out, cname=args.cname)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
