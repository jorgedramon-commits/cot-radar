from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = BASE_DIR / "radar.db"
DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
FALLBACK_MODELS = ["gemini-4-hydrogen", "gemini-4-neon"]

SYSTEM_INSTRUCTION = """Eres un cirujano ortopédico y traumatólogo (COT) senior y revisor científico experto en medicina basada en la evidencia.
Tu tarea es realizar un análisis crítico conciso, riguroso y clínicamente útil en español de un artículo científico a partir de sus metadatos y abstract de PubMed.

Reglas estrictas:
1. Extrae datos y cifras EXCLUSIVAMENTE del abstract proporcionado. Nunca inventes porcentajes, valores p, tamaños muestrales ni resultados que no aparezcan explícitamente.
2. Si el diseño o el tamaño muestral no figuran en el abstract, escribe literalmente "No especificado en abstract".
3. Mantén un tono técnico, directo y orientado a la práctica clínica en Traumatología y Cirugía Ortopédica.
4. Responde únicamente ajustándote al esquema JSON solicitado."""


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


class ArticleAnalysis(BaseModel):
    titular_clinico: str = Field(
        ...,
        description="Titular clínico directo en español (1 sola línea).",
    )
    diseno_y_muestra: str = Field(
        ...,
        description=(
            "Diseño del estudio y tamaño muestral exacto (ej. 'ECA, n=120' o "
            "'Revisión sistemática, 14 estudios'). Si no consta en el abstract, "
            "indicar 'No especificado en abstract'."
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
        description="Categoría breve del tipo de estudio.",
    )
    resumen_detallado: str = Field(
        ...,
        description=(
            "Objetivo y resultados estadísticos clave extraídos estrictamente "
            "del abstract, sin inventar cifras."
        ),
    )
    limitaciones_y_conclusion: str = Field(
        ...,
        description=(
            "Análisis crítico breve con la principal limitación metodológica "
            "y una conclusión clínica clara."
        ),
    )
    resumen_corto: str = Field(
        ...,
        description=(
            "2-3 frases (objetivo/diseño + resultado principal) para el modo "
            "'Otros artículos' o 'Tráilers PAP'."
        ),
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
    """Devuelve el análisis guardado en SQLite para un PMID, o None si no existe."""
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT analysis_json FROM analyses WHERE pmid = ?",
            (pmid,),
        ).fetchone()
    if row is None:
        return None
    return json.loads(row[0])


def save_analysis(
    article_dict: dict[str, Any],
    analysis_dict: dict[str, Any],
    db_path: Path = DB_PATH,
) -> None:
    """Guarda o actualiza el análisis de un artículo en SQLite."""
    now = datetime.now(timezone.utc).isoformat()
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
                json.dumps(analysis_dict, ensure_ascii=False),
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


def _get_genai_client(api_key: str | None = None) -> genai.Client:
    resolved_key = (api_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not resolved_key:
        raise RuntimeError(
            "No se encontró una API Key de Gemini. Introdúcela en la barra lateral o configúrala en .env."
        )
    return genai.Client(api_key=resolved_key)


def _generate_structured(
    prompt: str,
    system_instruction: str,
    schema: type[BaseModel],
    api_key: str | None = None,
    model: str = DEFAULT_MODEL,
    temperature: float = 0.2,
) -> BaseModel:
    client = _get_genai_client(api_key=api_key)
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        response_mime_type="application/json",
        response_schema=schema,
        temperature=temperature,
    )

    candidate_models = [model] + [m for m in FALLBACK_MODELS if m != model]
    response = None
    last_error: Exception | None = None

    for candidate in candidate_models:
        try:
            response = client.models.generate_content(
                model=candidate,
                contents=prompt,
                config=config,
            )
            break
        except genai_errors.APIError as exc:
            last_error = exc
            if getattr(exc, "code", None) not in (429, 500, 503, 504):
                raise

    if response is None:
        raise last_error or RuntimeError("No se pudo obtener respuesta de Gemini.")

    if response.parsed is not None and isinstance(response.parsed, schema):
        return response.parsed
    return schema.model_validate_json(response.text)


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
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """
    Analiza un artículo con Gemini (salida estructurada JSON) usando caché local en SQLite.
    Si el PMID ya existe en radar.db, devuelve el análisis guardado sin llamar a la API.
    """
    init_db(db_path)

    pmid = str(article_dict.get("pmid", "")).strip()
    if not pmid:
        raise ValueError("El diccionario del artículo debe incluir un 'pmid' válido.")

    cached = get_cached_analysis(pmid, db_path=db_path)
    if cached is not None:
        return cached

    prompt = _build_article_prompt(article_dict)
    analysis_model = _generate_structured(
        prompt=prompt,
        system_instruction=SYSTEM_INSTRUCTION,
        schema=ArticleAnalysis,
        api_key=api_key,
        model=model,
        temperature=0.2,
    )

    analysis_dict = analysis_model.model_dump()
    save_analysis(article_dict, analysis_dict, db_path=db_path)
    return analysis_dict


def generate_outreach_draft(
    article_dict: dict[str, Any],
    analysis_dict: dict[str, Any],
    api_key: str | None = None,
    model: str = DEFAULT_MODEL,
) -> dict[str, str]:
    """
    Genera bajo demanda un borrador riguroso para LinkedIn y un guion corto de 45 segundos.
    """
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
        f"- Resumen detallado: {analysis_dict.get('resumen_detallado', '')}\n"
        f"- Limitaciones y conclusión: {analysis_dict.get('limitaciones_y_conclusion', '')}\n\n"
        f"ABSTRACT ORIGINAL:\n{article_dict.get('abstract', 'No proporcionado (básate solo en el análisis previo).')}"
    )

    draft_model = _generate_structured(
        prompt=prompt,
        system_instruction=OUTREACH_SYSTEM_INSTRUCTION,
        schema=OutreachDraft,
        api_key=api_key,
        model=model,
        temperature=0.4,
    )
    return draft_model.model_dump()


if __name__ == "__main__":
    from pubmed_client import PubMedClient

    init_db()
    pubmed = PubMedClient()

    print("Descargando los 2 primeros artículos de 'Hombro y Codo' (últimos 30 días)...")
    articles = pubmed.fetch_articles(
        journals=None,
        theme="Hombro y Codo",
        days=30,
    )[:2]

    if not articles:
        print("No se encontraron artículos.")
    else:
        for idx, art in enumerate(articles, start=1):
            print("\n" + "=" * 80)
            print(f"ARTÍCULO {idx} | PMID: {art['pmid']} | {art['revista']} ({art['fecha']})")
            print(f"Título original: {art['titulo']}")
            print(f"DOI: {art['doi'] or 'Sin DOI'}")
            print("-" * 80)

            result = analyze_article(art)
            print(f"Titular clínico: {result['titular_clinico']}")
            print(f"Tipo de estudio: {result['tipo_estudio']}")
            print(f"Diseño y muestra: {result['diseno_y_muestra']}")
            print(f"Resumen detallado:\n  {result['resumen_detallado']}")
            print(f"Limitaciones y conclusión:\n  {result['limitaciones_y_conclusion']}")
            print(f"Resumen corto:\n  {result['resumen_corto']}")
