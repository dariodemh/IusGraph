"""Compila el vault Obsidian a tablas JSONL/Parquet (Hugging Face) y SQLite con FTS5."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import infer_jurisdiccion
from .parser import load_vault

try:
    import pyarrow as pa  # type: ignore
    import pyarrow.parquet as pq  # type: ignore
except ImportError:
    pa = None
    pq = None


def _flatten_for_parquet(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Asegura tipos homogéneos por columna para serialización estable a Apache Parquet."""
    all_keys: list[str] = []
    seen: set[str] = set()
    for rec in records:
        for key in rec:
            if key not in seen:
                seen.add(key)
                all_keys.append(key)

    complex_cols: set[str] = set()
    mixed_cols: set[str] = set()
    for key in all_keys:
        types = {type(rec.get(key)) for rec in records if rec.get(key) is not None}
        if any(t in (list, dict) for t in types):
            complex_cols.add(key)
        elif len(types) > 1:
            mixed_cols.add(key)

    normalized: list[dict[str, Any]] = []
    for rec in records:
        row: dict[str, Any] = {}
        for key in all_keys:
            val = rec.get(key)
            if val is None:
                row[key] = None
            elif key in complex_cols:
                row[key] = json.dumps(val, ensure_ascii=False)
            elif key in mixed_cols:
                row[key] = str(val)
            else:
                row[key] = val
        normalized.append(row)
    return normalized


def _write_jsonl_and_parquet(records: list[dict[str, Any]], out_dir: Path, name: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / f"{name}.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    if pa is not None and pq is not None and records:
        flat_records = _flatten_for_parquet(records)
        table = pa.Table.from_pylist(flat_records)
        pq.write_table(table, out_dir / f"{name}.parquet")


def compile_vault(vault_dir: Path, dist_dir: Path) -> dict[str, int]:
    data = load_vault(vault_dir)
    dataset_dir = dist_dir / "dataset"
    dataset_dir.mkdir(parents=True, exist_ok=True)

    tables = {
        "materias": data.materias,
        "normas": data.normas,
        "articulos": data.articulos,
        "aristas": data.aristas,
        "antinomias": data.antinomias,
        "jurisprudencia": data.jurisprudencia,
        "proyectos_ley": data.proyectos_ley,
    }
    for name, rows in tables.items():
        _write_jsonl_and_parquet(rows, dataset_dir, name)

    db_path = dist_dir / "lexgraph.db"
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE materias (
            id TEXT PRIMARY KEY,
            nombre TEXT,
            padre_id TEXT,
            spij_materia_ref TEXT,
            payload_json TEXT
        );
        CREATE TABLE normas (
            id TEXT PRIMARY KEY,
            jurisdiccion TEXT,
            titulo TEXT,
            tipo_dispositivo TEXT,
            rango_jerarquico INTEGER,
            ambito_competencial TEXT,
            vigente_desde TEXT,
            vigente_hasta TEXT,
            estado TEXT,
            fecha_ultima_modificacion TEXT,
            ultima_norma_modificatoria_id TEXT,
            fecha_auditoria_fuente TEXT,
            materias_json TEXT,
            payload_json TEXT
        );
        CREATE TABLE articulos (
            id TEXT PRIMARY KEY,
            jurisdiccion TEXT,
            norma_id TEXT,
            numero_articulo TEXT,
            titulo_articulo TEXT,
            vigente_desde TEXT,
            vigente_hasta TEXT,
            estado TEXT,
            materias_json TEXT,
            contenido_md TEXT,
            payload_json TEXT
        );
        CREATE TABLE aristas (
            id TEXT PRIMARY KEY,
            origen_id TEXT,
            destino_id TEXT,
            tipo TEXT,
            nivel_confianza TEXT,
            justificacion TEXT,
            payload_json TEXT
        );
        CREATE TABLE antinomias (
            id TEXT PRIMARY KEY,
            titulo TEXT,
            norma_a_id TEXT,
            norma_b_id TEXT,
            tipo_antinomia TEXT,
            prevalece_id TEXT,
            estado TEXT,
            criterios_json TEXT,
            materias_json TEXT,
            payload_json TEXT
        );
        CREATE TABLE jurisprudencia (
            id TEXT PRIMARY KEY,
            organo TEXT,
            expediente TEXT,
            fecha_resolucion TEXT,
            es_precedente_vinculante INTEGER,
            efecto TEXT,
            articulos_json TEXT,
            materias_json TEXT,
            ratio_decidendi TEXT,
            payload_json TEXT
        );
        CREATE TABLE proyectos_ley (
            id TEXT PRIMARY KEY,
            numero_pl TEXT,
            titulo TEXT,
            rango_propuesto INTEGER,
            estado_tramite TEXT,
            materias_json TEXT,
            payload_json TEXT
        );

        CREATE INDEX idx_materias_padre ON materias(padre_id);
        CREATE INDEX idx_normas_jurisdiccion ON normas(jurisdiccion);
        CREATE INDEX idx_normas_rango ON normas(rango_jerarquico);
        CREATE INDEX idx_normas_vigencia ON normas(vigente_desde, vigente_hasta);
        CREATE INDEX idx_articulos_jurisdiccion ON articulos(jurisdiccion);
        CREATE INDEX idx_articulos_norma_num ON articulos(norma_id, numero_articulo);
        CREATE INDEX idx_articulos_vigencia ON articulos(vigente_desde, vigente_hasta);
        CREATE INDEX idx_aristas_origen ON aristas(origen_id);
        CREATE INDEX idx_aristas_destino ON aristas(destino_id);
        CREATE INDEX idx_aristas_tipo ON aristas(tipo);
        CREATE INDEX idx_antinomias_a ON antinomias(norma_a_id);
        CREATE INDEX idx_antinomias_b ON antinomias(norma_b_id);

        CREATE VIRTUAL TABLE normas_fts USING fts5(
            id UNINDEXED,
            titulo,
            tipo_dispositivo,
            sector,
            contenido_md,
            tokenize = 'unicode61 remove_diacritics 2'
        );
        CREATE VIRTUAL TABLE articulos_fts USING fts5(
            id UNINDEXED,
            norma_id UNINDEXED,
            numero_articulo,
            titulo_articulo,
            contenido_md,
            tokenize = 'unicode61 remove_diacritics 2'
        );
        CREATE VIRTUAL TABLE jurisprudencia_fts USING fts5(
            id UNINDEXED,
            organo,
            expediente,
            ratio_decidendi,
            contenido_md,
            tokenize = 'unicode61 remove_diacritics 2'
        );
        """
    )

    for m in data.materias:
        cur.execute(
            "INSERT INTO materias VALUES (?, ?, ?, ?, ?)",
            (m["id"], m.get("nombre"), m.get("padre_id"), m.get("spij_materia_ref"), json.dumps(m, ensure_ascii=False)),
        )
    for n in data.normas:
        jur = n.get("jurisdiccion") or infer_jurisdiccion(n["id"])
        n["jurisdiccion"] = jur
        cur.execute(
            "INSERT INTO normas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                n["id"],
                jur,
                n.get("titulo"),
                n.get("tipo_dispositivo"),
                n.get("rango_jerarquico"),
                n.get("ambito_competencial"),
                n.get("vigente_desde"),
                n.get("vigente_hasta"),
                n.get("estado"),
                n.get("fecha_ultima_modificacion"),
                n.get("ultima_norma_modificatoria_id"),
                n.get("fecha_auditoria_fuente"),
                json.dumps(n.get("materias", []), ensure_ascii=False),
                json.dumps(n, ensure_ascii=False),
            ),
        )
        cur.execute(
            "INSERT INTO normas_fts VALUES (?, ?, ?, ?, ?)",
            (
                n["id"],
                n.get("titulo") or "",
                n.get("tipo_dispositivo") or "",
                n.get("sector") or "",
                n.get("contenido_md") or "",
            ),
        )
    for a in data.articulos:
        jur = a.get("jurisdiccion") or infer_jurisdiccion(a["id"])
        a["jurisdiccion"] = jur
        cur.execute(
            "INSERT INTO articulos VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                a["id"],
                jur,
                a.get("norma_id"),
                str(a.get("numero_articulo", "")),
                a.get("titulo_articulo"),
                a.get("vigente_desde"),
                a.get("vigente_hasta"),
                a.get("estado"),
                json.dumps(a.get("materias", []), ensure_ascii=False),
                a.get("contenido_md", ""),
                json.dumps(a, ensure_ascii=False),
            ),
        )
        cur.execute(
            "INSERT INTO articulos_fts VALUES (?, ?, ?, ?, ?)",
            (
                a["id"],
                a.get("norma_id") or "",
                str(a.get("numero_articulo", "")),
                a.get("titulo_articulo") or "",
                a.get("contenido_md") or "",
            ),
        )
    for ar in data.aristas:
        cur.execute(
            "INSERT INTO aristas VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                ar["id"],
                ar.get("origen_id"),
                ar.get("destino_id"),
                ar.get("tipo"),
                ar.get("nivel_confianza"),
                ar.get("justificacion"),
                json.dumps(ar, ensure_ascii=False),
            ),
        )
    for ant in data.antinomias:
        cur.execute(
            "INSERT INTO antinomias VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ant["id"],
                ant.get("titulo"),
                ant.get("norma_a_id"),
                ant.get("norma_b_id"),
                ant.get("tipo_antinomia"),
                ant.get("prevalece_id"),
                ant.get("estado"),
                json.dumps(ant.get("criterios_aplicables", []), ensure_ascii=False),
                json.dumps(ant.get("materias", []), ensure_ascii=False),
                json.dumps(ant, ensure_ascii=False),
            ),
        )
    for j in data.jurisprudencia:
        cur.execute(
            "INSERT INTO jurisprudencia VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                j["id"],
                j.get("organo"),
                j.get("expediente"),
                j.get("fecha_resolucion"),
                1 if j.get("es_precedente_vinculante") else 0,
                j.get("efecto"),
                json.dumps(j.get("articulos_vinculados", []), ensure_ascii=False),
                json.dumps(j.get("materias", []), ensure_ascii=False),
                j.get("ratio_decidendi"),
                json.dumps(j, ensure_ascii=False),
            ),
        )
        cur.execute(
            "INSERT INTO jurisprudencia_fts VALUES (?, ?, ?, ?, ?)",
            (
                j["id"],
                j.get("organo") or "",
                j.get("expediente") or "",
                j.get("ratio_decidendi") or "",
                j.get("contenido_md") or "",
            ),
        )
    for pl in data.proyectos_ley:
        cur.execute(
            "INSERT INTO proyectos_ley VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                pl["id"],
                pl.get("numero_pl"),
                pl.get("titulo"),
                pl.get("rango_propuesto"),
                pl.get("estado_tramite"),
                json.dumps(pl.get("materias", []), ensure_ascii=False),
                json.dumps(pl, ensure_ascii=False),
            ),
        )

    counts = {name: len(rows) for name, rows in tables.items()}
    cur.execute(
        "INSERT INTO meta VALUES (?, ?)",
        ("compiled_at_utc", datetime.now(timezone.utc).isoformat()),
    )
    cur.execute(
        "INSERT INTO meta VALUES (?, ?)",
        ("counts_json", json.dumps(counts, ensure_ascii=False)),
    )

    conn.commit()
    conn.close()
    return counts


def compile_parquet_to_sqlite(parquet_dir: Path, db_path: Path) -> dict[str, int]:
    """Reconstruye `lexgraph.db` (SQLite + FTS5) directamente desde tablas Parquet (ej. descargadas de Hugging Face)."""
    if pq is None:
        raise RuntimeError("Se requiere 'pyarrow' para reconstruir SQLite desde Parquet.")

    from .models import VaultData

    def _load_table(name: str) -> list[dict[str, Any]]:
        p = parquet_dir / f"{name}.parquet"
        if not p.exists():
            return []
        rows = pq.read_table(p).to_pylist()
        parsed: list[dict[str, Any]] = []
        for row in rows:
            clean: dict[str, Any] = {}
            for k, v in row.items():
                if isinstance(v, str) and (v.startswith("[") or v.startswith("{")):
                    try:
                        clean[k] = json.loads(v)
                        continue
                    except json.JSONDecodeError:
                        pass
                clean[k] = v
            parsed.append(clean)
        return parsed

    data = VaultData(
        materias=_load_table("materias"),
        normas=_load_table("normas"),
        articulos=_load_table("articulos"),
        aristas=_load_table("aristas"),
        antinomias=_load_table("antinomias"),
        jurisprudencia=_load_table("jurisprudencia"),
        proyectos_ley=_load_table("proyectos_ley"),
    )

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    # Reutilizar exactamente el mismo esquema de compile_vault
    cur.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE materias (id TEXT PRIMARY KEY, nombre TEXT, padre_id TEXT, spij_materia_ref TEXT, payload_json TEXT);
        CREATE TABLE normas (id TEXT PRIMARY KEY, jurisdiccion TEXT, titulo TEXT, tipo_dispositivo TEXT, rango_jerarquico INTEGER, ambito_competencial TEXT, vigente_desde TEXT, vigente_hasta TEXT, estado TEXT, fecha_ultima_modificacion TEXT, ultima_norma_modificatoria_id TEXT, fecha_auditoria_fuente TEXT, materias_json TEXT, payload_json TEXT);
        CREATE TABLE articulos (id TEXT PRIMARY KEY, jurisdiccion TEXT, norma_id TEXT, numero_articulo TEXT, titulo_articulo TEXT, vigente_desde TEXT, vigente_hasta TEXT, estado TEXT, materias_json TEXT, contenido_md TEXT, payload_json TEXT);
        CREATE TABLE aristas (id TEXT PRIMARY KEY, origen_id TEXT, destino_id TEXT, tipo TEXT, nivel_confianza TEXT, justificacion TEXT, payload_json TEXT);
        CREATE TABLE antinomias (id TEXT PRIMARY KEY, titulo TEXT, norma_a_id TEXT, norma_b_id TEXT, tipo_antinomia TEXT, prevalece_id TEXT, estado TEXT, criterios_json TEXT, materias_json TEXT, payload_json TEXT);
        CREATE TABLE jurisprudencia (id TEXT PRIMARY KEY, organo TEXT, expediente TEXT, fecha_resolucion TEXT, es_precedente_vinculante INTEGER, efecto TEXT, articulos_json TEXT, materias_json TEXT, ratio_decidendi TEXT, payload_json TEXT);
        CREATE TABLE proyectos_ley (id TEXT PRIMARY KEY, numero_pl TEXT, titulo TEXT, rango_propuesto INTEGER, estado_tramite TEXT, materias_json TEXT, payload_json TEXT);
        CREATE INDEX idx_materias_padre ON materias(padre_id);
        CREATE INDEX idx_normas_jurisdiccion ON normas(jurisdiccion);
        CREATE INDEX idx_normas_rango ON normas(rango_jerarquico);
        CREATE INDEX idx_normas_vigencia ON normas(vigente_desde, vigente_hasta);
        CREATE INDEX idx_articulos_jurisdiccion ON articulos(jurisdiccion);
        CREATE INDEX idx_articulos_norma_num ON articulos(norma_id, numero_articulo);
        CREATE INDEX idx_articulos_vigencia ON articulos(vigente_desde, vigente_hasta);
        CREATE INDEX idx_aristas_origen ON aristas(origen_id);
        CREATE INDEX idx_aristas_destino ON aristas(destino_id);
        CREATE INDEX idx_aristas_tipo ON aristas(tipo);
        CREATE INDEX idx_antinomias_a ON antinomias(norma_a_id);
        CREATE INDEX idx_antinomias_b ON antinomias(norma_b_id);
        CREATE VIRTUAL TABLE normas_fts USING fts5(id UNINDEXED, titulo, tipo_dispositivo, sector, contenido_md, tokenize = 'unicode61 remove_diacritics 2');
        CREATE VIRTUAL TABLE articulos_fts USING fts5(id UNINDEXED, norma_id UNINDEXED, numero_articulo, titulo_articulo, contenido_md, tokenize = 'unicode61 remove_diacritics 2');
        CREATE VIRTUAL TABLE jurisprudencia_fts USING fts5(id UNINDEXED, organo, expediente, ratio_decidendi, contenido_md, tokenize = 'unicode61 remove_diacritics 2');
        """
    )

    for m in data.materias:
        cur.execute("INSERT INTO materias VALUES (?, ?, ?, ?, ?)", (m["id"], m.get("nombre"), m.get("padre_id"), m.get("spij_materia_ref"), json.dumps(m, ensure_ascii=False)))
    for n in data.normas:
        jur = n.get("jurisdiccion") or infer_jurisdiccion(n["id"])
        n["jurisdiccion"] = jur
        cur.execute("INSERT INTO normas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (n["id"], jur, n.get("titulo"), n.get("tipo_dispositivo"), n.get("rango_jerarquico"), n.get("ambito_competencial"), n.get("vigente_desde"), n.get("vigente_hasta"), n.get("estado"), n.get("fecha_ultima_modificacion"), n.get("ultima_norma_modificatoria_id"), n.get("fecha_auditoria_fuente"), json.dumps(n.get("materias", []), ensure_ascii=False), json.dumps(n, ensure_ascii=False)))
        cur.execute("INSERT INTO normas_fts VALUES (?, ?, ?, ?, ?)", (n["id"], n.get("titulo") or "", n.get("tipo_dispositivo") or "", n.get("sector") or "", n.get("contenido_md") or ""))
    for a in data.articulos:
        jur = a.get("jurisdiccion") or infer_jurisdiccion(a["id"])
        a["jurisdiccion"] = jur
        cur.execute("INSERT INTO articulos VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (a["id"], jur, a.get("norma_id"), str(a.get("numero_articulo", "")), a.get("titulo_articulo"), a.get("vigente_desde"), a.get("vigente_hasta"), a.get("estado"), json.dumps(a.get("materias", []), ensure_ascii=False), a.get("contenido_md", ""), json.dumps(a, ensure_ascii=False)))
        cur.execute("INSERT INTO articulos_fts VALUES (?, ?, ?, ?, ?)", (a["id"], a.get("norma_id") or "", str(a.get("numero_articulo", "")), a.get("titulo_articulo") or "", a.get("contenido_md") or ""))
    for ar in data.aristas:
        cur.execute("INSERT INTO aristas VALUES (?, ?, ?, ?, ?, ?, ?)", (ar["id"], ar.get("origen_id"), ar.get("destino_id"), ar.get("tipo"), ar.get("nivel_confianza"), ar.get("justificacion"), json.dumps(ar, ensure_ascii=False)))
    for ant in data.antinomias:
        cur.execute("INSERT INTO antinomias VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (ant["id"], ant.get("titulo"), ant.get("norma_a_id"), ant.get("norma_b_id"), ant.get("tipo_antinomia"), ant.get("prevalece_id"), ant.get("estado"), json.dumps(ant.get("criterios_aplicables", []), ensure_ascii=False), json.dumps(ant.get("materias", []), ensure_ascii=False), json.dumps(ant, ensure_ascii=False)))
    for j in data.jurisprudencia:
        cur.execute("INSERT INTO jurisprudencia VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (j["id"], j.get("organo"), j.get("expediente"), j.get("fecha_resolucion"), 1 if j.get("es_precedente_vinculante") else 0, j.get("efecto"), json.dumps(j.get("articulos_vinculados", []), ensure_ascii=False), json.dumps(j.get("materias", []), ensure_ascii=False), j.get("ratio_decidendi"), json.dumps(j, ensure_ascii=False)))
        cur.execute("INSERT INTO jurisprudencia_fts VALUES (?, ?, ?, ?, ?)", (j["id"], j.get("organo") or "", j.get("expediente") or "", j.get("ratio_decidendi") or "", j.get("contenido_md") or ""))
    for pl in data.proyectos_ley:
        cur.execute("INSERT INTO proyectos_ley VALUES (?, ?, ?, ?, ?, ?, ?)", (pl["id"], pl.get("numero_pl"), pl.get("titulo"), pl.get("rango_propuesto"), pl.get("estado_tramite"), json.dumps(pl.get("materias", []), ensure_ascii=False), json.dumps(pl, ensure_ascii=False)))

    counts = {
        "materias": len(data.materias),
        "normas": len(data.normas),
        "articulos": len(data.articulos),
        "aristas": len(data.aristas),
        "antinomias": len(data.antinomias),
        "jurisprudencia": len(data.jurisprudencia),
        "proyectos_ley": len(data.proyectos_ley),
    }
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("compiled_at_utc", datetime.now(timezone.utc).isoformat()))
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("counts_json", json.dumps(counts, ensure_ascii=False)))
    conn.commit()
    conn.close()
    return counts
