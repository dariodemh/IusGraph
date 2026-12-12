"""Extractor semántico asistido por LLM para LexGraph (Claude Code CLI + OpenCode Go CLI + Subagente Hydrogen).

Reglas de diseño obligatorias (ver `uwu.md`):
1. Separación estricta parser vs. LLM: el texto oficial y la segmentación de artículos son siempre
   determinísticos (`spij_ingest.py`); este módulo NUNCA reescribe ni altera texto oficial.
2. Enrutamiento por perfil (todos configurables en `.env` o por CLI):
   - `fast`: **Claude Haiku vía Claude Code CLI** (`claude -p --model haiku --output-format json`) — clasificación de materias y aristas explícitas (<=100K).
   - `bulk`: **DeepSeek V4.1 Flash vía OpenCode Go CLI** (`opencode-go/deepseek-v4.1-flash`) — barridos masivos de códigos enteros y sentencias largas (1M tarifa plana).
   - `deep`: **Gemini 4 Hydrogen vía subagente nativo Antigravity** (con fallback CLI a `opencode-go/hy4` si se ejecuta headless) — antinomias sutiles, derogaciones tácitas y dictámenes de PL.
3. Optimización de caché: la taxonomía de `vault/materias/` y el esquema de salida se mantienen como
   prefijo fijo del prompt.
4. Staging seguro: toda arista o antinomia propuesta se enruta a `proposals/` con `nivel_confianza: "llm"`,
   nunca mutando `vault/` directamente.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .models import (
    CRITERIOS_ANTINOMIA,
    TIPOS_ANTINOMIA,
    TIPOS_ARISTA_VALIDOS,
)
from .proposals import proponer_antinomia, proponer_arista

DEFAULT_FAST_MODEL = "haiku"
DEFAULT_BULK_MODEL = "opencode-go/deepseek-v4.1-flash"
DEFAULT_DEEP_MODEL = "opencode-go/hy4"


def _load_dotenv(env_path: Path = Path(".env")) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


@dataclass(frozen=True)
class SemanticConfig:
    fast_backend: str = "claude-cli"
    bulk_backend: str = "opencode-cli"
    deep_backend: str = "opencode-cli"
    claude_bin: str = "claude"
    opencode_bin: str = "opencode"
    fast_model: str = DEFAULT_FAST_MODEL
    bulk_model: str = DEFAULT_BULK_MODEL
    deep_model: str = DEFAULT_DEEP_MODEL
    openai_base_url: str = "https://api.deepseek.com/v1"
    openai_api_key: str = ""
    openai_model: str = "deepseek/deepseek-v4.1-flash-1017"
    timeout_seconds: int = 120

    @classmethod
    def from_env(cls, env_path: Path = Path(".env")) -> SemanticConfig:
        file_env = _load_dotenv(env_path)

        def get(key: str, default: str) -> str:
            return os.environ.get(key) or file_env.get(key) or default

        return cls(
            fast_backend=get("LLM_FAST_BACKEND", "claude-cli"),
            bulk_backend=get("LLM_BULK_BACKEND", "opencode-cli"),
            deep_backend=get("LLM_DEEP_BACKEND", "opencode-cli"),
            claude_bin=get("CLAUDE_BIN", "claude"),
            opencode_bin=get("OPENCODE_BIN", "opencode"),
            fast_model=get("LLM_FAST_MODEL", DEFAULT_FAST_MODEL),
            bulk_model=get("LLM_BULK_MODEL", DEFAULT_BULK_MODEL),
            deep_model=get("LLM_DEEP_MODEL", DEFAULT_DEEP_MODEL),
            openai_base_url=get("LLM_BASE_URL", "https://api.deepseek.com/v1"),
            openai_api_key=get("LLM_API_KEY", ""),
            openai_model=get("LLM_MODEL", "deepseek/deepseek-v4.1-flash-1017"),
            timeout_seconds=int(get("LLM_TIMEOUT_SECONDS", "120")),
        )

    def resolve_backend(self, profile: str = "fast") -> str:
        if profile == "fast":
            return self.fast_backend
        if profile == "bulk":
            return self.bulk_backend
        if profile == "deep":
            return self.deep_backend
        raise ValueError(f"Perfil semántico inválido: '{profile}'. Usa 'fast', 'bulk' o 'deep'.")

    def resolve_model(self, profile: str = "fast", model_override: str | None = None) -> str:
        if model_override:
            return model_override
        backend = self.resolve_backend(profile)
        if backend == "openai-api":
            return self.openai_model
        if profile == "fast":
            return self.fast_model
        if profile == "bulk":
            return self.bulk_model
        if profile == "deep":
            return self.deep_model
        raise ValueError(f"Perfil semántico inválido: '{profile}'. Usa 'fast', 'bulk' o 'deep'.")


def extract_json_payload(raw_text: str) -> dict[str, Any]:
    """Extrae el primer objeto JSON válido desde texto plano o bloques ```json```."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"No se pudo extraer un objeto JSON válido de la respuesta del LLM: {raw_text[:240]!r}")


def parse_opencode_jsonl(stdout: str) -> tuple[str, dict[str, Any]]:
    """Extrae el texto concatenado y metadatos de tokens desde la salida `--format json` de OpenCode."""
    text_parts: list[str] = []
    usage: dict[str, Any] = {"tokens": {}, "cost": 0, "session_id": None}
    for line in stdout.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("sessionID") and not usage["session_id"]:
            usage["session_id"] = ev["sessionID"]
        part = ev.get("part") or {}
        if ev.get("type") == "text" and isinstance(part.get("text"), str):
            text_parts.append(part["text"])
        elif ev.get("type") == "step_finish":
            if isinstance(part.get("tokens"), dict):
                usage["tokens"] = part["tokens"]
            if "cost" in part:
                usage["cost"] = part["cost"]
    return "".join(text_parts).strip(), usage


def invoke_opencode_cli(
    prompt: str,
    *,
    model: str,
    config: SemanticConfig,
    attachment_text: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ejecuta `opencode run --standalone --format json --archived` y devuelve (json_data, usage)."""
    resolved_bin = shutil.which(config.opencode_bin) or config.opencode_bin
    tmp_path: Path | None = None
    try:
        cmd = [
            resolved_bin,
            "run",
            "--standalone",
            "--model",
            model,
            "--format",
            "json",
            "--archived",
        ]
        # En Windows evita límites de línea de comando adjuntando el contenido largo como archivo.
        if attachment_text is not None:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".txt", prefix="lexgraph_ctx_", delete=False, encoding="utf-8"
            ) as fh:
                fh.write(attachment_text)
                tmp_path = Path(fh.name)
            cmd.extend(["--file", str(tmp_path)])
        cmd.append(prompt)

        proc = subprocess.run(
            cmd,
            input="",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=config.timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"OpenCode CLI falló (exit {proc.returncode}) con modelo '{model}': {proc.stderr.strip() or proc.stdout.strip()[:400]}"
            )
        raw_text, usage = parse_opencode_jsonl(proc.stdout)
        if not raw_text:
            raise RuntimeError(f"OpenCode CLI no devolvió texto útil para el modelo '{model}'.")
        return extract_json_payload(raw_text), usage
    finally:
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def invoke_openai_compatible(
    system_prompt: str,
    user_prompt: str,
    *,
    model: str,
    config: SemanticConfig,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fallback estándar sobre API compatible con OpenAI (sin dependencias externas)."""
    if not config.openai_api_key:
        raise RuntimeError("LLM_API_KEY no está configurada para el backend 'openai-api'.")
    url = config.openai_base_url.rstrip("/") + "/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.openai_api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=config.timeout_seconds) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    usage = {"tokens": data.get("usage", {}), "cost": 0, "session_id": None}
    return extract_json_payload(content), usage


def invoke_claude_cli(
    system_prompt: str,
    user_prompt: str,
    *,
    model: str,
    config: SemanticConfig,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ejecuta Claude Code CLI (`claude -p --model <model> --output-format json`) enviando el prompt por stdin."""
    resolved_bin = shutil.which(config.claude_bin) or config.claude_bin
    cmd = [
        resolved_bin,
        "-p",
        "--model",
        model,
        "--output-format",
        "json",
        "--system-prompt",
        system_prompt,
    ]
    proc = subprocess.run(
        cmd,
        input=user_prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=config.timeout_seconds,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Claude Code CLI falló (exit {proc.returncode}) con modelo '{model}': {proc.stderr.strip() or proc.stdout.strip()[:400]}"
        )
    envelope = json.loads(proc.stdout)
    raw_text = envelope.get("result") if isinstance(envelope, dict) else proc.stdout
    usage = {
        "tokens": envelope.get("usage", {}) if isinstance(envelope, dict) else {},
        "cost": envelope.get("total_cost_usd", 0) if isinstance(envelope, dict) else 0,
        "session_id": envelope.get("session_id") if isinstance(envelope, dict) else None,
    }
    return extract_json_payload(str(raw_text or "")), usage


RunnerFn = Callable[[str, str, str], tuple[dict[str, Any], dict[str, Any]]]


def _default_runner(config: SemanticConfig, profile: str) -> RunnerFn:
    backend = config.resolve_backend(profile)

    def _run(system_prefix: str, user_payload: str, model: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if backend == "claude-cli":
            return invoke_claude_cli(system_prefix, user_payload, model=model, config=config)
        if backend == "openai-api":
            return invoke_openai_compatible(system_prefix, user_payload, model=model, config=config)
        # OpenCode Go CLI: adjunta el prefijo fijo + contexto como archivo temporal.
        combined = f"{system_prefix}\n\n---\n\n{user_payload}"
        return invoke_opencode_cli(
            "Lee el archivo adjunto con las instrucciones del esquema LexGraph y el documento jurídico. "
            "Responde ÚNICAMENTE con el objeto JSON válido solicitado, sin texto adicional ni bloques markdown.",
            model=model,
            config=config,
            attachment_text=combined,
        )

    return _run


def _load_db_context(db_path: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Carga taxonomía de `materias` y catálogo de `normas` desde SQLite para el prefijo cacheable."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    materias = [
        {"id": r["id"], "nombre": r["nombre"]}
        for r in conn.execute("SELECT id, nombre FROM materias ORDER BY id").fetchall()
    ]
    normas = [
        {"id": r["id"], "jurisdiccion": r["jurisdiccion"], "titulo": r["titulo"]}
        for r in conn.execute("SELECT id, jurisdiccion, titulo FROM normas ORDER BY id").fetchall()
    ]
    conn.close()
    return materias, normas


def build_cached_taxonomy_prefix(materias: list[dict[str, str]], normas: list[dict[str, str]]) -> str:
    """Construye el prefijo determinístico y estable para maximizar prompt caching."""
    mat_lines = "\n".join(f"- {m['id']}: {m['nombre']}" for m in materias)
    norm_lines = "\n".join(f"- {n['id']} [{n['jurisdiccion']}]: {n['titulo']}" for n in normas)
    edge_types = ", ".join(sorted(TIPOS_ARISTA_VALIDOS))
    ant_types = ", ".join(sorted(TIPOS_ANTINOMIA))
    ant_crit = ", ".join(sorted(CRITERIOS_ANTINOMIA))
    return (
        "Eres el extractor semántico de LexGraph (grafo jurídico bitemporal multijurisdicción).\n"
        "REGLA ABSOLUTA: nunca inventes IDs que no existan en el catálogo salvo que el texto cite "
        "explícitamente una norma externa en formato canónico (<jur>/<tipo>/<numero>). Nunca reescribas texto oficial.\n\n"
        f"TAXONOMÍA DE MATERIAS DISPONIBLES:\n{mat_lines}\n\n"
        f"NORMAS CONOCIDAS EN EL GRAFO:\n{norm_lines}\n\n"
        f"TIPOS DE ARISTA PERMITIDOS: {edge_types}\n"
        f"TIPOS DE ANTINOMIA PERMITIDOS: {ant_types}\n"
        f"CRITERIOS DE RESOLUCIÓN PERMITIDOS: {ant_crit}\n"
    )


def extract_article_semantics(
    db_path: Path,
    articulo_id: str,
    *,
    profile: str = "fast",
    model_override: str | None = None,
    stage_proposals: bool = False,
    proposals_dir: Path = Path("proposals"),
    config: SemanticConfig | None = None,
    runner: RunnerFn | None = None,
) -> dict[str, Any]:
    """Clasifica un artículo en `materias` y extrae aristas explícitas tipificadas."""
    cfg = config or SemanticConfig.from_env()
    model = cfg.resolve_model(profile=profile, model_override=model_override)
    run_fn = runner or _default_runner(cfg, profile)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT id, jurisdiccion, norma_id, numero_articulo, titulo_articulo, contenido_md "
        "FROM articulos WHERE id = ?",
        (articulo_id,),
    ).fetchone()
    conn.close()
    if not row:
        raise ValueError(f"Artículo no encontrado en {db_path}: '{articulo_id}'.")

    materias, normas = _load_db_context(db_path)
    valid_materia_ids = {m["id"] for m in materias}
    prefix = build_cached_taxonomy_prefix(materias, normas)

    user_prompt = (
        "TAREA: Analiza el siguiente artículo oficial y devuelve estrictamente un JSON con esta estructura:\n"
        '{\n'
        '  "materias": ["materia/..."],\n'
        '  "aristas": [\n'
        '    {"tipo": "REMITE_A", "destino": "<id_canonico>", "explicacion": "motivo breve basado en el texto"}\n'
        '  ],\n'
        '  "resumen_tecnico": "1 oración neutral sobre el objeto del artículo"\n'
        '}\n\n'
        f"ARTÍCULO OBJETIVO:\n"
        f"- id: {row['id']}\n"
        f"- jurisdiccion: {row['jurisdiccion']}\n"
        f"- norma_id: {row['norma_id']}\n"
        f"- numero_articulo: {row['numero_articulo']}\n"
        f"- titulo_articulo: {row['titulo_articulo']}\n\n"
        f"TEXTO OFICIAL:\n{row['contenido_md']}\n"
    )

    data, usage = run_fn(prefix, user_prompt, model)

    raw_materias = data.get("materias") or []
    materias_validas = [m for m in raw_materias if isinstance(m, str) and m in valid_materia_ids]
    materias_descartadas = [m for m in raw_materias if isinstance(m, str) and m not in valid_materia_ids]

    aristas_limpias: list[dict[str, Any]] = []
    propuestas_creadas: list[dict[str, Any]] = []
    for idx, edge in enumerate(data.get("aristas") or [], start=1):
        if not isinstance(edge, dict):
            continue
        tipo = str(edge.get("tipo", "")).strip()
        destino = str(edge.get("destino", "")).strip()
        explicacion = str(edge.get("explicacion", "")).strip()
        if tipo not in TIPOS_ARISTA_VALIDOS or not destino or destino == articulo_id:
            continue
        item = {
            "origen": articulo_id,
            "destino": destino,
            "tipo": tipo,
            "nivel_confianza": "llm",
            "explicacion": explicacion,
        }
        aristas_limpias.append(item)
        if stage_proposals:
            slug_orig = re.sub(r"[^a-z0-9]+", "-", articulo_id.lower()).strip("-")[:32]
            slug_dest = re.sub(r"[^a-z0-9]+", "-", destino.lower()).strip("-")[:28]
            arista_id = f"arista/llm-{slug_orig}-{tipo.lower().replace('_', '-')}-{slug_dest}-{idx}"
            res = proponer_arista(
                db_path,
                proposals_dir,
                arista_id=arista_id,
                origen_id=articulo_id,
                destino_id=destino,
                tipo=tipo,
                justificacion=explicacion or "Arista explícita detectada por extractor semántico.",
                fuente_oficial=f"Análisis semántico sobre {articulo_id}",
                propuesto_por=f"semantic-extractor:{model}",
            )
            propuestas_creadas.append(res)

    return {
        "articulo_id": articulo_id,
        "modelo": model,
        "perfil": profile,
        "nivel_confianza": "llm",
        "materias_sugeridas": materias_validas,
        "materias_descartadas": materias_descartadas,
        "aristas_sugeridas": aristas_limpias,
        "resumen_tecnico": str(data.get("resumen_tecnico", "")).strip(),
        "propuestas_staging": propuestas_creadas,
        "uso": usage,
    }


def analyze_antinomies(
    db_path: Path,
    articulo_id: str,
    *,
    profile: str = "deep",
    model_override: str | None = None,
    max_candidates: int = 6,
    stage_proposals: bool = False,
    proposals_dir: Path = Path("proposals"),
    config: SemanticConfig | None = None,
    runner: RunnerFn | None = None,
) -> dict[str, Any]:
    """Analiza posibles antinomias, derogaciones tácitas o equivalencias comparadas contra nodos vecinos."""
    cfg = config or SemanticConfig.from_env()
    model = cfg.resolve_model(profile=profile, model_override=model_override)
    run_fn = runner or _default_runner(cfg, profile)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    target = conn.execute(
        "SELECT id, jurisdiccion, norma_id, numero_articulo, titulo_articulo, materias_json, contenido_md "
        "FROM articulos WHERE id = ?",
        (articulo_id,),
    ).fetchone()
    if not target:
        conn.close()
        raise ValueError(f"Artículo no encontrado en {db_path}: '{articulo_id}'.")

    target_materias = set(json.loads(target["materias_json"] or "[]"))
    all_others = conn.execute(
        "SELECT id, jurisdiccion, norma_id, numero_articulo, titulo_articulo, materias_json, contenido_md "
        "FROM articulos WHERE id != ? AND (vigente_hasta IS NULL OR vigente_hasta = '')",
        (articulo_id,),
    ).fetchall()
    conn.close()

    scored: list[tuple[int, sqlite3.Row]] = []
    for r in all_others:
        other_mats = set(json.loads(r["materias_json"] or "[]"))
        overlap = len(target_materias & other_mats)
        if overlap > 0:
            scored.append((overlap, r))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    candidates = [r for _, r in scored[:max_candidates]]

    materias, normas = _load_db_context(db_path)
    prefix = build_cached_taxonomy_prefix(materias, normas)

    cand_blocks = []
    for c in candidates:
        cand_blocks.append(
            f"### {c['id']} [{c['jurisdiccion']}] — Art. {c['numero_articulo']} ({c['titulo_articulo']})\n"
            f"{c['contenido_md'][:1200]}"
        )
    cand_text = "\n\n".join(cand_blocks) if cand_blocks else "(Sin artículos candidatos vigentes en las mismas materias)"

    user_prompt = (
        "TAREA DE ANÁLISIS PROFUNDO: Evalúa el artículo objetivo frente a los artículos candidatos.\n"
        "Detecta SOLO conflictos reales (antinomias o derogaciones tácitas dentro de la misma jurisdicción) "
        "y equivalencias funcionales claras entre jurisdicciones distintas (`EQUIVALENTE_FUNCIONAL` / `ARMONIZA_CON`).\n"
        "Recuerda: entre jurisdicciones soberanas distintas NO existe antinomia por lex_superior doméstico, sino "
        "`competencia` o relación comparada.\n\n"
        "Devuelve estrictamente un JSON con esta estructura:\n"
        '{\n'
        '  "antinomias": [\n'
        '    {\n'
        '      "slug": "slug-corto-en-minusculas",\n'
        '      "otro_articulo_id": "<id_candidato>",\n'
        '      "tipo_conflicto": "parcial-parcial",\n'
        '      "criterios_aplicables": ["lex_specialis"],\n'
        '      "norma_prevaleciente": "<id_o_null>",\n'
        '      "estado_resolucion": "en_debate",\n'
        '      "analisis_md": "Explicación jurídica concisa"\n'
        '    }\n'
        '  ],\n'
        '  "equivalencias_comparadas": [\n'
        '    {"tipo": "EQUIVALENTE_FUNCIONAL", "destino": "<id_candidato>", "explicacion": "motivo comparado"}\n'
        '  ]\n'
        '}\n\n'
        f"ARTÍCULO OBJETIVO:\n"
        f"- id: {target['id']} [{target['jurisdiccion']}]\n"
        f"- Art. {target['numero_articulo']}: {target['titulo_articulo']}\n"
        f"{target['contenido_md']}\n\n"
        f"ARTÍCULOS CANDIDATOS:\n{cand_text}\n"
    )

    data, usage = run_fn(prefix, user_prompt, model)

    propuestas_creadas: list[dict[str, Any]] = []
    antinomias_validas: list[dict[str, Any]] = []
    for ant in data.get("antinomias") or []:
        if not isinstance(ant, dict):
            continue
        otro = str(ant.get("otro_articulo_id", "")).strip()
        tipo_c = str(ant.get("tipo_conflicto", "")).strip()
        criterios = [c for c in (ant.get("criterios_aplicables") or []) if c in CRITERIOS_ANTINOMIA]
        if not otro or tipo_c not in TIPOS_ANTINOMIA or not criterios:
            continue
        slug = re.sub(r"[^a-z0-9-]+", "-", str(ant.get("slug", "conflicto")).lower()).strip("-") or "conflicto"
        ant_id = f"antinomia/{slug}"
        item = {
            "id": ant_id,
            "nodos_en_conflicto": [articulo_id, otro],
            "tipo_conflicto": tipo_c,
            "criterios_aplicables": criterios,
            "norma_prevaleciente": ant.get("norma_prevaleciente"),
            "estado_resolucion": ant.get("estado_resolucion") or "en_debate",
            "analisis_md": str(ant.get("analisis_md", "")).strip(),
            "nivel_confianza": "llm",
        }
        antinomias_validas.append(item)
        if stage_proposals:
            res = proponer_antinomia(
                db_path,
                proposals_dir,
                antinomia_id=ant_id,
                titulo=str(ant.get("titulo") or f"Posible conflicto entre {articulo_id} y {otro}"),
                norma_a_id=articulo_id,
                norma_b_id=otro,
                tipo_antinomia=tipo_c,
                criterios_aplicables=criterios,
                materias=sorted(target_materias) or ["materia/administrativo"],
                analisis_md=item["analisis_md"] or "Posible antinomia detectada por análisis profundo.",
                fuente_oficial=f"Análisis profundo ({model}) sobre {articulo_id} y {otro}",
                prevalece_id=item["norma_prevaleciente"],
                estado=item["estado_resolucion"],
                propuesto_por=f"semantic-extractor:{model}",
            )
            propuestas_creadas.append(res)

    equivalencias_validas: list[dict[str, Any]] = []
    for idx, eq in enumerate(data.get("equivalencias_comparadas") or [], start=1):
        if not isinstance(eq, dict):
            continue
        tipo = str(eq.get("tipo", "")).strip()
        destino = str(eq.get("destino", "")).strip()
        explicacion = str(eq.get("explicacion", "")).strip()
        if tipo not in {"EQUIVALENTE_FUNCIONAL", "ARMONIZA_CON", "IMPLEMENTA_ACUERDO"} or not destino:
            continue
        equivalencias_validas.append(
            {"origen": articulo_id, "destino": destino, "tipo": tipo, "explicacion": explicacion, "nivel_confianza": "llm"}
        )
        if stage_proposals:
            slug_o = re.sub(r"[^a-z0-9]+", "-", articulo_id.lower()).strip("-")[:28]
            slug_d = re.sub(r"[^a-z0-9]+", "-", destino.lower()).strip("-")[:28]
            res = proponer_arista(
                db_path,
                proposals_dir,
                arista_id=f"arista/llm-comp-{slug_o}-{slug_d}-{idx}",
                origen_id=articulo_id,
                destino_id=destino,
                tipo=tipo,
                justificacion=explicacion or "Equivalencia comparada detectada por análisis profundo.",
                fuente_oficial=f"Análisis comparado ({model}) sobre {articulo_id} y {destino}",
                propuesto_por=f"semantic-extractor:{model}",
            )
            propuestas_creadas.append(res)

    return {
        "articulo_id": articulo_id,
        "candidatos_evaluados": [c["id"] for c in candidates],
        "modelo": model,
        "perfil": profile,
        "nivel_confianza": "llm",
        "antinomias_detectadas": antinomias_validas,
        "equivalencias_comparadas": equivalencias_validas,
        "propuestas_staging": propuestas_creadas,
        "uso": usage,
    }
