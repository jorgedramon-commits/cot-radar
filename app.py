from __future__ import annotations

import hashlib
import importlib
import json
import os
import time
from pathlib import Path
from typing import Any

import streamlit as st
import yaml
from dotenv import load_dotenv
from streamlit_local_storage import LocalStorage

import analyzer as _analyzer_mod
import pubmed_client as _pubmed_client_mod

if (
    not hasattr(_analyzer_mod, "PREFERRED_FREE_TIER_MODELS")
    or not hasattr(_analyzer_mod, "curate_top_articles")
    or not hasattr(_analyzer_mod, "_generate_structured_with_fallback")
):
    importlib.reload(_analyzer_mod)
if not hasattr(_pubmed_client_mod, "build_balanced_pool"):
    importlib.reload(_pubmed_client_mod)

from analyzer import (
    PREFERRED_FREE_TIER_MODELS,
    analyze_article,
    create_preset,
    curate_top_articles,
    delete_preset,
    format_api_error,
    generate_outreach_draft,
    get_cached_analysis,
    get_presets,
    init_db,
    list_available_models,
    select_default_model,
    update_preset,
)
from pubmed_client import PubMedClient, build_balanced_pool

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
init_db()

LS_API_KEY = "cot_radar_api_key"
LS_FAVORITES_KEY = "cot_radar_favorites"
LS_MODEL_KEY = "cot_radar_model"

st.set_page_config(
    page_title="Radar COT",
    page_icon="logo.png",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <link rel="apple-touch-icon" href="logo.png">
    <link rel="icon" type="image/png" href="logo.png">
    """,
    unsafe_allow_html=True,
)

INK_AND_PAPER_CSS = """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Merriweather:ital,wght@0,400;0,700;1,400&display=swap');

    /* Tipografía base: Inter para UI y lectura, Merriweather para titulares */
    html, body, [class*="css"], .stApp, p, li, label, input, textarea, button, select {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif !important;
        color: #18181B;
    }

    .stApp {
        background-color: #FAF8F5;
    }

    h1, h2, h3, .ink-masthead-title, .ink-headline, .ink-other-title {
        font-family: 'Merriweather', Georgia, 'Times New Roman', serif !important;
        color: #18181B;
        letter-spacing: -0.015em;
    }

    /* Ocultar chrome de Streamlit */
    #MainMenu { visibility: hidden; }
    footer { visibility: hidden; }
    [data-testid="stAppDeployButton"],
    .stDeployButton,
    [data-testid="stDecoration"],
    [data-testid="stStatusWidget"] {
        display: none !important;
    }
    header[data-testid="stHeader"] {
        background: transparent !important;
    }

    /* Columna editorial centrada y generosa en aire */
    .block-container {
        max-width: 860px;
        padding-top: 2.25rem;
        padding-bottom: 5rem;
    }

    /* Barra lateral marfil cálido con filete fino */
    section[data-testid="stSidebar"] {
        background-color: #F3EFE9;
        border-right: 1px solid #E5E0D8;
    }
    section[data-testid="stSidebar"] .block-container {
        padding-top: 2rem;
    }
    .sidebar-brand {
        font-family: 'Merriweather', Georgia, serif !important;
        font-size: 1.2rem;
        font-weight: 700;
        color: #18181B;
        margin-bottom: 0.25rem;
    }
    .sidebar-tagline {
        font-size: 0.78rem;
        color: #52525B;
        line-height: 1.5;
        margin-bottom: 0.5rem;
    }
    .sidebar-label {
        font-size: 0.68rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.1em;
        color: #71717A;
        margin: 0.25rem 0 0.7rem 0;
    }
    .sidebar-rule {
        border: none;
        border-top: 1px solid #E5E0D8;
        margin: 1.15rem 0;
    }

    /* Cabecera editorial principal */
    .ink-kicker {
        font-size: 0.7rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.14em;
        color: #8B2635;
        margin-bottom: 0.45rem;
    }
    .ink-masthead-title {
        font-size: 2.15rem;
        font-weight: 700;
        line-height: 1.18;
        color: #18181B;
        margin: 0 0 0.5rem 0;
    }
    .ink-masthead-subtitle {
        font-size: 0.95rem;
        color: #52525B;
        line-height: 1.6;
        margin: 0 0 1.25rem 0;
    }
    .ink-masthead-rule {
        border: none;
        border-top: 1px solid #D6D1C7;
        margin: 0 0 1.4rem 0;
    }

    /* Pestañas minimalistas */
    .stTabs [data-baseweb="tab-list"] {
        gap: 1.75rem;
        border-bottom: 1px solid #E5E0D8;
        margin-bottom: 1.75rem;
    }
    .stTabs [data-baseweb="tab"] {
        font-size: 0.88rem;
        font-weight: 500;
        color: #71717A;
        padding: 0.55rem 0;
        background: transparent !important;
    }
    .stTabs [aria-selected="true"] {
        color: #18181B !important;
        font-weight: 600;
    }
    .stTabs [data-baseweb="tab-highlight"] {
        background-color: #8B2635 !important;
    }

    /* Accesos rápidos sin caja pesada */
    .ink-quick-label {
        font-size: 0.7rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.11em;
        color: #71717A;
        margin: 0.5rem 0 0.85rem 0;
    }

    /* Métrica y contexto de búsqueda */
    .ink-context {
        font-size: 0.78rem;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        color: #71717A;
        margin-bottom: 0.35rem;
    }
    .ink-metric {
        font-size: 0.94rem;
        font-weight: 500;
        color: #18181B;
        padding: 0.65rem 0 1rem 0;
        border-bottom: 2px solid #18181B;
        margin-bottom: 0.5rem;
    }
    .ink-triage-summary {
        font-size: 0.82rem;
        color: #52525B;
        margin: 0.65rem 0 0.25rem 0;
        line-height: 1.5;
    }
    .ink-selection-reason {
        font-size: 0.84rem;
        color: #8B2635;
        background-color: #F6E9EB;
        border-left: 2px solid #8B2635;
        padding: 0.4rem 0.75rem;
        margin: 0 0 1rem 0;
        line-height: 1.45;
    }
    .ink-fallback-note {
        font-size: 0.76rem;
        color: #71717A;
        font-style: italic;
        margin: 0.25rem 0 0.75rem 0;
        line-height: 1.4;
    }

    /* Entrada editorial de cada artículo (sin cajas ni sombras) */
    .ink-article-entry {
        padding: 1.75rem 0 0.4rem 0;
    }
    .ink-meta-line {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 0.5rem;
        font-size: 0.73rem;
        text-transform: uppercase;
        letter-spacing: 0.07em;
        color: #52525B;
        margin-bottom: 0.65rem;
    }
    .ink-meta-sep {
        color: #C7C0B5;
    }
    .ink-badge-burgundy {
        display: inline-block;
        padding: 0.15rem 0.52rem;
        border-radius: 3px;
        font-size: 0.68rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        color: #8B2635;
        background-color: #F6E9EB;
        border: 1px solid #DFC1C6;
    }
    .ink-badge-neutral {
        display: inline-block;
        padding: 0.15rem 0.52rem;
        border-radius: 3px;
        font-size: 0.68rem;
        font-weight: 500;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        color: #52525B;
        background-color: transparent;
        border: 1px solid #D6D1C7;
    }
    .ink-headline {
        font-size: 1.32rem;
        font-weight: 700;
        line-height: 1.38;
        color: #18181B;
        margin: 0 0 0.45rem 0;
    }
    .ink-orig-citation {
        font-size: 0.86rem;
        font-style: italic;
        color: #52525B;
        line-height: 1.5;
        margin-bottom: 1.15rem;
    }
    .ink-section-head {
        font-size: 0.69rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.09em;
        color: #71717A;
        margin-bottom: 0.3rem;
    }
    .ink-prose {
        font-size: 0.96rem;
        line-height: 1.72;
        color: #27272A;
        margin-bottom: 1rem;
    }
    .ink-critique {
        border-left: 2px solid #8B2635;
        padding: 0.15rem 0 0.15rem 1rem;
        margin: 0.35rem 0 1.2rem 0;
    }
    .ink-links {
        font-size: 0.84rem;
        color: #52525B;
        padding-top: 0.4rem;
    }
    .ink-links a {
        color: #8B2635 !important;
        text-decoration: none;
        font-weight: 500;
        border-bottom: 1px solid transparent;
    }
    .ink-links a:hover {
        border-bottom-color: #8B2635;
    }
    .ink-divider {
        border: none;
        border-top: 1px solid #E5E0D8;
        margin: 1.5rem 0 0 0;
    }

    /* Otros artículos */
    .ink-other-section-title {
        font-family: 'Merriweather', Georgia, serif !important;
        font-size: 1.15rem;
        font-weight: 700;
        color: #18181B;
        margin: 2.25rem 0 0.25rem 0;
    }
    .ink-other-row {
        padding: 0.9rem 0 0.2rem 0;
    }
    .ink-other-title {
        font-size: 0.97rem;
        font-weight: 700;
        line-height: 1.45;
        color: #18181B;
        margin-bottom: 0.25rem;
    }
    .ink-other-meta {
        font-size: 0.78rem;
        color: #52525B;
        text-transform: uppercase;
        letter-spacing: 0.04em;
    }
    .ink-other-meta a {
        color: #8B2635 !important;
        text-decoration: none;
        font-weight: 500;
    }
    .ink-other-meta a:hover {
        text-decoration: underline;
    }

    /* Botones sobrios Tinta y Papel */
    .stButton > button {
        border-radius: 4px !important;
        font-weight: 500 !important;
        font-size: 0.84rem !important;
        letter-spacing: 0.01em !important;
        box-shadow: none !important;
        transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease !important;
    }
    .stButton > button[kind="secondary"] {
        background-color: transparent !important;
        border: 1px solid #D6D1C7 !important;
        color: #18181B !important;
    }
    .stButton > button[kind="secondary"]:hover {
        border-color: #8B2635 !important;
        color: #8B2635 !important;
        background-color: #F3EFE9 !important;
    }

    /* Expander discreto sin caja pesada */
    div[data-testid="stExpander"] {
        border: none !important;
        border-top: 1px solid #ECE7DF !important;
        border-radius: 0 !important;
        background-color: transparent !important;
        margin-top: 0.5rem;
    }
    div[data-testid="stExpander"] summary {
        padding-left: 0 !important;
        font-size: 0.84rem !important;
        color: #52525B !important;
    }
    div[data-testid="stExpander"] summary:hover {
        color: #8B2635 !important;
    }
</style>
"""
st.markdown(INK_AND_PAPER_CSS, unsafe_allow_html=True)


@st.cache_data
def _load_config_cached(mtime: float) -> dict[str, Any]:
    with (BASE_DIR / "config.yaml").open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_config() -> dict[str, Any]:
    cfg_path = BASE_DIR / "config.yaml"
    return _load_config_cached(cfg_path.stat().st_mtime)


def is_high_evidence(study_type: str) -> bool:
    st_lower = (study_type or "").lower()
    return (
        "meta" in st_lower
        or "revisión" in st_lower
        or "revision" in st_lower
        or "eca" in st_lower
    )


def _next_ls_key(prefix: str) -> str:
    seq = st.session_state.get("ls_op_seq", 0) + 1
    st.session_state["ls_op_seq"] = seq
    return f"{prefix}_{seq}"


def load_browser_favorites(local_storage: LocalStorage) -> list[dict[str, Any]]:
    raw = local_storage.getItem(LS_FAVORITES_KEY)
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict) and item.get("pmid")]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [
                    item for item in parsed if isinstance(item, dict) and item.get("pmid")
                ]
        except json.JSONDecodeError:
            return []
    return []


def build_favorite_record(
    article: dict[str, Any], analysis: dict[str, Any]
) -> dict[str, Any]:
    pmid = str(article.get("pmid", ""))
    return {
        "pmid": pmid,
        "titulo": article.get("titulo", ""),
        "revista": article.get("revista", ""),
        "fecha": article.get("fecha", ""),
        "primer_autor": article.get("primer_autor", ""),
        "doi": article.get("doi", ""),
        "url": article.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "analysis": {
            "titular_clinico": analysis.get("titular_clinico", ""),
            "tipo_estudio": analysis.get("tipo_estudio", "Otro"),
            "diseno_y_muestra": analysis.get(
                "diseno_y_muestra", "No especificado en abstract"
            ),
            "resumen_detallado": analysis.get("resumen_detallado", ""),
            "limitaciones_y_conclusion": analysis.get("limitaciones_y_conclusion", ""),
            "resumen_corto": analysis.get("resumen_corto", ""),
        },
    }


def toggle_browser_favorite(
    local_storage: LocalStorage,
    article: dict[str, Any],
    analysis: dict[str, Any],
) -> bool:
    pmid = str(article.get("pmid", ""))
    current = load_browser_favorites(local_storage)
    exists = any(str(item.get("pmid")) == pmid for item in current)
    if exists:
        updated = [item for item in current if str(item.get("pmid")) != pmid]
        saved = False
    else:
        updated = [build_favorite_record(article, analysis)] + current
        saved = True
    local_storage.setItem(
        LS_FAVORITES_KEY,
        json.dumps(updated, ensure_ascii=False),
        key=_next_ls_key("ls_set_favs"),
    )
    return saved


def get_effective_api_key(stored_browser_key: str) -> str | None:
    cleaned = (stored_browser_key or "").strip()
    if cleaned:
        return cleaned
    env_key = os.getenv("GEMINI_API_KEY", "").strip()
    return env_key or None


@st.cache_data(ttl=600, show_spinner=False)
def _fetch_models_cached(key_hash: str, _api_key: str) -> list[str]:
    del key_hash
    return list_available_models(_api_key)


def get_available_models(api_key: str | None) -> tuple[list[str], str]:
    """Devuelve (lista_modelos, mensaje_error_opcional) usando caché por hash SHA-256."""
    cleaned = (api_key or "").strip()
    if not cleaned:
        return list(PREFERRED_FREE_TIER_MODELS), ""
    key_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    try:
        models = _fetch_models_cached(key_hash, cleaned)
        return models or list(PREFERRED_FREE_TIER_MODELS), ""
    except Exception as exc:
        return list(PREFERRED_FREE_TIER_MODELS), format_api_error(exc)


def _format_triage_summary(
    selected_count: int,
    pool_count: int,
    pool_stats: dict[str, int],
    used_fallback: bool,
) -> str:
    parts: list[str] = []
    if pool_stats.get("sr_ma", 0):
        parts.append(f"{pool_stats['sr_ma']} SR/MA")
    if pool_stats.get("eca", 0):
        parts.append(f"{pool_stats['eca']} ECA")
    if pool_stats.get("cohort", 0):
        parts.append(f"{pool_stats['cohort']} cohortes/registros")
    if pool_stats.get("other", 0):
        parts.append(f"{pool_stats['other']} otros")

    breakdown = f" ({', '.join(parts)})" if parts else ""
    prefix = "Selección equilibrada automática" if used_fallback else "Triaje editorial"
    return f"{prefix}: {selected_count} elegidos entre {pool_count} candidatos{breakdown}"


def execute_search(
    journals: list[str] | None,
    theme: str,
    days: int,
    interval_label: str,
    pap_only: bool,
    max_analyze: int,
    api_key: str | None,
    model_name: str,
    available_models: list[str] | None = None,
) -> None:
    if not api_key:
        st.error(
            "Introduce tu API Key de Gemini en «Configuración de API» (barra lateral) para analizar los artículos."
        )
        return

    client = PubMedClient()
    with st.spinner("Consultando PubMed y clasificando candidatos..."):
        try:
            articles = client.fetch_articles(
                journals=journals,
                theme=theme,
                days=days,
                pap_only=pap_only,
            )
        except Exception as exc:
            st.error(f"Error al consultar PubMed: {exc}")
            return

    st.session_state["search_executed"] = True
    st.session_state["fetched_articles"] = articles
    st.session_state["analyzed_map"] = {}
    st.session_state["selected_order"] = []
    st.session_state["selection_reasons"] = {}
    st.session_state["triage_summary"] = ""
    st.session_state["triage_fallback_notice"] = ""
    st.session_state["triage_model_notice"] = ""
    st.session_state["article_model_notices"] = {}

    if client.last_esearch_count > client.last_retmax:
        st.session_state["esearch_truncated_warning"] = (
            f"PubMed encontró {client.last_esearch_count} artículos en este periodo; "
            f"se han descargado los {client.last_retmax} más recientes. "
            "Acota el intervalo o las revistas si necesitas cobertura exhaustiva."
        )
    else:
        st.session_state["esearch_truncated_warning"] = ""

    total_journals = len(load_config().get("journals", {}))
    journals_desc = f"{total_journals} revistas" if not journals else ", ".join(journals)
    pap_desc = " · Solo PAP" if pap_only else ""
    st.session_state["last_search_meta"] = (
        f"{theme} · {journals_desc} · Último(s) {interval_label}{pap_desc}"
    )

    if articles:
        pool = build_balanced_pool(articles, max_analyze=max_analyze)
        with st.spinner(
            f"Realizando triaje editorial entre {len(pool)} candidatos con {model_name}..."
        ):
            triage = curate_top_articles(
                pool,
                max_analyze=max_analyze,
                api_key=api_key,
                model_name=model_name,
                available_models=available_models,
            )

        selected_articles = triage["selected"]
        st.session_state["selected_order"] = [
            str(art["pmid"]) for art in selected_articles
        ]
        st.session_state["selection_reasons"] = {
            str(art["pmid"]): art.get("motivo_seleccion", "")
            for art in selected_articles
            if art.get("motivo_seleccion")
        }
        st.session_state["triage_summary"] = _format_triage_summary(
            selected_count=len(selected_articles),
            pool_count=len(pool),
            pool_stats=triage["pool_stats"],
            used_fallback=triage["used_fallback"],
        )
        triage_model_used = triage.get("model_used", "")
        if not triage["used_fallback"] and triage_model_used and triage_model_used != model_name:
            st.session_state["triage_model_notice"] = (
                f"Triaje editorial realizado con {triage_model_used} por saturación temporal de {model_name}."
            )
        if triage["used_fallback"]:
            st.session_state["triage_fallback_notice"] = (
                f"El triaje editorial con IA no pudo completarse ({triage['fallback_reason']}) "
                "Se aplicó un reparto equilibrado automático intercalando SR/MA y ECA."
            )

        progress_bar = st.progress(
            0, text=f"Analizando 0 de {len(selected_articles)} artículos..."
        )
        made_api_call = False
        for i, art in enumerate(selected_articles, start=1):
            pmid = str(art["pmid"])
            was_cached = get_cached_analysis(pmid) is not None
            progress_bar.progress(
                (i - 1) / len(selected_articles),
                text=(
                    f"Recuperando caché {i} de {len(selected_articles)} · {art['revista']}"
                    if was_cached
                    else f"Analizando {i} de {len(selected_articles)} · {art['revista']}"
                ),
            )
            if not was_cached and made_api_call:
                time.sleep(1)
            try:
                analysis = analyze_article(
                    art,
                    api_key=api_key,
                    model_name=model_name,
                    available_models=available_models,
                )
                st.session_state["analyzed_map"][pmid] = analysis
                model_used = analysis.get("model_used", "")
                if not was_cached and model_used and model_used != model_name:
                    st.session_state["article_model_notices"][pmid] = (
                        f"Analizado con {model_used} por saturación temporal de {model_name}."
                    )
                if not was_cached:
                    made_api_call = True
            except Exception as exc:
                st.error(f"PMID {pmid}: {format_api_error(exc)}")
                if not was_cached:
                    made_api_call = True
            progress_bar.progress(
                i / len(selected_articles),
                text=f"Completados {i} de {len(selected_articles)} artículos.",
            )
        progress_bar.empty()


def render_article_entry(
    article: dict[str, Any],
    analysis: dict[str, Any],
    api_key: str | None,
    model_name: str,
    key_prefix: str,
    favorite_pmids: set[str],
    local_storage: LocalStorage,
    selection_reason: str = "",
    model_notice: str = "",
    available_models: list[str] | None = None,
) -> None:
    pmid = str(article["pmid"])
    is_fav = pmid in favorite_pmids
    study_type = analysis.get("tipo_estudio", "Otro")
    design_sample = analysis.get("diseno_y_muestra", "No especificado en abstract")
    badge_cls = "ink-badge-burgundy" if is_high_evidence(study_type) else "ink-badge-neutral"

    revista = article.get("revista", "")
    fecha = article.get("fecha", "") or "Sin fecha"
    author = article.get("primer_autor", "")
    author_suffix = f" — {author} et al." if author else ""

    reason_html = (
        f'<div class="ink-selection-reason"><strong>Criterio editorial:</strong> {selection_reason}</div>'
        if selection_reason
        else ""
    )
    notice_html = (
        f'<div class="ink-fallback-note">{model_notice}</div>'
        if model_notice
        else ""
    )

    # Bloque editorial limpio sin cajas ni sombras
    st.markdown(
        '<div class="ink-article-entry">'
        '<div class="ink-meta-line">'
        f'<span class="{badge_cls}">{study_type}</span>'
        f'<span>{revista}</span>'
        '<span class="ink-meta-sep">·</span>'
        f'<span>{fecha}</span>'
        '<span class="ink-meta-sep">·</span>'
        f'<span>{design_sample}</span>'
        "</div>"
        f'<h2 class="ink-headline">{analysis.get("titular_clinico", "")}</h2>'
        f'<div class="ink-orig-citation">{article.get("titulo", "")}{author_suffix}</div>'
        f"{reason_html}"
        f"{notice_html}"
        '<div class="ink-section-head">Resumen y resultados</div>'
        f'<div class="ink-prose">{analysis.get("resumen_detallado", "")}</div>'
        '<div class="ink-critique">'
        '<div class="ink-section-head">Limitaciones y conclusión clínica</div>'
        f'<div class="ink-prose" style="margin-bottom:0;">{analysis.get("limitaciones_y_conclusion", "")}</div>'
        "</div>"
        "</div>",
        unsafe_allow_html=True,
    )

    # Barra de acciones alineada: enlaces DOI/PubMed + Guardar en favoritos
    doi = (article.get("doi") or "").strip()
    pubmed_url = article.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    links_html: list[str] = []
    if doi:
        links_html.append(
            f'<a href="https://doi.org/{doi}" target="_blank">DOI: {doi} ↗</a>'
        )
    links_html.append(
        f'<a href="{pubmed_url}" target="_blank">PubMed {pmid} ↗</a>'
    )

    col_links, col_fav = st.columns([3.4, 1.35])
    with col_links:
        st.markdown(
            f'<div class="ink-links">{" &nbsp;·&nbsp; ".join(links_html)}</div>',
            unsafe_allow_html=True,
        )
    with col_fav:
        fav_label = "★ En favoritos" if is_fav else "☆ Guardar en favoritos"
        if st.button(
            fav_label,
            key=f"{key_prefix}_fav_{pmid}",
            use_container_width=True,
            type="secondary",
        ):
            added = toggle_browser_favorite(local_storage, article, analysis)
            if added:
                st.toast("Artículo guardado en tus favoritos del navegador.")
            else:
                st.toast("Artículo eliminado de favoritos.")

    # Desplegable discreto de borrador de divulgación (solo bajo demanda)
    with st.expander("Borrador de divulgación"):
        draft_key = f"outreach_{pmid}"
        existing_draft = st.session_state.get(draft_key)

        if existing_draft is None:
            st.caption(
                "Genera bajo demanda un post editorial para LinkedIn y un guion hablado de 45 segundos."
            )
            if st.button(
                "Generar borrador LinkedIn y guion 45s",
                key=f"{key_prefix}_gen_outreach_{pmid}",
                type="secondary",
            ):
                if not api_key:
                    st.error(
                        "Introduce una API Key de Gemini en «Configuración de API»."
                    )
                else:
                    with st.spinner("Redactando borrador de divulgación..."):
                        try:
                            draft = generate_outreach_draft(
                                article,
                                analysis,
                                api_key=api_key,
                                model_name=model_name,
                                available_models=available_models,
                            )
                            st.session_state[draft_key] = draft
                            st.rerun()
                        except Exception as exc:
                            st.error(format_api_error(exc))
        else:
            st.markdown('<div class="ink-section-head">LinkedIn</div>', unsafe_allow_html=True)
            st.text_area(
                "LinkedIn",
                value=existing_draft.get("linkedin_post", ""),
                height=210,
                key=f"{key_prefix}_li_{pmid}",
                label_visibility="collapsed",
            )
            st.markdown(
                '<div class="ink-section-head" style="margin-top:0.75rem;">Guion corto (45 segundos)</div>',
                unsafe_allow_html=True,
            )
            st.text_area(
                "Guion 45s",
                value=existing_draft.get("guion_45s", ""),
                height=150,
                key=f"{key_prefix}_sc_{pmid}",
                label_visibility="collapsed",
            )
            if st.button(
                "Regenerar borrador",
                key=f"{key_prefix}_regen_outreach_{pmid}",
                type="secondary",
            ):
                if not api_key:
                    st.error(
                        "Introduce una API Key de Gemini en «Configuración de API»."
                    )
                else:
                    with st.spinner("Regenerando borrador..."):
                        try:
                            draft = generate_outreach_draft(
                                article,
                                analysis,
                                api_key=api_key,
                                model_name=model_name,
                                available_models=available_models,
                            )
                            st.session_state[draft_key] = draft
                            st.rerun()
                        except Exception as exc:
                            st.error(format_api_error(exc))

    # Filete horizontal fino entre artículos
    st.markdown('<hr class="ink-divider">', unsafe_allow_html=True)


# Estado de sesión y almacenamiento local del navegador
if "search_executed" not in st.session_state:
    st.session_state["search_executed"] = False
if "fetched_articles" not in st.session_state:
    st.session_state["fetched_articles"] = []
if "analyzed_map" not in st.session_state:
    st.session_state["analyzed_map"] = {}
if "selected_order" not in st.session_state:
    st.session_state["selected_order"] = []
if "selection_reasons" not in st.session_state:
    st.session_state["selection_reasons"] = {}
if "triage_summary" not in st.session_state:
    st.session_state["triage_summary"] = ""
if "triage_fallback_notice" not in st.session_state:
    st.session_state["triage_fallback_notice"] = ""
if "triage_model_notice" not in st.session_state:
    st.session_state["triage_model_notice"] = ""
if "article_model_notices" not in st.session_state:
    st.session_state["article_model_notices"] = {}
if "esearch_truncated_warning" not in st.session_state:
    st.session_state["esearch_truncated_warning"] = ""
if "last_search_meta" not in st.session_state:
    st.session_state["last_search_meta"] = ""

localS = LocalStorage(key="cot_radar_local_storage")

raw_browser_key = localS.getItem(LS_API_KEY)
stored_browser_key = raw_browser_key.strip() if isinstance(raw_browser_key, str) else ""
raw_browser_model = localS.getItem(LS_MODEL_KEY)
stored_browser_model = (
    raw_browser_model.strip() if isinstance(raw_browser_model, str) else ""
)

config = load_config()
themes_list = list(config.get("themes", {}).keys())
journals_list = list(config.get("journals", {}).keys())
intervals_map: dict[str, int] = config.get("intervals_days", {"1 mes": 30})
intervals_list = list(intervals_map.keys())
has_local_env_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
has_any_api_key = bool(stored_browser_key or has_local_env_key)

# -------------------- BARRA LATERAL --------------------
with st.sidebar:
    st.image(str(BASE_DIR / "logo.png"), width=160)
    st.markdown('<div class="sidebar-brand">Radar COT</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="sidebar-tagline">Edición crítica de literatura en Cirugía Ortopédica y Traumatología</div>',
        unsafe_allow_html=True,
    )
    st.markdown('<hr class="sidebar-rule">', unsafe_allow_html=True)

    st.markdown('<div class="sidebar-label">Filtros</div>', unsafe_allow_html=True)

    default_theme_idx = (
        themes_list.index("Hombro y Codo") if "Hombro y Codo" in themes_list else 0
    )
    selected_theme = st.selectbox(
        "Temática",
        options=themes_list,
        index=default_theme_idx,
    )

    journal_scope = st.radio(
        "Revistas",
        options=["Todas las revistas", "Seleccionar revistas concretas"],
        index=0,
    )
    all_journals_selected = journal_scope == "Todas las revistas"
    if all_journals_selected:
        selected_journals: list[str] | None = None
    else:
        selected_journals = st.multiselect(
            "Revistas concretas",
            options=journals_list,
            default=[],
            placeholder="Elige una o más revistas...",
            label_visibility="collapsed",
        )

    default_interval_idx = (
        intervals_list.index("1 mes") if "1 mes" in intervals_list else 0
    )
    selected_interval_label = st.selectbox(
        "Intervalo temporal",
        options=intervals_list,
        index=default_interval_idx,
    )
    selected_days = intervals_map[selected_interval_label]

    pap_only = st.checkbox("Solo Publish Ahead of Print (PAP)", value=False)

    max_analyze = st.slider(
        "Artículos a analizar en detalle",
        min_value=3,
        max_value=15,
        value=5,
        help="Número de artículos priorizados que se analizan automáticamente con IA.",
    )

    search_clicked = st.button(
        "Buscar artículos",
        type="primary",
        use_container_width=True,
    )

    with st.expander("Guardar búsqueda como acceso rápido", expanded=False):
        new_preset_name = st.text_input(
            "Nombre del acceso rápido",
            placeholder="Ej. Mes actual · Infantil (JPO + JCO)",
            key="sidebar_preset_name",
        )
        if st.button(
            "Guardar acceso rápido",
            key="sidebar_save_preset_btn",
            use_container_width=True,
            type="secondary",
        ):
            if not new_preset_name.strip():
                st.warning("Escribe un nombre para el acceso rápido.")
            elif not all_journals_selected and not selected_journals:
                st.warning("Selecciona al menos una revista antes de guardarlo.")
            else:
                create_preset(
                    name=new_preset_name,
                    theme=selected_theme,
                    all_journals=all_journals_selected,
                    journals=selected_journals or [],
                    interval_label=selected_interval_label,
                    pap_only=pap_only,
                    max_analyze=max_analyze,
                )
                st.success(f"Guardado: {new_preset_name.strip()}")
                st.rerun()

    st.markdown('<hr class="sidebar-rule">', unsafe_allow_html=True)

    with st.expander("Configuración de API", expanded=not has_any_api_key):
        if stored_browser_key:
            st.caption("Clave guardada en este navegador.")
        elif has_local_env_key:
            st.caption("Clave local detectada en .env (opcional sobreescribir).")
        else:
            st.caption("Introduce tu API Key de Gemini para analizar artículos.")

        with st.form("api_key_form", clear_on_submit=True, border=False):
            api_key_input = st.text_input(
                "API Key de Gemini",
                type="password",
                placeholder="AIza...",
                help="Obtén tu clave gratuita en https://aistudio.google.com/apikey",
            )
            save_key_submitted = st.form_submit_button(
                "Guardar clave",
                use_container_width=True,
                type="secondary",
            )

        if save_key_submitted:
            cleaned_key = api_key_input.strip()
            if (cleaned_key.startswith("AIza") or cleaned_key.startswith("AQ.")) and len(
                cleaned_key
            ) >= 15:
                localS.setItem(
                    LS_API_KEY,
                    cleaned_key,
                    key=_next_ls_key("ls_set_api_key"),
                )
                stored_browser_key = cleaned_key
                st.success("Clave guardada en este navegador.")
            else:
                st.warning(
                    "Introduce una API Key válida de Google AI Studio (empieza por AIza...)."
                )

        if stored_browser_key:
            if st.button(
                "Borrar clave guardada",
                key="delete_saved_api_key_btn",
                use_container_width=True,
                type="secondary",
            ):
                localS.eraseItem(LS_API_KEY, key=_next_ls_key("ls_del_api_key"))
                localS.storedItems.pop(LS_API_KEY, None)
                stored_browser_key = ""
                st.caption("Clave eliminada de este navegador.")

        effective_api_key = get_effective_api_key(stored_browser_key)
        available_models, models_error = get_available_models(effective_api_key)
        if models_error:
            st.caption(f"Lista de respaldo activa: {models_error}")

        preferred_model = (
            st.session_state.get("selected_model")
            or stored_browser_model
            or select_default_model(available_models)
        )
        if preferred_model not in available_models:
            preferred_model = select_default_model(available_models)

        selected_model = st.selectbox(
            "Modelo de IA",
            options=available_models,
            index=available_models.index(preferred_model),
            key="sidebar_model_selectbox",
        )
        st.session_state["selected_model"] = selected_model
        if selected_model != stored_browser_model:
            localS.setItem(
                LS_MODEL_KEY,
                selected_model,
                key=_next_ls_key("ls_set_model"),
            )
            stored_browser_model = selected_model

        if st.button(
            "Actualizar modelos",
            key="refresh_models_btn",
            use_container_width=True,
            type="secondary",
        ):
            _fetch_models_cached.clear()
            st.rerun()

        st.markdown(
            "<small><a href='https://aistudio.google.com/apikey' target='_blank' style='color:#8B2635;text-decoration:none;'>Google AI Studio ↗</a></small>",
            unsafe_allow_html=True,
        )

# -------------------- CABECERA EDITORIAL --------------------
st.markdown(
    '<div class="ink-kicker">Cirugía Ortopédica y Traumatología · PubMed</div>'
    '<h1 class="ink-masthead-title">Radar de Literatura COT</h1>'
    '<p class="ink-masthead-subtitle">'
    "Selección mensual y lectura crítica de diecisiete revistas de referencia, ordenada por nivel de evidencia."
    "</p>"
    '<hr class="ink-masthead-rule">',
    unsafe_allow_html=True,
)

tab_radar, tab_favs = st.tabs(["Radar de Artículos", "Mis Favoritos"])

# -------------------- PESTAÑA 1: RADAR --------------------
with tab_radar:
    if search_clicked:
        if not all_journals_selected and not selected_journals:
            st.warning(
                "Has elegido «Seleccionar revistas concretas», pero no has marcado ninguna. Elige al menos una revista en la barra lateral."
            )
        else:
            execute_search(
                journals=selected_journals,
                theme=selected_theme,
                days=selected_days,
                interval_label=selected_interval_label,
                pap_only=pap_only,
                max_analyze=max_analyze,
                api_key=effective_api_key,
                model_name=selected_model,
                available_models=available_models,
            )

    # Barra de accesos rápidos desde SQLite
    presets = get_presets()
    st.markdown(
        '<div class="ink-quick-label">Accesos rápidos</div>',
        unsafe_allow_html=True,
    )

    if presets:
        for row_start in range(0, len(presets), 3):
            row_presets = presets[row_start : row_start + 3]
            cols = st.columns(len(row_presets))
            for col, preset in zip(cols, row_presets):
                with col:
                    if st.button(
                        preset["name"],
                        key=f"preset_run_{preset['id']}",
                        use_container_width=True,
                        type="secondary",
                    ):
                        p_journals = (
                            None if preset["all_journals"] else preset["journals"]
                        )
                        p_interval = preset["interval_label"]
                        p_days = intervals_map.get(p_interval, 30)
                        p_theme = (
                            preset["theme"]
                            if preset["theme"] in themes_list
                            else "Todas las temáticas"
                        )
                        execute_search(
                            journals=p_journals,
                            theme=p_theme,
                            days=p_days,
                            interval_label=p_interval,
                            pap_only=preset["pap_only"],
                            max_analyze=preset["max_analyze"],
                            api_key=effective_api_key,
                            model_name=selected_model,
                            available_models=available_models,
                        )
                        st.rerun()
    else:
        st.caption(
            "No hay accesos rápidos guardados. Puedes crear uno desde «Gestionar accesos rápidos»."
        )

    with st.expander("Gestionar accesos rápidos", expanded=False):
        manage_mode = st.radio(
            "Acción",
            options=["Editar o eliminar", "Crear nuevo"],
            horizontal=True,
            label_visibility="collapsed",
            key="preset_manage_mode",
        )

        if manage_mode == "Editar o eliminar":
            if not presets:
                st.caption("No hay accesos rápidos para editar.")
            else:
                preset_by_id = {p["id"]: p for p in presets}
                selected_pid = st.selectbox(
                    "Acceso rápido",
                    options=list(preset_by_id.keys()),
                    format_func=lambda pid: preset_by_id[pid]["name"],
                    key="edit_preset_selector",
                )
                cur = preset_by_id[selected_pid]

                ed_name = st.text_input(
                    "Nombre",
                    value=cur["name"],
                    key=f"ed_name_{selected_pid}",
                )
                ed_theme_idx = (
                    themes_list.index(cur["theme"])
                    if cur["theme"] in themes_list
                    else 0
                )
                ed_theme = st.selectbox(
                    "Temática",
                    options=themes_list,
                    index=ed_theme_idx,
                    key=f"ed_theme_{selected_pid}",
                )
                ed_scope = st.radio(
                    "Revistas",
                    options=["Todas las revistas", "Seleccionar revistas concretas"],
                    index=0 if cur["all_journals"] else 1,
                    horizontal=True,
                    key=f"ed_scope_{selected_pid}",
                )
                ed_all_j = ed_scope == "Todas las revistas"
                ed_journals: list[str] = []
                if not ed_all_j:
                    valid_defaults = [j for j in cur["journals"] if j in journals_list]
                    ed_journals = st.multiselect(
                        "Revistas concretas",
                        options=journals_list,
                        default=valid_defaults,
                        key=f"ed_journals_{selected_pid}",
                    )

                c_int, c_max = st.columns(2)
                with c_int:
                    ed_int_idx = (
                        intervals_list.index(cur["interval_label"])
                        if cur["interval_label"] in intervals_list
                        else 0
                    )
                    ed_interval = st.selectbox(
                        "Intervalo temporal",
                        options=intervals_list,
                        index=ed_int_idx,
                        key=f"ed_interval_{selected_pid}",
                    )
                with c_max:
                    ed_max = st.slider(
                        "Artículos a analizar",
                        min_value=3,
                        max_value=15,
                        value=max(3, min(15, cur["max_analyze"])),
                        key=f"ed_max_{selected_pid}",
                    )
                ed_pap = st.checkbox(
                    "Solo Publish Ahead of Print (PAP)",
                    value=cur["pap_only"],
                    key=f"ed_pap_{selected_pid}",
                )

                c_save, c_del = st.columns(2)
                with c_save:
                    if st.button(
                        "Guardar cambios",
                        key=f"ed_save_btn_{selected_pid}",
                        type="primary",
                        use_container_width=True,
                    ):
                        if not ed_name.strip():
                            st.warning("El nombre no puede estar vacío.")
                        elif not ed_all_j and not ed_journals:
                            st.warning("Selecciona al menos una revista.")
                        else:
                            update_preset(
                                preset_id=selected_pid,
                                name=ed_name,
                                theme=ed_theme,
                                all_journals=ed_all_j,
                                journals=ed_journals,
                                interval_label=ed_interval,
                                pap_only=ed_pap,
                                max_analyze=ed_max,
                            )
                            st.rerun()
                with c_del:
                    if st.button(
                        "Eliminar acceso rápido",
                        key=f"ed_del_btn_{selected_pid}",
                        type="secondary",
                        use_container_width=True,
                    ):
                        delete_preset(selected_pid)
                        st.rerun()
        else:
            cr_name = st.text_input(
                "Nombre del nuevo acceso rápido",
                placeholder="Ej. Tumores · Últimos 2 meses",
                key="cr_preset_name",
            )
            cr_theme = st.selectbox(
                "Temática",
                options=themes_list,
                index=0,
                key="cr_preset_theme",
            )
            cr_scope = st.radio(
                "Revistas",
                options=["Todas las revistas", "Seleccionar revistas concretas"],
                index=0,
                horizontal=True,
                key="cr_preset_scope",
            )
            cr_all_j = cr_scope == "Todas las revistas"
            cr_journals: list[str] = []
            if not cr_all_j:
                cr_journals = st.multiselect(
                    "Revistas concretas",
                    options=journals_list,
                    default=[],
                    placeholder="Elige una o más revistas...",
                    key="cr_preset_journals",
                )

            c_int2, c_max2 = st.columns(2)
            with c_int2:
                cr_int_idx = (
                    intervals_list.index("1 mes") if "1 mes" in intervals_list else 0
                )
                cr_interval = st.selectbox(
                    "Intervalo temporal",
                    options=intervals_list,
                    index=cr_int_idx,
                    key="cr_preset_interval",
                )
            with c_max2:
                cr_max = st.slider(
                    "Artículos a analizar",
                    min_value=3,
                    max_value=15,
                    value=5,
                    key="cr_preset_max",
                )
            cr_pap = st.checkbox(
                "Solo Publish Ahead of Print (PAP)",
                value=False,
                key="cr_preset_pap",
            )

            if st.button(
                "Crear acceso rápido",
                key="cr_preset_btn",
                type="primary",
            ):
                if not cr_name.strip():
                    st.warning("Escribe un nombre para el acceso rápido.")
                elif not cr_all_j and not cr_journals:
                    st.warning("Selecciona al menos una revista.")
                else:
                    create_preset(
                        name=cr_name,
                        theme=cr_theme,
                        all_journals=cr_all_j,
                        journals=cr_journals,
                        interval_label=cr_interval,
                        pap_only=cr_pap,
                        max_analyze=cr_max,
                    )
                    st.rerun()

    if st.session_state["search_executed"]:
        st.markdown('<hr class="ink-divider" style="margin:1.25rem 0 1.4rem 0;">', unsafe_allow_html=True)
        articles = st.session_state["fetched_articles"]
        analyzed_map: dict[str, dict[str, Any]] = st.session_state["analyzed_map"]
        favorite_pmids = {str(item["pmid"]) for item in load_browser_favorites(localS)}

        if st.session_state["last_search_meta"]:
            st.markdown(
                f'<div class="ink-context">{st.session_state["last_search_meta"]}</div>',
                unsafe_allow_html=True,
            )

        if st.session_state.get("esearch_truncated_warning"):
            st.warning(st.session_state["esearch_truncated_warning"])

        if len(articles) == 0:
            st.warning(
                "No se han indexado artículos de investigación original verificables en el índice de este periodo"
            )
        else:
            articles_by_pmid = {str(art["pmid"]): art for art in articles}
            selected_order: list[str] = st.session_state.get("selected_order", [])
            selection_reasons: dict[str, str] = st.session_state.get(
                "selection_reasons", {}
            )

            # Mantener el orden del triaje editorial para los elegidos y añadir al final los analizados bajo demanda
            analyzed_articles: list[dict[str, Any]] = []
            added_pmids: set[str] = set()
            for pmid in selected_order:
                if pmid in analyzed_map and pmid in articles_by_pmid:
                    analyzed_articles.append(articles_by_pmid[pmid])
                    added_pmids.add(pmid)
            for art in articles:
                pmid = str(art["pmid"])
                if pmid in analyzed_map and pmid not in added_pmids:
                    analyzed_articles.append(art)
                    added_pmids.add(pmid)

            other_articles = [
                art for art in articles if str(art["pmid"]) not in analyzed_map
            ]

            st.markdown(
                f'<div class="ink-metric">'
                f"Número de artículos originales publicados en este periodo: {len(articles)} / "
                f"Artículos analizados en detalle: {len(analyzed_articles)}"
                f"</div>",
                unsafe_allow_html=True,
            )

            if st.session_state.get("triage_summary"):
                st.markdown(
                    f'<div class="ink-triage-summary">{st.session_state["triage_summary"]}</div>',
                    unsafe_allow_html=True,
                )

            if st.session_state.get("triage_model_notice"):
                st.markdown(
                    f'<div class="ink-fallback-note">{st.session_state["triage_model_notice"]}</div>',
                    unsafe_allow_html=True,
                )

            if st.session_state.get("triage_fallback_notice"):
                st.info(st.session_state["triage_fallback_notice"])

            article_model_notices: dict[str, str] = st.session_state.get(
                "article_model_notices", {}
            )
            for art in analyzed_articles:
                pmid = str(art["pmid"])
                render_article_entry(
                    article=art,
                    analysis=analyzed_map[pmid],
                    api_key=effective_api_key,
                    model_name=selected_model,
                    key_prefix="radar",
                    favorite_pmids=favorite_pmids,
                    local_storage=localS,
                    selection_reason=selection_reasons.get(pmid, ""),
                    model_notice=article_model_notices.get(pmid, ""),
                    available_models=available_models,
                )

            if other_articles:
                st.markdown(
                    f'<h3 class="ink-other-section-title">Otros artículos encontrados en este periodo ({len(other_articles)})</h3>',
                    unsafe_allow_html=True,
                )
                st.caption(
                    "Solicita el análisis crítico individual de cualquiera de estos artículos."
                )

                for art in other_articles:
                    pmid = str(art["pmid"])
                    doi = (art.get("doi") or "").strip()
                    pubmed_url = (
                        art.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                    )
                    c_info, c_btn = st.columns([3.7, 1.3])
                    with c_info:
                        doi_html = (
                            f' · <a href="https://doi.org/{doi}" target="_blank">DOI: {doi} ↗</a>'
                            if doi
                            else f' · <a href="{pubmed_url}" target="_blank">PubMed ↗</a>'
                        )
                        st.markdown(
                            '<div class="ink-other-row">'
                            f'<div class="ink-other-title">{art.get("titulo", "")}</div>'
                            f'<div class="ink-other-meta">{art.get("revista", "")} · {art.get("fecha", "") or "Sin fecha"}{doi_html}</div>'
                            "</div>",
                            unsafe_allow_html=True,
                        )
                    with c_btn:
                        st.markdown("<div style='height:0.9rem;'></div>", unsafe_allow_html=True)
                        if st.button(
                            "Analizar este artículo",
                            key=f"analyze_extra_{pmid}",
                            use_container_width=True,
                            type="secondary",
                        ):
                            if not effective_api_key:
                                st.error(
                                    "Introduce tu API Key de Gemini en «Configuración de API»."
                                )
                            else:
                                with st.spinner("Analizando artículo..."):
                                    try:
                                        res = analyze_article(
                                            art,
                                            api_key=effective_api_key,
                                            model_name=selected_model,
                                            available_models=available_models,
                                        )
                                        st.session_state["analyzed_map"][pmid] = res
                                        used_m = res.get("model_used", "")
                                        if used_m and used_m != selected_model:
                                            st.session_state["article_model_notices"][
                                                pmid
                                            ] = f"Analizado con {used_m} por saturación temporal de {selected_model}."
                                        st.rerun()
                                    except Exception as exc:
                                        st.error(format_api_error(exc))
                    st.markdown('<hr class="ink-divider" style="margin-top:0.85rem;">', unsafe_allow_html=True)

# -------------------- PESTAÑA 2: MIS FAVORITOS --------------------
with tab_favs:
    fav_articles = load_browser_favorites(localS)
    if not fav_articles:
        st.markdown(
            '<div class="ink-prose" style="color:#52525B;padding-top:0.5rem;">'
            "Todavía no hay artículos guardados. Pulsa <strong>☆ Guardar en favoritos</strong> en cualquier entrada para conservarla en este navegador."
            "</div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f'<div class="ink-context">Archivo personal · {len(fav_articles)} artículo(s)</div>',
            unsafe_allow_html=True,
        )
        fav_pmids_set = {str(a["pmid"]) for a in fav_articles}
        for fav in fav_articles:
            render_article_entry(
                article=fav,
                analysis=fav["analysis"],
                api_key=effective_api_key,
                model_name=selected_model,
                key_prefix="favs",
                favorite_pmids=fav_pmids_set,
                local_storage=localS,
                available_models=available_models,
            )
