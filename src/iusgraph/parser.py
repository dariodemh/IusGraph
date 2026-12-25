"""Lector de archivos Markdown + YAML frontmatter del vault Obsidian."""

from __future__ import annotations

import json
from datetime import date, datetime
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

from .jurisdicciones import cargar_proyecto
from .models import VaultData, hash_contenido


_LECTOR = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # el mismo lector seguro, escrito en C: unas ocho veces más rápido


def leer_yaml(texto: str) -> Any:
    return yaml.load(texto, Loader=_LECTOR)


def _normalize_yaml_value(value: Any) -> Any:
    """Convierte objetos date/datetime de PyYAML a cadenas ISO-8601 serializables en JSON."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [_normalize_yaml_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _normalize_yaml_value(v) for k, v in value.items()}
    return value


def parse_markdown_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        return {}, raw.strip()
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return {}, raw.strip()
    meta = _normalize_yaml_value(leer_yaml(parts[1]) or {})
    body = parts[2].strip()
    return meta, body


def load_vault(vault_dir: Path) -> VaultData:
    cargar_proyecto(vault_dir)
    data = VaultData()
    archivos = [f for f in sorted(vault_dir.rglob("*.md")) if not any(p.startswith(".") for p in f.relative_to(vault_dir).parts)]
    with ThreadPoolExecutor(16) as grupo:  # en Windows el antivirus revisa cada archivo al abrirlo: de a uno son minutos
        list(grupo.map(Path.read_bytes, archivos, chunksize=64))
    for md_file in archivos:
        meta, body = parse_markdown_frontmatter(md_file)
        entity_type = meta.get("entity_type")
        if not entity_type:
            continue

        rel_source = md_file.relative_to(vault_dir).as_posix()
        if entity_type == "aristas_lote":
            lote_alcance = meta.get("alcance")
            for item in meta.get("aristas", []):
                record = dict(item)
                record["_source_file"] = rel_source
                if lote_alcance and "alcance_declarado" not in record:
                    record["alcance_declarado"] = lote_alcance
                if record.get("estado") == "suprimida":
                    data.supresiones.append(record)
                else:
                    data.aristas.append(record)
            continue

        record = dict(meta)
        record["contenido_md"] = body
        record["_source_file"] = rel_source

        if entity_type == "materia":
            data.materias.append(record)
        elif entity_type == "norma":
            data.normas.append(record)
        elif entity_type == "articulo":
            data.articulos.append(record)
        elif entity_type == "arista":
            data.aristas.append(record)
        elif entity_type == "antinomia":
            data.antinomias.append(record)
        elif entity_type == "jurisprudencia":
            data.jurisprudencia.append(record)
        elif entity_type == "proyecto_ley":
            data.proyectos_ley.append(record)
        elif entity_type == "wiki":
            data.wiki.append(record)
        elif entity_type == "observacion":
            record.setdefault("visibilidad", "publica")
            data.observaciones.append(record)
        else:
            data.unknown_entities.append(
                {"entity_type": entity_type, "_source_file": rel_source, "id": record.get("id")}
            )

    _aplicar_cotejos(data, vault_dir / COTEJOS)
    return data


COTEJOS = "cotejos.jsonl"


def _aplicar_cotejos(data: VaultData, ruta: Path) -> None:
    """Quita el aviso «por comprobar» de los artículos que ya se compararon con la fuente.

    Cada renglón guarda la huella del texto comparado: si el texto cambia, el cotejo deja de valer y el aviso vuelve.
    """
    if not ruta.exists():
        return
    hechos = {c["id"]: c for c in map(json.loads, filter(str.strip, ruta.read_text(encoding="utf-8").splitlines()))}
    for a in data.articulos:
        c = hechos.get(a.get("id"))
        if c and a.get("requiere_cotejo") and c["huella"] == hash_contenido(a["contenido_md"]):
            del a["requiere_cotejo"]
            a["cotejado"] = c["fecha"]
