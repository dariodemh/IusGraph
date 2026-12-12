"""Interfaz de línea de comandos para LexGraph (grafo jurídico multijurisdicción)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .bill_evaluator import evaluate_bill
from .compiler import compile_vault
from .mcp_server import create_mcp_server, query_buscar_texto
from .parser import load_vault
from .proposals import aplicar_propuesta, listar_propuestas
from .semantic_extractor import analyze_antinomies, extract_article_semantics
from .spij_ingest import write_norma_bundle_to_vault
from .validator import validate_vault
from .viewer import export_static_web, serve_local_viewer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lexgraph", description="Herramientas de LexGraph (multijurisdicción)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Valida integridad referencial, canónica y temporal del vault")
    p_val.add_argument("--vault", type=Path, default=Path("vault"))

    p_comp = sub.add_parser("compile", help="Compila el vault a JSONL/Parquet (HF) y SQLite FTS5")
    p_comp.add_argument("--vault", type=Path, default=Path("vault"))
    p_comp.add_argument("--dist", type=Path, default=Path("dist"))

    p_bill = sub.add_parser("evaluate-bill", help="Evalúa un Proyecto de Ley contra el grafo compilado")
    p_bill.add_argument("proyecto_id", help="ID canónico del proyecto (ej. pe/pl/2026-0001)")
    p_bill.add_argument("--db", type=Path, default=Path("dist/lexgraph.db"))
    p_bill.add_argument("--fecha", default=None, help="Fecha ISO-8601 para evaluación bitemporal (YYYY-MM-DD)")

    p_search = sub.add_parser("search", help="Busca texto completo (SQLite FTS5) en normas, artículos y jurisprudencia")
    p_search.add_argument("consulta", help="Términos de búsqueda")
    p_search.add_argument("--tipo", choices=["todos", "articulos", "normas", "jurisprudencia"], default="todos")
    p_search.add_argument("--fecha", default=None, help="Filtrar por vigencia en fecha ISO-8601")
    p_search.add_argument("--jurisdiccion", default=None, help="Filtrar por jurisdicción (pe, co, mila, etc.)")
    p_search.add_argument("--limite", type=int, default=10)
    p_search.add_argument("--db", type=Path, default=Path("dist/lexgraph.db"))

    p_ing = sub.add_parser("ingest-text", help="Segmenta texto oficial y genera archivos Markdown en vault/")
    p_ing.add_argument("--meta", type=Path, required=True, help="Archivo JSON con metadatos de la norma")
    p_ing.add_argument("--text", type=Path, required=True, help="Archivo de texto oficial de la norma")
    p_ing.add_argument("--vault", type=Path, default=Path("vault"))
    p_ing.add_argument(
        "--only-existing-edges",
        action="store_true",
        help="Solo emite aristas parser cuyos nodos destino ya existan en el vault",
    )

    p_mcp = sub.add_parser("mcp", help="Inicia el servidor MCP local sobre la base SQLite compilada")
    p_mcp.add_argument("--db", type=Path, default=Path("dist/lexgraph.db"))
    p_mcp.add_argument("--proposals-dir", type=Path, default=Path("proposals"), help="Directorio de staging para propuestas de agentes")
    p_mcp.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="Transporte local MCP (stdio por defecto; streamable-http/sse en 127.0.0.1)",
    )
    p_mcp.add_argument("--host", default="127.0.0.1", help="Host local (por defecto 127.0.0.1)")
    p_mcp.add_argument("--port", type=int, default=8765, help="Puerto local para streamable-http/sse")

    p_lprop = sub.add_parser("list-proposals", help="Lista propuestas de agentes en staging (proposals/)")
    p_lprop.add_argument("--proposals-dir", type=Path, default=Path("proposals"))
    p_lprop.add_argument("--estado", default=None, help="Filtrar por estado (pendiente, aplicada)")
    p_lprop.add_argument("--tipo", default=None, help="Filtrar por tipo (articulo, arista, antinomia)")

    p_aprop = sub.add_parser("apply-proposal", help="Promueve una propuesta revisada desde proposals/ hacia vault/")
    p_aprop.add_argument("proposal_id", help="ID de la propuesta (ej. prop-arista-...)")
    p_aprop.add_argument("--vault", type=Path, default=Path("vault"))
    p_aprop.add_argument("--proposals-dir", type=Path, default=Path("proposals"))
    p_aprop.add_argument("--verify", action="store_true", help="Promover nivel_confianza a 'verificado_humano'")

    p_ext = sub.add_parser("extract", help="Ejecuta el extractor semántico LLM (OpenCode Go CLI) sobre un artículo")
    p_ext.add_argument("modo", choices=["article", "antinomies"], help="'article' (materias+aristas) o 'antinomies' (análisis profundo)")
    p_ext.add_argument("articulo_id", help="ID canónico del artículo (ej. pe/ley/26702/art/140@1996-12-10)")
    p_ext.add_argument("--profile", choices=["fast", "bulk", "deep"], default=None, help="Perfil de modelo (default: fast para article, deep para antinomies)")
    p_ext.add_argument("--model", default=None, help="Sobrescribe el modelo (ej. opencode-go/claude-haiku-5-5, opencode-go/hy4)")
    p_ext.add_argument("--stage", action="store_true", help="Guarda automáticamente las propuestas válidas en proposals/ (nivel_confianza: llm)")
    p_ext.add_argument("--db", type=Path, default=Path("dist/lexgraph.db"))
    p_ext.add_argument("--proposals-dir", type=Path, default=Path("proposals"))

    p_ui = sub.add_parser("ui", help="Abre el visor web interactivo local sobre lexgraph.db")
    p_ui.add_argument("--db", type=Path, default=Path("dist/lexgraph.db"))
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8766)
    p_ui.add_argument("--no-browser", action="store_true")

    p_web = sub.add_parser("export-web", help="Exporta el visor 100% estático (para Cloudflare Pages / GitHub Pages / HF Spaces)")
    p_web.add_argument("--db", type=Path, default=Path("dist/lexgraph.db"))
    p_web.add_argument("--out", type=Path, default=Path("dist_web"))
    p_web.add_argument("--cname", default=None, help="Dominio personalizado opcional (ej. lexgraph.dariomorales.com)")

    args = parser.parse_args(argv)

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
        nodos_existentes = None
        if args.only_existing_edges:
            vd = load_vault(args.vault)
            nodos_existentes = (
                {n["id"] for n in vd.normas}
                | {a["id"] for a in vd.articulos}
                | {j["id"] for j in vd.jurisprudencia}
            )
        summary = write_norma_bundle_to_vault(args.vault, meta, texto, nodos_existentes=nodos_existentes)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.command == "mcp":
        server = create_mcp_server(args.db, proposals_dir=args.proposals_dir)
        if args.transport == "stdio":
            server.run(transport="stdio")
        else:
            print(
                f"Iniciando LexGraph MCP local ({args.transport}) en http://{args.host}:{args.port}/mcp "
                f"sobre {args.db} (staging de propuestas en {args.proposals_dir}).",
                file=sys.stderr,
            )
            server.run(transport=args.transport, host=args.host, port=args.port)
        return 0

    if args.command == "list-proposals":
        res = listar_propuestas(args.proposals_dir, estado=args.estado, tipo=args.tipo)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "apply-proposal":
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

    if args.command == "ui":
        serve_local_viewer(args.db, host=args.host, port=args.port, open_browser=not args.no_browser)
        return 0

    if args.command == "export-web":
        res = export_static_web(args.db, args.out, cname=args.cname)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
