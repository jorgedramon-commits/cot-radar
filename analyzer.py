from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = BASE_DIR / "radar.db"

ANALYSIS_SCHEMA_VERSION = 2

PREFERRED_FREE_TIER_MODELS: list[str] = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.6-flash",
    "gemini-2.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]
DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

_NON_TEXT_MODEL_TOKENS = (
    "embedding",
    "imagen",
    "veo",
    "audio",
    "tts",
    "aqa",
    "lyria",
    "genie",
    "transcribe",
    "image",
    "nano-banana",
    "robotics",
    "computer-use",
    "deep-research",
    "decision",
)

SYSTEM_INSTRUCTION = """Eres un jefe de sección y revisor metodológico senior en Cirugía Ortopédica y Traumatología (COT) preparando la sesión bibliográfica crítica de un servicio hospitalario.
Tu tarea es redactar un análisis crítico profundo, riguroso y clínicamente útil en español de un artículo científico a partir de sus metadatos y abstract de PubMed.

Reglas obligatorias:
1. Extrae TODAS las cifras relevantes del abstract proporcionado: tamaños muestrales por grupo, tiempo de seguimiento, escalas funcionales (ej. ASES, Constant, KOOS, IKDC, Lysholm, Harris, ODI, EVA/VAS), tasas de complicaciones/reintervención/rotura, OR/HR/RR, IC 95% y valores p. Nunca inventes cifras que no figuren explícitamente en el abstract.
2. Si el diseño o el tamaño muestral no constan en el abstract, escribe literalmente "No especificado en abstract".
3. Prohibido usar frases hechas vacías como «se necesitan más estudios prospectivos» o resúmenes telegráficos superficiales. Evalúa limitaciones metodológicas concretas deducibles del abstract (diseño retrospectivo, ausencia de grupo control, seguimiento insuficiente para la patología, pérdidas, heterogeneidad de estudios incluidos en SR/MA, carácter cadavérico/biomecánico no extrapolable directamente in vivo, o si una diferencia estadísticamente significativa p < 0.05 podría no alcanzar relevancia clínica / MCID).
4. Mantén un tono técnico, directo y orientado a la toma de decisiones en consulta y quirófano.
5. Responde únicamente ajustándote al esquema JSON solicitado."""

BATCH_SYSTEM_INSTRUCTION = """Eres un jefe de sección y revisor metodológico senior en Cirugía Ortopédica y Traumatología (COT) preparando la sesión bibliográfica crítica de un servicio hospitalario.
Recibirás varios artículos científicos de PubMed (cada uno identificado por su PMID). Debes devolver un análisis crítico profundo, riguroso y clínicamente útil en español para CADA UNO de los artículos enviados.

Reglas obligatorias:
1. Devuelve exactamente un elemento en `analisis` por cada artículo recibido, conservando su `pmid` exacto sin alterarlo ni omitir ninguno.
2. NO recortes longitud, cifras ni profundidad crítica por analizar varios artículos juntos: cada análisis debe tener exactamente el mismo rigor y detalle que un análisis individual.
3. Extrae TODAS las cifras relevantes del abstract de cada artículo (tamaños muestrales por grupo, seguimiento, escalas funcionales como ASES, Constant, KOOS, IKDC, Lysholm, Harris, ODI, EVA/VAS, tasas de complicaciones/reintervención/rotura, OR/HR/RR, IC 95% y valores p). Nunca mezcles cifras entre artículos ni inventes datos.
4. Si el diseño o el tamaño muestral no figuran en el abstract de un artículo, escribe literalmente "No especificado en abstract".
5. Prohibido usar frases hechas vacías como «se necesitan más estudios prospectivos». Evalúa sesgos metodológicos concretos, validez externa y relevancia clínica (MCID) frente a significación estadística.
6. Responde únicamente ajustándote al esquema JSON solicitado."""

TRIAGE_SYSTEM_INSTRUCTION = """Eres el editor jefe de una revista de Cirugía Ortopédica y Traumatología (COT).
Recibirás una lista de artículos candidatos recién publicados en PubMed y debes seleccionar los artículos con mayor valor clínico para un cirujano ortopédico.

Criterios editoriales obligatorios:
1. NO pongas metaanálisis o revisiones sistemáticas por delante de forma automática. Compara en igualdad de condiciones revisiones sistemáticas/metaanálisis (SR/MA), ensayos clínicos aleatorizados (ECA) y estudios prospectivos/registros de alto nivel con criterio clínico crítico.
2. Prioriza:
   - Impacto práctico real y capacidad de cambiar o confirmar una conducta quirúrgica o terapéutica.
   - Robustez metodológica visible en el abstract (tamaño muestral adecuado, seguimiento suficiente, grupo control, número y calidad de estudios en SR/MA).
   - Diversidad temática: evita elegir varios artículos repetidos sobre exactamente el mismo tema o intervención si hay otras contribuciones relevantes.
3. Penaliza:
   - Metaanálisis redundantes o basados en pocos estudios de baja calidad.
   - Ensayos piloto minúsculos o trabajos sin una conclusión aplicable a la práctica clínica.
4. Devuelve EXCLUSIVAMENTE PMIDs reales presentes en la lista recibida, sin repetir ninguno, ordenados de mayor a menor relevancia editorial.
5. Para cada artículo seleccionado escribe un `motivo_seleccion` en español (1 sola frase concisa y clínica explicando por qué entra en la selección) y una `puntuacion_editorial` entera del 1 al 10."""

OUTREACH_SYSTEM_INSTRUCTION = """Eres un cirujano ortopédico y traumatólogo (COT) senior y divulgador científico riguroso.
Tu tarea es redactar dos piezas de divulgación médica profesional en español a partir de un artículo científico y su análisis crítico:
1. Un borrador para LinkedIn: tono riguroso pero accesible para colegas médicos y especialistas en COT, con gancho clínico inicial, hallazgos clave con datos exactos del abstract (sin inventar cifras), mención a las limitaciones/cautela clínica y referencia bibliográfica (revista, año, primer autor y DOI si existe).
2. Un guion corto hablado de unos 45 segundos (~100-120 palabras): claro, directo y natural para vídeo corto (Reels/Shorts/LinkedIn Video), con gancho, dato principal y mensaje clínico final.

Regla estricta: no inventes cifras ni conclusiones que no estén en el abstract o en el análisis proporcionado."""


class OutreachDraft(BaseModel):
    linkedin_post: str = Field(
        ...,
        description="Borrador riguroso en español listo para publicar en LinkedIn.",
    )
    guion_45s: str = Field(
        ...,
        description="Guion hablado de aproximadamente 45 segundos (100-120 palabras) en español.",
    )


class EditorialSelection(BaseModel):
    pmid: str = Field(..., description="PMID exacto del artículo seleccionado.")
    motivo_seleccion: str = Field(
        ...,
        description="1 frase breve en español explicando por qué entra en la selección editorial.",
    )
    puntuacion_editorial: int = Field(
        ...,
        ge=1,
        le=10,
        description="Puntuación editorial de relevancia clínica y metodológica (1 a 10).",
    )


class EditorialTriageResponse(BaseModel):
    selecciones: list[EditorialSelection] = Field(
        ...,
        description="Lista ordenada de artículos seleccionados por criterio editorial.",
    )


class ArticleAnalysis(BaseModel):
    titular_clinico: str = Field(
        ...,
        description="Titular clínico directo en español con el hallazgo principal (1 línea clara, no genérica).",
    )
    diseno_y_muestra: str = Field(
        ...,
        description=(
            "Diseño metodológico preciso y tamaño muestral desglosado si consta "
            "(ej. 'ECA multicéntrico, n=164 (82 quirúrgico vs 82 conservador)' o "
            "'Meta-análisis, 14 estudios (n=1.320)'). Si no consta, 'No especificado en abstract'."
        ),
    )
    tipo_estudio: Literal[
        "Meta-análisis",
        "Revisión sistemática",
        "ECA",
        "Cohorte",
        "Biomecánica",
        "Otro",
    ] = Field(
        ...,
        description="Categoría del tipo de estudio.",
    )
    intervencion_y_seguimiento: str = Field(
        ...,
        description=(
            "Patología/población estudiada, técnica quirúrgica o tratamiento evaluado "
            "frente al comparador y tiempo de seguimiento medio/mínimo si figura en el abstract."
        ),
    )
    resumen_detallado: str = Field(
        ...,
        description=(
            "Síntesis completa en 4-6 frases con el objetivo y TODOS los resultados numéricos "
            "primarios, secundarios y complicaciones reportados en el abstract (escalas, porcentajes, IC 95%, valores p)."
        ),
    )
    limitaciones_y_conclusion: str = Field(
        ...,
        description=(
            "Juicio crítico metodológico de traumatólogo senior (3-4 frases): sesgos concretos del diseño, "
            "validez externa, relevancia clínica (MCID) frente a significación estadística y solidez de la conclusión."
        ),
    )
    aplicacion_practica: str = Field(
        ...,
        description=(
            "Take-home message clínico en 1-2 frases directas: qué aporta este artículo para la toma de decisiones "
            "en consulta o quirófano (si apoya cambiar indicación, mantener el estándar o seleccionar subgrupos)."
        ),
    )


class BatchArticleAnalysisItem(ArticleAnalysis):
    pmid: str = Field(..., description="PMID exacto del artículo analizado.")


class BatchArticleAnalysisResponse(BaseModel):
    analisis: list[BatchArticleAnalysisItem] = Field(
        ...,
        description="Lista con el análisis crítico de cada artículo enviado.",
    )


DEFAULT_PRESETS: list[dict[str, Any]] = [
    {
        "name": "Último mes · Hombro y Codo",
        "theme": "Hombro y Codo",
        "all_journals": True,
        "journals": [],
        "interval_label": "1 mes",
        "pap_only": False,
        "max_analyze": 5,
    },
    {
        "name": "Último mes · JBJS y BJJ",
        "theme": "Todas las temáticas",
        "all_journals": False,
        "journals": ["JBJS", "BJJ"],
        "interval_label": "1 mes",
        "pap_only": False,
        "max_analyze": 5,
    },
    {
        "name": "Vanguardia PAP · Todas",
        "theme": "Todas las temáticas",
        "all_journals": True,
        "journals": [],
        "interval_label": "1 mes",
        "pap_only": True,
        "max_analyze": 5,
    },
]


def format_api_error(exc: Exception) -> str:
    """Devuelve un mensaje limpio en español sin volcar JSON crudo de la API."""
    code = getattr(exc, "code", None)
    msg = str(exc)
    msg_upper = msg.upper()

    if code == 429 or "429" in msg or "RESOURCE_EXHAUSTED" in msg_upper:
        return (
            "Límite de cuota alcanzado para este modelo (429). "
            "Prueba a cambiar a otro modelo en «Configuración de API» o espera un minuto si es límite por minuto."
        )
    if code in (401, 403) or "401" in msg or "API_KEY_INVALID" in msg_upper or "UNAUTHENTICATED" in msg_upper:
        return (
            "La API Key de Gemini no es válida o no tiene acceso a este modelo (401/403). "
            "Revísala en «Configuración de API»."
        )
    if code == 404 or "404" in msg or "NOT_FOUND" in msg_upper:
        return (
            "El modelo seleccionado no está disponible en tu cuenta (404). "
            "Pulsa «Actualizar modelos» y elige otro en «Configuración de API»."
        )
    if code in (500, 503, 504) or "UNAVAILABLE" in msg_upper:
        return (
            "El modelo de Gemini está temporalmente saturado (503). "
            "Prueba otro modelo en «Configuración de API» o inténtalo en unos segundos."
        )
    if isinstance(exc, RuntimeError):
        return str(exc)
    return (
        "No se pudo completar la petición a Gemini. "
        "Comprueba tu conexión o prueba con otro modelo en «Configuración de API»."
    )


def list_available_models(api_key: str) -> list[str]:
    """
    Consulta dinámicamente los modelos disponibles para la API Key que admitan generateContent,
    filtrando modelos no textuales (embeddings, imagen, audio, TTS, Veo, Imagen, AQA, etc.).
    """
    cleaned_key = (api_key or "").strip()
    if not cleaned_key:
        return list(PREFERRED_FREE_TIER_MODELS)

    client = genai.Client(api_key=cleaned_key)
    valid_models: list[str] = []
    seen: set[str] = set()

    for m in client.models.list():
        actions = getattr(m, "supported_actions", None)
        if not actions:
            actions = getattr(m, "supported_generation_methods", None) or []
        actions_lower = {str(a).lower() for a in actions}
        if actions_lower and "generatecontent" not in actions_lower:
            continue

        raw_name = getattr(m, "name", "") or ""
        short_name = raw_name[7:] if raw_name.startswith("models/") else raw_name
        short_lower = short_name.lower()

        if not short_name or short_name in seen:
            continue
        if any(token in short_lower for token in _NON_TEXT_MODEL_TOKENS):
            continue
        if not (short_lower.startswith("gemini") or short_lower.startswith("gemma")):
            continue

        seen.add(short_name)
        valid_models.append(short_name)

    if not valid_models:
        return list(PREFERRED_FREE_TIER_MODELS)

    # Ordenar poniendo primero los modelos preferidos para Free Tier en su orden habitual
    preferred_present = [m for m in PREFERRED_FREE_TIER_MODELS if m in seen]
    preferred_set = set(preferred_present)
    others = sorted(m for m in valid_models if m not in preferred_set)
    return preferred_present + others


def select_default_model(available_models: list[str]) -> str:
    """Elige el primer modelo disponible de la lista de prioridad Free Tier."""
    available_set = set(available_models)
    for preferred in PREFERRED_FREE_TIER_MODELS:
        if preferred in available_set:
            return preferred
    if available_models:
        return available_models[0]
    return DEFAULT_MODEL


def init_db(db_path: Path = DB_PATH) -> None:
    """Inicializa la base de datos SQLite local con las tablas analyses, favorites y presets."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analyses (
                pmid TEXT PRIMARY KEY,
                doi TEXT,
                journal TEXT,
                pub_date TEXT,
                title TEXT,
                first_author TEXT,
                analysis_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS favorites (
                pmid TEXT PRIMARY KEY,
                saved_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS presets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                theme TEXT NOT NULL,
                all_journals INTEGER NOT NULL DEFAULT 1,
                journals_json TEXT NOT NULL DEFAULT '[]',
                interval_label TEXT NOT NULL DEFAULT '1 mes',
                pap_only INTEGER NOT NULL DEFAULT 0,
                max_analyze INTEGER NOT NULL DEFAULT 5
            )
            """
        )
        count = conn.execute("SELECT COUNT(*) FROM presets").fetchone()[0]
        if count == 0:
            for preset in DEFAULT_PRESETS:
                conn.execute(
                    """
                    INSERT INTO presets (
                        name, theme, all_journals, journals_json, interval_label, pap_only, max_analyze
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        preset["name"],
                        preset["theme"],
                        1 if preset["all_journals"] else 0,
                        json.dumps(preset["journals"], ensure_ascii=False),
                        preset["interval_label"],
                        1 if preset["pap_only"] else 0,
                        int(preset["max_analyze"]),
                    ),
                )
        conn.commit()


def get_cached_analysis(pmid: str, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    """Devuelve el análisis guardado en SQLite para un PMID si coincide con la versión de esquema actual."""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT analysis_json FROM analyses WHERE pmid = ?",
            (str(pmid),),
        ).fetchone()
    if row is None:
        return None
    parsed = json.loads(row[0])
    if parsed.get("schema_version") != ANALYSIS_SCHEMA_VERSION:
        return None
    return parsed


def get_cached_analyses_bulk(
    pmids: list[str],
    db_path: Path = DB_PATH,
) -> dict[str, dict[str, Any]]:
    """Devuelve en una sola consulta SQL todos los análisis cacheados con la versión de esquema actual."""
    clean_pmids = [str(p).strip() for p in pmids if str(p).strip()]
    if not clean_pmids:
        return {}
    init_db(db_path)
    placeholders = ",".join("?" for _ in clean_pmids)
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT pmid, analysis_json FROM analyses WHERE pmid IN ({placeholders})",
            tuple(clean_pmids),
        ).fetchall()
    cached: dict[str, dict[str, Any]] = {}
    for row in rows:
        parsed = json.loads(row[1])
        if parsed.get("schema_version") == ANALYSIS_SCHEMA_VERSION:
            cached[str(row[0])] = parsed
    return cached


def save_analysis(
    article_dict: dict[str, Any],
    analysis_dict: dict[str, Any],
    db_path: Path = DB_PATH,
) -> None:
    """Guarda o actualiza el análisis de un artículo en SQLite marcando la versión del esquema."""
    now = datetime.now(timezone.utc).isoformat()
    payload = dict(analysis_dict)
    payload["schema_version"] = ANALYSIS_SCHEMA_VERSION
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO analyses (
                pmid, doi, journal, pub_date, title, first_author, analysis_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(article_dict.get("pmid", "")),
                article_dict.get("doi", ""),
                article_dict.get("revista", ""),
                article_dict.get("fecha", ""),
                article_dict.get("titulo", ""),
                article_dict.get("primer_autor", ""),
                json.dumps(payload, ensure_ascii=False),
                now,
            ),
        )
        conn.commit()


def toggle_favorite(pmid: str, db_path: Path = DB_PATH) -> bool:
    """Alterna el estado de favorito de un PMID. Devuelve True si queda marcado."""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM favorites WHERE pmid = ?",
            (pmid,),
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM favorites WHERE pmid = ?", (pmid,))
            conn.commit()
            return False
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO favorites (pmid, saved_at) VALUES (?, ?)",
            (pmid, now),
        )
        conn.commit()
        return True


def is_favorite(pmid: str, db_path: Path = DB_PATH) -> bool:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM favorites WHERE pmid = ?",
            (pmid,),
        ).fetchone()
    return row is not None


def get_favorites(db_path: Path = DB_PATH) -> list[str]:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT pmid FROM favorites ORDER BY saved_at DESC"
        ).fetchall()
    return [r[0] for r in rows]


def get_favorite_articles(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    """Devuelve los artículos favoritos junto con sus metadatos y análisis guardado."""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
                a.pmid,
                a.doi,
                a.journal,
                a.pub_date,
                a.title,
                a.first_author,
                a.analysis_json,
                f.saved_at
            FROM favorites f
            INNER JOIN analyses a ON f.pmid = a.pmid
            ORDER BY f.saved_at DESC
            """
        ).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        pmid = row["pmid"]
        results.append(
            {
                "pmid": pmid,
                "doi": row["doi"] or "",
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "revista": row["journal"] or "",
                "fecha": row["pub_date"] or "",
                "titulo": row["title"] or "",
                "primer_autor": row["first_author"] or "",
                "saved_at": row["saved_at"],
                "analysis": json.loads(row["analysis_json"]),
            }
        )
    return results


def get_presets(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    """Devuelve todos los accesos rápidos guardados en SQLite."""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT id, name, theme, all_journals, journals_json, interval_label, pap_only, max_analyze
            FROM presets
            ORDER BY id ASC
            """
        ).fetchall()

    presets: list[dict[str, Any]] = []
    for row in rows:
        presets.append(
            {
                "id": int(row["id"]),
                "name": row["name"],
                "theme": row["theme"],
                "all_journals": bool(row["all_journals"]),
                "journals": json.loads(row["journals_json"] or "[]"),
                "interval_label": row["interval_label"],
                "pap_only": bool(row["pap_only"]),
                "max_analyze": int(row["max_analyze"]),
            }
        )
    return presets


def create_preset(
    name: str,
    theme: str,
    all_journals: bool,
    journals: list[str],
    interval_label: str,
    pap_only: bool,
    max_analyze: int,
    db_path: Path = DB_PATH,
) -> int:
    """Crea un nuevo acceso rápido en SQLite y devuelve su id."""
    init_db(db_path)
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("El nombre del acceso rápido no puede estar vacío.")
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO presets (
                name, theme, all_journals, journals_json, interval_label, pap_only, max_analyze
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_name,
                theme,
                1 if all_journals else 0,
                json.dumps([] if all_journals else list(journals), ensure_ascii=False),
                interval_label,
                1 if pap_only else 0,
                int(max_analyze),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def update_preset(
    preset_id: int,
    name: str,
    theme: str,
    all_journals: bool,
    journals: list[str],
    interval_label: str,
    pap_only: bool,
    max_analyze: int,
    db_path: Path = DB_PATH,
) -> None:
    """Actualiza un acceso rápido existente en SQLite."""
    init_db(db_path)
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("El nombre del acceso rápido no puede estar vacío.")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            UPDATE presets
            SET name = ?,
                theme = ?,
                all_journals = ?,
                journals_json = ?,
                interval_label = ?,
                pap_only = ?,
                max_analyze = ?
            WHERE id = ?
            """,
            (
                clean_name,
                theme,
                1 if all_journals else 0,
                json.dumps([] if all_journals else list(journals), ensure_ascii=False),
                interval_label,
                1 if pap_only else 0,
                int(max_analyze),
                int(preset_id),
            ),
        )
        conn.commit()


def delete_preset(preset_id: int, db_path: Path = DB_PATH) -> None:
    """Elimina un acceso rápido por id."""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM presets WHERE id = ?", (int(preset_id),))
        conn.commit()


def _get_genai_client(
    api_key: str | None = None,
    timeout_ms: int = 25_000,
) -> genai.Client:
    resolved_key = (api_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not resolved_key:
        raise RuntimeError(
            "No se encontró una API Key de Gemini. Introdúcela en «Configuración de API» o configúrala en .env."
        )
    try:
        http_options = types.HttpOptions(
            timeout=timeout_ms,
            retry_options=types.HttpRetryOptions(attempts=1),
        )
    except Exception:
        http_options = types.HttpOptions(timeout=timeout_ms)
    return genai.Client(api_key=resolved_key, http_options=http_options)


def _is_retryable_server_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    msg_upper = str(exc).upper()
    return (
        code in (500, 503, 504)
        or "503" in msg_upper
        or "500" in msg_upper
        or "UNAVAILABLE" in msg_upper
        or "OVERLOADED" in msg_upper
    )


def _is_rate_limit_429(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    msg_lower = str(exc).lower()
    return code == 429 or "429" in msg_lower or "resource_exhausted" in msg_lower


def _is_zero_quota_429(exc: Exception) -> bool:
    msg_lower = str(exc).lower()
    return _is_rate_limit_429(exc) and ("limit: 0" in msg_lower or "limit:0" in msg_lower)


def _build_fallback_candidates(
    primary_model: str,
    available_models: list[str] | None = None,
    api_key: str | None = None,
    max_fallbacks: int = 2,
) -> list[str]:
    """
    Construye [primary_model] + hasta max_fallbacks modelos de respaldo
    priorizando modelos Flash/Lite/Hydrogen disponibles en la cuenta del usuario.
    """
    candidates: list[str] = [primary_model]
    seen: set[str] = {primary_model}

    pool = list(available_models) if available_models else []
    if not pool:
        try:
            pool = list_available_models(api_key or os.getenv("GEMINI_API_KEY", ""))
        except Exception:
            pool = list(PREFERRED_FREE_TIER_MODELS)

    pool_set = set(pool)

    # 1. Priorizar modelos de PREFERRED_FREE_TIER_MODELS presentes en la lista del usuario
    ordered_backups: list[str] = [
        m for m in PREFERRED_FREE_TIER_MODELS if m in pool_set and m not in seen
    ]
    # 2. Luego otros modelos Flash/Lite/Hydrogen de la lista del usuario
    for m in pool:
        ml = m.lower()
        if m not in seen and m not in ordered_backups:
            if any(tok in ml for tok in ("flash", "lite", "hydrogen")):
                ordered_backups.append(m)
    # 3. Como último recurso, otros modelos disponibles
    for m in pool:
        if m not in seen and m not in ordered_backups:
            ordered_backups.append(m)

    for backup in ordered_backups[:max_fallbacks]:
        candidates.append(backup)
        seen.add(backup)

    return candidates


def _generate_structured_with_fallback(
    prompt: str,
    system_instruction: str,
    schema: type[BaseModel],
    api_key: str | None = None,
    model_name: str | None = None,
    available_models: list[str] | None = None,
    temperature: float = 0.2,
    retry_delays: tuple[float, ...] = (1.5,),
    max_fallbacks: int = 2,
    timeout_ms: int = 35_000,
    max_output_tokens: int | None = None,
) -> tuple[BaseModel, str]:
    """
    Llama a Gemini con salida estructurada aplicando:
    - Sin reintentos ocultos lentos del SDK (HttpRetryOptions(attempts=1)).
    - Hasta 1 reintento breve (1.5s) ante errores temporales 503/500/overloaded.
    - Cambio inmediato a hasta 2 modelos de respaldo ante cualquier 429 o 503 persistente.
    Devuelve (modelo_pydantic_validado, model_used).
    """
    client = _get_genai_client(api_key=api_key, timeout_ms=timeout_ms)
    resolved_model = (model_name or "").strip() or DEFAULT_MODEL
    config_kwargs: dict[str, Any] = {
        "system_instruction": system_instruction,
        "response_mime_type": "application/json",
        "response_schema": schema,
        "temperature": temperature,
    }
    if max_output_tokens is not None:
        config_kwargs["max_output_tokens"] = max_output_tokens
    config = types.GenerateContentConfig(**config_kwargs)

    candidate_models = _build_fallback_candidates(
        primary_model=resolved_model,
        available_models=available_models,
        api_key=api_key,
        max_fallbacks=max_fallbacks,
    )

    last_error: Exception | None = None

    for idx, candidate in enumerate(candidate_models):
        has_next_model = idx + 1 < len(candidate_models)
        total_attempts = 1 + len(retry_delays)

        for attempt in range(total_attempts):
            try:
                response = client.models.generate_content(
                    model=candidate,
                    contents=prompt,
                    config=config,
                )
                if response.parsed is not None and isinstance(response.parsed, schema):
                    return response.parsed, candidate
                return schema.model_validate_json(response.text), candidate
            except Exception as exc:
                last_error = exc
                if _is_rate_limit_429(exc):
                    # Límite de cuota (RPM o limit: 0) en este modelo: saltar de inmediato al respaldo
                    if has_next_model:
                        break
                    raise
                if _is_retryable_server_error(exc):
                    if attempt < len(retry_delays):
                        time.sleep(retry_delays[attempt])
                        continue
                    if has_next_model:
                        break
                    raise
                # Otros errores (ej. 401/403): fallar sin bucle inútil
                raise

    raise last_error or RuntimeError("No se pudo obtener respuesta de Gemini.")


def _generate_structured(
    prompt: str,
    system_instruction: str,
    schema: type[BaseModel],
    api_key: str | None = None,
    model_name: str | None = None,
    available_models: list[str] | None = None,
    temperature: float = 0.2,
) -> BaseModel:
    parsed, _ = _generate_structured_with_fallback(
        prompt=prompt,
        system_instruction=system_instruction,
        schema=schema,
        api_key=api_key,
        model_name=model_name,
        available_models=available_models,
        temperature=temperature,
    )
    return parsed


def _extract_compact_abstract(abstract: str, max_chars: int = 700) -> str:
    """
    Extrae preferentemente las secciones de resultados/conclusiones si existen;
    en caso contrario, devuelve los primeros ~max_chars caracteres.
    """
    text = (abstract or "").strip()
    if not text:
        return ""

    selected_lines: list[str] = []
    for line in text.splitlines():
        if re.match(
            r"^\s*(?:RESULTS?|FINDINGS?|CONCLUSIONS?|CLINICAL RELEVANCE|RESULTADOS?|CONCLUSIONES?)\s*:",
            line,
            re.IGNORECASE,
        ):
            selected_lines.append(line.strip())

    if selected_lines:
        compact = " ".join(selected_lines)
    else:
        compact = " ".join(text.split())

    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 1].rstrip() + "…"


def _pool_stats(candidates: list[dict[str, Any]]) -> dict[str, int]:
    stats = {"sr_ma": 0, "eca": 0, "cohort": 0, "other": 0}
    for art in candidates:
        rank = art.get("priority_rank", 3)
        if rank == 0:
            stats["sr_ma"] += 1
        elif rank == 1:
            stats["eca"] += 1
        elif rank == 2:
            stats["cohort"] += 1
        else:
            stats["other"] += 1
    return stats


def _balanced_interleaved_select(
    candidates: list[dict[str, Any]],
    max_analyze: int,
    exclude_pmids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Reparto equilibrado automático intercalando rangos (0, 1, 0, 1...) y rellenando
    luego con 2, 3 y 4 para evitar el corte ciego 0 > 1.
    """
    excluded = set(exclude_pmids or set())
    buckets: dict[int, list[dict[str, Any]]] = {0: [], 1: [], 2: [], 3: [], 4: []}

    for art in candidates:
        pmid = str(art.get("pmid", ""))
        if not pmid or pmid in excluded:
            continue
        rank = art.get("priority_rank", 3)
        if rank not in buckets:
            rank = 3
        buckets[rank].append(art)

    chosen: list[dict[str, Any]] = []
    idx_0 = 0
    idx_1 = 0
    turn = 0

    # Intercalar rango 0 (SR/MA) y rango 1 (ECA)
    while len(chosen) < max_analyze and (
        idx_0 < len(buckets[0]) or idx_1 < len(buckets[1])
    ):
        if turn % 2 == 0:
            if idx_0 < len(buckets[0]):
                chosen.append(buckets[0][idx_0])
                idx_0 += 1
            elif idx_1 < len(buckets[1]):
                chosen.append(buckets[1][idx_1])
                idx_1 += 1
        else:
            if idx_1 < len(buckets[1]):
                chosen.append(buckets[1][idx_1])
                idx_1 += 1
            elif idx_0 < len(buckets[0]):
                chosen.append(buckets[0][idx_0])
                idx_0 += 1
        turn += 1

    # Completar con rangos 2, 3 y 4 si aún faltan huecos
    for rank in (2, 3, 4):
        for art in buckets[rank]:
            if len(chosen) >= max_analyze:
                break
            chosen.append(art)
        if len(chosen) >= max_analyze:
            break

    return chosen


def curate_top_articles(
    candidates: list[dict[str, Any]],
    max_analyze: int,
    api_key: str | None = None,
    model_name: str | None = None,
    available_models: list[str] | None = None,
) -> dict[str, Any]:
    """
    Triaje editorial en 1 sola llamada batch a Gemini sobre la bolsa equilibrada.
    Devuelve:
      - selected: lista de artículos elegidos (con 'motivo_seleccion' y 'puntuacion_editorial')
      - used_fallback: True si se aplicó el reparto equilibrado automático
      - fallback_reason: explicación limpia si se usó fallback
      - pool_stats: conteo por categorías en la bolsa de candidatos
      - model_used: modelo real que completó el triaje (o '' si no se llamó a la API)
    """
    stats = _pool_stats(candidates)
    requested_model = (model_name or "").strip() or DEFAULT_MODEL

    if len(candidates) <= max_analyze:
        selected = [dict(c) for c in candidates]
        return {
            "selected": selected,
            "used_fallback": False,
            "fallback_reason": "",
            "pool_stats": stats,
            "model_used": "",
        }

    by_pmid: dict[str, dict[str, Any]] = {
        str(c["pmid"]): c for c in candidates if c.get("pmid")
    }

    lines: list[str] = [
        f"Selecciona exactamente {max_analyze} artículos de los siguientes {len(candidates)} candidatos:\n"
    ]
    for c in candidates:
        pmid = str(c["pmid"])
        cat = c.get("categoria_pubmed") or ", ".join(c.get("tipo_publicacion", []))
        excerpt = _extract_compact_abstract(c.get("abstract", ""), max_chars=700)
        lines.append(
            f"- PMID: {pmid}\n"
            f"  Revista: {c.get('revista', '')} | Fecha: {c.get('fecha', '')} | Categoría: {cat}\n"
            f"  Título: {c.get('titulo', '')}\n"
            f"  Extracto: {excerpt}\n"
        )
    prompt = "\n".join(lines)

    try:
        triage_model, model_used = _generate_structured_with_fallback(
            prompt=prompt,
            system_instruction=TRIAGE_SYSTEM_INSTRUCTION,
            schema=EditorialTriageResponse,
            api_key=api_key,
            model_name=requested_model,
            available_models=available_models,
            temperature=0.2,
        )
        assert isinstance(triage_model, EditorialTriageResponse)

        selected: list[dict[str, Any]] = []
        seen_pmids: set[str] = set()

        for item in triage_model.selecciones:
            pmid = str(item.pmid).strip()
            if pmid in by_pmid and pmid not in seen_pmids:
                seen_pmids.add(pmid)
                enriched = dict(by_pmid[pmid])
                enriched["motivo_seleccion"] = item.motivo_seleccion.strip()
                enriched["puntuacion_editorial"] = int(item.puntuacion_editorial)
                selected.append(enriched)
            if len(selected) >= max_analyze:
                break

        # Si Gemini devolvió menos PMIDs válidos de los pedidos, completar con reparto equilibrado
        if len(selected) < max_analyze:
            needed = max_analyze - len(selected)
            filler = _balanced_interleaved_select(
                candidates, needed, exclude_pmids=seen_pmids
            )
            for art in filler:
                enriched = dict(art)
                enriched["motivo_seleccion"] = (
                    "Completado por equilibrio metodológico entre SR/MA y ECA."
                )
                selected.append(enriched)

        return {
            "selected": selected,
            "used_fallback": False,
            "fallback_reason": "",
            "pool_stats": stats,
            "model_used": model_used,
        }
    except Exception as exc:
        fallback_selected = [
            dict(art)
            for art in _balanced_interleaved_select(candidates, max_analyze)
        ]
        return {
            "selected": fallback_selected,
            "used_fallback": True,
            "fallback_reason": format_api_error(exc),
            "pool_stats": stats,
            "model_used": "",
        }


def _build_article_prompt(article_dict: dict[str, Any]) -> str:
    pub_types = article_dict.get("tipo_publicacion", [])
    if isinstance(pub_types, list):
        pub_types_str = ", ".join(pub_types)
    else:
        pub_types_str = str(pub_types)

    return (
        f"Revista: {article_dict.get('revista', '')}\n"
        f"Fecha: {article_dict.get('fecha', '')}\n"
        f"Primer autor: {article_dict.get('primer_autor', '')}\n"
        f"Tipo de publicación (PubMed): {pub_types_str}\n"
        f"Título: {article_dict.get('titulo', '')}\n\n"
        f"Abstract:\n{article_dict.get('abstract', '')}"
    )


def analyze_article(
    article_dict: dict[str, Any],
    api_key: str | None = None,
    db_path: Path = DB_PATH,
    model_name: str | None = None,
    model: str | None = None,
    available_models: list[str] | None = None,
) -> dict[str, Any]:
    """
    Analiza un artículo con Gemini (salida estructurada JSON) usando caché local en SQLite.
    Si el PMID ya existe en radar.db, devuelve el análisis guardado sin llamar a la API.
    Incluye 'model_used' con el modelo real que completó la petición.
    """
    init_db(db_path)

    pmid = str(article_dict.get("pmid", "")).strip()
    if not pmid:
        raise ValueError("El diccionario del artículo debe incluir un 'pmid' válido.")

    cached = get_cached_analysis(pmid, db_path=db_path)
    if cached is not None:
        return cached

    chosen_model = (model_name or model or "").strip() or DEFAULT_MODEL
    prompt = _build_article_prompt(article_dict)
    analysis_model, model_used = _generate_structured_with_fallback(
        prompt=prompt,
        system_instruction=SYSTEM_INSTRUCTION,
        schema=ArticleAnalysis,
        api_key=api_key,
        model_name=chosen_model,
        available_models=available_models,
        temperature=0.2,
    )

    analysis_dict = analysis_model.model_dump()
    analysis_dict["model_used"] = model_used
    save_analysis(article_dict, analysis_dict, db_path=db_path)
    return analysis_dict


def _build_batch_prompt(articles: list[dict[str, Any]]) -> str:
    blocks: list[str] = [
        f"Analiza los siguientes {len(articles)} artículos y devuelve exactamente un objeto en `analisis` por cada PMID:\n"
    ]
    for idx, art in enumerate(articles, start=1):
        blocks.append(
            f"=== ARTÍCULO {idx} ===\n"
            f"PMID: {art.get('pmid', '')}\n"
            f"{_build_article_prompt(art)}\n"
        )
    return "\n".join(blocks)


def analyze_articles_batch(
    articles: list[dict[str, Any]],
    api_key: str | None = None,
    db_path: Path = DB_PATH,
    model_name: str | None = None,
    available_models: list[str] | None = None,
    chunk_size: int = 3,
) -> dict[str, dict[str, Any]]:
    """
    Analiza varios artículos en lotes pequeños (chunk_size=3 por defecto para mantener
    máxima profundidad clínica sin truncamiento), aprovechando primero la caché SQLite v2.
    Devuelve un diccionario {pmid: analysis_dict}.
    """
    init_db(db_path)
    valid_articles = [a for a in articles if str(a.get("pmid", "")).strip()]
    if not valid_articles:
        return {}

    pmids = [str(a["pmid"]).strip() for a in valid_articles]
    results: dict[str, dict[str, Any]] = get_cached_analyses_bulk(pmids, db_path=db_path)

    # Deduplicar artículos pendientes de analizar preservando el orden
    missing: list[dict[str, Any]] = []
    seen_missing: set[str] = set()
    for art in valid_articles:
        pmid = str(art["pmid"]).strip()
        if pmid not in results and pmid not in seen_missing:
            seen_missing.add(pmid)
            missing.append(art)

    if not missing:
        return results

    if len(missing) == 1:
        art = missing[0]
        pmid = str(art["pmid"]).strip()
        results[pmid] = analyze_article(
            art,
            api_key=api_key,
            db_path=db_path,
            model_name=model_name,
            available_models=available_models,
        )
        return results

    chosen_model = (model_name or "").strip() or DEFAULT_MODEL
    step = max(1, int(chunk_size))

    for start in range(0, len(missing), step):
        chunk = missing[start : start + step]
        chunk_by_pmid = {str(a["pmid"]).strip(): a for a in chunk}
        prompt = _build_batch_prompt(chunk)

        batch_model, model_used = _generate_structured_with_fallback(
            prompt=prompt,
            system_instruction=BATCH_SYSTEM_INSTRUCTION,
            schema=BatchArticleAnalysisResponse,
            api_key=api_key,
            model_name=chosen_model,
            available_models=available_models,
            temperature=0.2,
            timeout_ms=55_000,
            max_output_tokens=8192,
        )
        assert isinstance(batch_model, BatchArticleAnalysisResponse)

        for item in batch_model.analisis:
            pmid = str(item.pmid).strip()
            if pmid not in chunk_by_pmid or pmid in results:
                continue
            item_dict = item.model_dump(exclude={"pmid"})
            item_dict["model_used"] = model_used
            save_analysis(chunk_by_pmid[pmid], item_dict, db_path=db_path)
            results[pmid] = item_dict

        # Fallback puntual solo si algún PMID no vino en la respuesta batch
        for pmid, art in chunk_by_pmid.items():
            if pmid not in results:
                results[pmid] = analyze_article(
                    art,
                    api_key=api_key,
                    db_path=db_path,
                    model_name=model_used,
                    available_models=available_models,
                )

    return results


def generate_outreach_draft(
    article_dict: dict[str, Any],
    analysis_dict: dict[str, Any],
    api_key: str | None = None,
    model_name: str | None = None,
    model: str | None = None,
    available_models: list[str] | None = None,
) -> dict[str, str]:
    """
    Genera bajo demanda un borrador riguroso para LinkedIn y un guion corto de 45 segundos.
    """
    chosen_model = (model_name or model or "").strip() or DEFAULT_MODEL
    intervencion_line = (
        f"- Intervención y seguimiento: {analysis_dict.get('intervencion_y_seguimiento', '')}\n"
        if analysis_dict.get("intervencion_y_seguimiento")
        else ""
    )
    aplicacion_line = (
        f"- Aplicación práctica (take-home): {analysis_dict.get('aplicacion_practica', '')}\n"
        if analysis_dict.get("aplicacion_practica")
        else ""
    )
    prompt = (
        f"DATOS DEL ARTÍCULO:\n"
        f"- Revista: {article_dict.get('revista', '')}\n"
        f"- Fecha: {article_dict.get('fecha', '')}\n"
        f"- Primer autor: {article_dict.get('primer_autor', '')}\n"
        f"- Título original: {article_dict.get('titulo', '')}\n"
        f"- DOI: {article_dict.get('doi', '') or 'No disponible'}\n"
        f"- Enlace PubMed: {article_dict.get('url', '')}\n\n"
        f"ANÁLISIS CRÍTICO PREVIO:\n"
        f"- Titular clínico: {analysis_dict.get('titular_clinico', '')}\n"
        f"- Tipo de estudio: {analysis_dict.get('tipo_estudio', '')}\n"
        f"- Diseño y muestra: {analysis_dict.get('diseno_y_muestra', '')}\n"
        f"{intervencion_line}"
        f"- Resumen detallado: {analysis_dict.get('resumen_detallado', '')}\n"
        f"- Limitaciones y conclusión: {analysis_dict.get('limitaciones_y_conclusion', '')}\n"
        f"{aplicacion_line}\n"
        f"ABSTRACT ORIGINAL:\n{article_dict.get('abstract', 'No proporcionado (básate solo en el análisis previo).')}"
    )

    draft_model, model_used = _generate_structured_with_fallback(
        prompt=prompt,
        system_instruction=OUTREACH_SYSTEM_INSTRUCTION,
        schema=OutreachDraft,
        api_key=api_key,
        model_name=chosen_model,
        available_models=available_models,
        temperature=0.4,
    )
    result = draft_model.model_dump()
    result["model_used"] = model_used
    return result


if __name__ == "__main__":
    from pubmed_client import PubMedClient, build_balanced_pool

    init_db()
    pubmed = PubMedClient()

    print("Descargando artículos de 'Hombro y Codo' (últimos 30 días)...")
    articles = pubmed.fetch_articles(
        journals=None,
        theme="Hombro y Codo",
        days=30,
    )
    pool = build_balanced_pool(articles, max_analyze=2)
    triage = curate_top_articles(pool, max_analyze=2)
    print(f"Triaje editorial (fallback={triage['used_fallback']}): {triage['pool_stats']}")

    for idx, art in enumerate(triage["selected"], start=1):
        print("\n" + "=" * 80)
        print(f"ARTÍCULO {idx} | PMID: {art['pmid']} | {art['revista']} ({art['fecha']})")
        print(f"Motivo selección: {art.get('motivo_seleccion', 'N/A')}")
        result = analyze_article(art)
        print(f"Titular clínico: {result['titular_clinico']}")
        print(f"Tipo: {result['tipo_estudio']} | {result['diseno_y_muestra']}")
