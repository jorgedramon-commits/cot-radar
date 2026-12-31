from __future__ import annotations

import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests
import yaml

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

MONTH_MAP = {
    "Jan": "01",
    "Feb": "02",
    "Mar": "03",
    "Apr": "04",
    "May": "05",
    "Jun": "06",
    "Jul": "07",
    "Aug": "08",
    "Sep": "09",
    "Oct": "10",
    "Nov": "11",
    "Dec": "12",
}

# Regex de clasificación de nivel de evidencia (insensibles a mayúsculas)
_SR_MA_INCLUDE_RE = re.compile(
    r"\b(?:meta-?analysis|meta-?an[aá]lisis|metaan[aá]lisis|systematic review|"
    r"revisi[oó]n sistem[aá]tica|practice guideline|guideline|consensus)\b",
    re.IGNORECASE,
)
_SR_MA_EXCLUDE_RE = re.compile(
    r"\b(?:scoping review|narrative review|revisi[oó]n narrativa|mini-?review|"
    r"literature review|current concepts review)\b",
    re.IGNORECASE,
)

_RCT_EXCLUDE_RE = re.compile(
    r"\b(?:non[- ]?randomi[sz]ed|quasi[- ]?randomi[sz]ed|pseudo[- ]?randomi[sz]ed|"
    r"no aleatorizado)\b",
    re.IGNORECASE,
)
_RCT_TITLE_RE = re.compile(
    r"\b(?:randomi[sz]ed\b.{0,45}\b(?:controlled|clinical|trial|study)|"
    r"ensayo\b.{0,30}\baleatorizado)\b",
    re.IGNORECASE,
)

_CLINICAL_MID_RE = re.compile(
    r"\b(?:prospective cohort|prospective study|multicenter|multicentre|"
    r"registry|national database|propensity|comparative study|"
    r"cohorte prospectiva|registro|multic[eé]ntrico)\b",
    re.IGNORECASE,
)

_PRECLINICAL_TECH_RE = re.compile(
    r"(?:\b(?:cadaver|cadaveric|biomechanic\w*|finite element|in vitro|"
    r"murine|rabbit|porcine|animal model|surgical technique|technical note)\b|\brat\s)",
    re.IGNORECASE,
)

PRIORITY_LABELS: dict[int, str] = {
    0: "SR/MA y guías",
    1: "ECA",
    2: "Evidencia clínica intermedia",
    3: "Estudio original clínico",
    4: "Preclínico / técnico",
}


class PubMedClient:
    """Cliente para consultar, filtrar y priorizar artículos de COT en PubMed."""

    def __init__(
        self,
        config_path: str | Path | None = None,
        email: str | None = None,
        api_key: str | None = None,
        timeout: int = 30,
    ) -> None:
        if config_path is None:
            config_path = Path(__file__).resolve().parent / "config.yaml"
        else:
            config_path = Path(config_path)

        with config_path.open("r", encoding="utf-8") as f:
            self.config: dict[str, Any] = yaml.safe_load(f)

        self.email = email or os.getenv("NCBI_EMAIL", "cot-review-app@example.com")
        self.api_key = api_key or os.getenv("NCBI_API_KEY")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "COT-Journal-Review/1.0"})

        self.last_esearch_count: int = 0
        self.last_retmax: int = 120

        raw_jp: dict[str, int] = self.config.get("journal_priority", {}) or {}
        self._journal_priority_map: dict[str, int] = {
            k.strip().lower(): int(v) for k, v in raw_jp.items()
        }

    def _base_params(self) -> dict[str, str]:
        params = {"db": "pubmed", "tool": "cot_journal_review", "email": self.email}
        if self.api_key:
            params["api_key"] = self.api_key
        return params

    def _resolve_journal_tags(self, journals: list[str] | None) -> list[str]:
        config_journals: dict[str, str] = self.config.get("journals", {})
        if not journals:
            return list(config_journals.values())
        return [config_journals.get(j, j) for j in journals]

    def _journal_priority_rank(self, revista: str) -> int:
        if not self._journal_priority_map:
            return 3
        return self._journal_priority_map.get((revista or "").strip().lower(), 3)

    def build_query(
        self,
        journals: list[str] | None = None,
        theme: str | None = None,
        pap_only: bool = False,
    ) -> str:
        journal_tags = self._resolve_journal_tags(journals)
        if not journal_tags:
            raise ValueError("Debe especificarse al menos una revista.")

        parts: list[str] = []

        journal_clause = " OR ".join(f'"{tag}"[ta]' for tag in journal_tags)
        parts.append(f"({journal_clause})")

        if theme and theme != "Todas las temáticas":
            themes_map: dict[str, list[str]] = self.config.get("themes", {})
            keywords = themes_map.get(theme)
            if keywords is None:
                raise ValueError(f"Temática desconocida: {theme}")
            if keywords:
                theme_clause = " OR ".join(f'"{kw}"[tiab]' for kw in keywords)
                parts.append(f"({theme_clause})")

        if pap_only:
            parts.append("aheadofprint[sb]")

        query = " AND ".join(parts)

        excluded_types: list[str] = self.config.get("excluded_pub_types", [])
        if excluded_types:
            excl_pt_clause = " OR ".join(f'"{pt}"[pt]' for pt in excluded_types)
            query = f"({query}) NOT ({excl_pt_clause})"

        excluded_title_kws: list[str] = self.config.get("excluded_title_keywords", [])
        if excluded_title_kws:
            excl_ti_clause = " OR ".join(f'"{kw}"[ti]' for kw in excluded_title_kws)
            query = f"({query}) NOT ({excl_ti_clause})"

        return query

    def esearch(
        self,
        query: str,
        days: int = 30,
        retmax: int = 120,
    ) -> list[str]:
        params = self._base_params()
        params.update(
            {
                "term": query,
                "retmode": "json",
                "retmax": str(retmax),
                "datetype": "edat",
                "reldate": str(days),
                "sort": "pub date",
            }
        )
        response = self.session.get(ESEARCH_URL, params=params, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        result = data.get("esearchresult", {})
        try:
            self.last_esearch_count = int(result.get("count", 0))
        except (TypeError, ValueError):
            self.last_esearch_count = 0
        self.last_retmax = retmax
        return result.get("idlist", [])

    def efetch(self, pmids: list[str], batch_size: int = 100) -> list[dict[str, Any]]:
        if not pmids:
            return []

        articles: list[dict[str, Any]] = []
        delay = 0.12 if self.api_key else 0.35

        for start in range(0, len(pmids), batch_size):
            batch = pmids[start : start + batch_size]
            if start > 0:
                time.sleep(delay)

            data = self._base_params()
            data.update(
                {
                    "id": ",".join(batch),
                    "retmode": "xml",
                }
            )
            response = self.session.post(EFETCH_URL, data=data, timeout=self.timeout)
            response.raise_for_status()
            articles.extend(self._parse_xml(response.content))

        return articles

    def _parse_xml(self, xml_bytes: bytes) -> list[dict[str, Any]]:
        root = ET.fromstring(xml_bytes)
        excluded_types = {
            pt.lower() for pt in self.config.get("excluded_pub_types", [])
        }
        excluded_title_kws = [
            kw.lower() for kw in self.config.get("excluded_title_keywords", [])
        ]

        parsed: list[dict[str, Any]] = []

        for article_el in root.findall(".//PubmedArticle"):
            pmid = self._text(article_el.find(".//MedlineCitation/PMID"))
            if not pmid:
                continue

            abstract = self._extract_abstract(article_el)
            if not abstract:
                continue

            titulo = self._itertext(article_el.find(".//Article/ArticleTitle"))
            titulo_lower = titulo.lower()
            if any(kw in titulo_lower for kw in excluded_title_kws):
                continue

            pub_types = [
                self._itertext(pt_el)
                for pt_el in article_el.findall(
                    ".//Article/PublicationTypeList/PublicationType"
                )
                if self._itertext(pt_el)
            ]
            if any(pt.lower() in excluded_types for pt in pub_types):
                continue

            doi = self._extract_doi(article_el)
            revista = (
                self._text(
                    article_el.find(".//MedlineCitation/MedlineJournalInfo/MedlineTA")
                )
                or self._text(article_el.find(".//Article/Journal/ISOAbbreviation"))
                or self._text(article_el.find(".//Article/Journal/Title"))
            )
            fecha = self._extract_date(article_el)
            primer_autor = self._extract_first_author(article_el)

            article_dict: dict[str, Any] = {
                "pmid": pmid,
                "doi": doi,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "revista": revista,
                "fecha": fecha,
                "titulo": titulo,
                "primer_autor": primer_autor,
                "tipo_publicacion": pub_types,
                "abstract": abstract,
            }
            rank = self._priority_rank(article_dict)
            article_dict["priority_rank"] = rank
            article_dict["journal_tier"] = self._journal_priority_rank(revista)
            article_dict["categoria_pubmed"] = PRIORITY_LABELS.get(rank, "Otro")
            parsed.append(article_dict)

        return parsed

    @staticmethod
    def _text(el: ET.Element | None) -> str:
        if el is None or el.text is None:
            return ""
        return el.text.strip()

    @staticmethod
    def _itertext(el: ET.Element | None) -> str:
        if el is None:
            return ""
        return " ".join("".join(el.itertext()).split())

    def _extract_abstract(self, article_el: ET.Element) -> str:
        sections: list[str] = []
        for abs_el in article_el.findall(".//Article/Abstract/AbstractText"):
            text = self._itertext(abs_el)
            if not text:
                continue
            label = (abs_el.attrib.get("Label") or "").strip()
            if label and label.upper() != "UNLABELLED":
                sections.append(f"{label}: {text}")
            else:
                sections.append(text)
        return "\n".join(sections).strip()

    def _extract_doi(self, article_el: ET.Element) -> str:
        doi_el = article_el.find(".//PubmedData/ArticleIdList/ArticleId[@IdType='doi']")
        if doi_el is not None and doi_el.text:
            return doi_el.text.strip()
        eloc_el = article_el.find(".//Article/ELocationID[@EIdType='doi']")
        if eloc_el is not None and eloc_el.text:
            return eloc_el.text.strip()
        return ""

    def _extract_date(self, article_el: ET.Element) -> str:
        pub_date = article_el.find(".//Article/Journal/JournalIssue/PubDate")
        if pub_date is not None:
            year = self._text(pub_date.find("Year"))
            month = self._text(pub_date.find("Month"))
            day = self._text(pub_date.find("Day"))
            if year:
                month_num = MONTH_MAP.get(month[:3].title(), month) if month else ""
                if month_num.isdigit():
                    month_num = month_num.zfill(2)
                if month_num and day.isdigit():
                    return f"{year}-{month_num}-{day.zfill(2)}"
                if month_num:
                    return f"{year}-{month_num}"
                return year
            medline_date = self._text(pub_date.find("MedlineDate"))
            if medline_date:
                return medline_date

        art_date = article_el.find(".//Article/ArticleDate")
        if art_date is not None:
            year = self._text(art_date.find("Year"))
            month = self._text(art_date.find("Month"))
            day = self._text(art_date.find("Day"))
            if year and month and day:
                return f"{year}-{month.zfill(2)}-{day.zfill(2)}"
            if year:
                return year

        return ""

    def _extract_first_author(self, article_el: ET.Element) -> str:
        author = article_el.find(".//Article/AuthorList/Author")
        if author is None:
            return ""
        last_name = self._text(author.find("LastName"))
        initials = self._text(author.find("Initials"))
        fore_name = self._text(author.find("ForeName"))
        if last_name:
            if initials:
                return f"{last_name} {initials}"
            if fore_name:
                return f"{last_name}, {fore_name}"
            return last_name
        return self._text(author.find("CollectiveName"))

    @staticmethod
    def _priority_rank(article: dict[str, Any]) -> int:
        """
        Clasificación por nivel de evidencia (0 = mayor prioridad):
        0: SR/MA y guías (excluyendo scoping/narrative reviews)
        1: ECA (excluyendo non-randomized / quasi-randomized / pseudo-randomized)
        2: Evidencia clínica intermedia (cohortes prospectivas, registros, multicéntricos...)
        3: Resto de estudios originales clínicos
        4: Preclínico / biomecánico / cadavérico / técnica quirúrgica
        """
        pub_types = article.get("tipo_publicacion", []) or []
        pub_types_lower = {pt.lower() for pt in pub_types}
        pub_types_joined = " ".join(pub_types)
        title = article.get("titulo", "") or ""
        combined = f"{pub_types_joined} {title}"

        # Nivel 0: SR/MA y guías (siempre que no sea scoping ni revisión narrativa)
        if not _SR_MA_EXCLUDE_RE.search(title):
            if (
                "meta-analysis" in pub_types_lower
                or "systematic review" in pub_types_lower
                or "practice guideline" in pub_types_lower
                or "guideline" in pub_types_lower
                or _SR_MA_INCLUDE_RE.search(combined)
            ):
                return 0

        # Nivel 1: ECA (excluyendo explícitamente no aleatorizados / cuasialeatorizados)
        if not _RCT_EXCLUDE_RE.search(title):
            if "randomized controlled trial" in pub_types_lower or _RCT_TITLE_RE.search(
                title
            ):
                return 1

        # Nivel 4: Preclínico / técnico (solo baja prioridad; no elimina)
        if _PRECLINICAL_TECH_RE.search(title):
            return 4

        # Nivel 2: Evidencia clínica intermedia
        if _CLINICAL_MID_RE.search(combined):
            return 2

        # Nivel 3: Resto de estudios originales clínicos
        return 3

    def fetch_articles(
        self,
        journals: list[str] | None = None,
        theme: str | None = None,
        days: int = 30,
        pap_only: bool = False,
        retmax: int = 120,
    ) -> list[dict[str, Any]]:
        query = self.build_query(journals=journals, theme=theme, pap_only=pap_only)
        pmids = self.esearch(query=query, days=days, retmax=retmax)
        if not pmids:
            return []

        articles = self.efetch(pmids)

        # Ordenar por nivel de evidencia, prioridad de revista y PMID descendente.
        articles.sort(
            key=lambda art: (
                art.get("priority_rank", self._priority_rank(art)),
                self._journal_priority_rank(art.get("revista", "")),
                -(int(art["pmid"]) if str(art.get("pmid", "")).isdigit() else 0),
            )
        )
        return articles


def _date_sort_key(fecha: str) -> str:
    m = re.search(r"(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?", str(fecha or ""))
    if not m:
        return "0000-00-00"
    year = m.group(1)
    month = (m.group(2) or "00").zfill(2)
    day = (m.group(3) or "00").zfill(2)
    return f"{year}-{month}-{day}"


def sort_articles_list(
    articles: list[dict[str, Any]],
    mode: str = "evidencia",
) -> list[dict[str, Any]]:
    """
    Ordena una lista de artículos según el modo seleccionado:
    - 'recientes': fecha ISO descendente y PMID descendente.
    - 'revista': nivel de revista (1–3), nombre alfabético, nivel de evidencia y PMID descendente.
    - 'evidencia' (defecto): rango de evidencia, nivel de revista, -PMID, y luego intercalado SR/MA + ECA.
    """
    if mode == "recientes":
        return sorted(
            articles,
            key=lambda a: (
                _date_sort_key(a.get("fecha", "")),
                int(a["pmid"]) if str(a.get("pmid", "")).isdigit() else 0,
            ),
            reverse=True,
        )

    if mode == "revista":
        return sorted(
            articles,
            key=lambda a: (
                int(a.get("journal_tier", 3)),
                (a.get("revista") or "").lower(),
                int(a.get("priority_rank", 3)),
                -(int(a["pmid"]) if str(a.get("pmid", "")).isdigit() else 0),
            ),
        )

    base_sorted = sorted(
        articles,
        key=lambda a: (
            int(a.get("priority_rank", PubMedClient._priority_rank(a))),
            int(a.get("journal_tier", 3)),
            -(int(a["pmid"]) if str(a.get("pmid", "")).isdigit() else 0),
        ),
    )
    return order_for_editorial_index(base_sorted)


def order_for_editorial_index(articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Reordena el índice de artículos (ya ordenados internamente por journal_priority y -pmid)
    intercalando rango 0 (SR/MA y guías) y rango 1 (ECA) uno a uno para que ninguno oculte
    al otro, seguido de los rangos 2, 3 y 4.
    """
    buckets: dict[int, list[dict[str, Any]]] = {0: [], 1: [], 2: [], 3: [], 4: []}
    for art in articles:
        rank = art.get("priority_rank")
        if rank not in buckets:
            rank = PubMedClient._priority_rank(art)
            art["priority_rank"] = rank
        buckets[rank].append(art)

    ordered: list[dict[str, Any]] = []
    idx_0 = 0
    idx_1 = 0
    turn = 0
    while idx_0 < len(buckets[0]) or idx_1 < len(buckets[1]):
        if turn % 2 == 0:
            if idx_0 < len(buckets[0]):
                ordered.append(buckets[0][idx_0])
                idx_0 += 1
            elif idx_1 < len(buckets[1]):
                ordered.append(buckets[1][idx_1])
                idx_1 += 1
        else:
            if idx_1 < len(buckets[1]):
                ordered.append(buckets[1][idx_1])
                idx_1 += 1
            elif idx_0 < len(buckets[0]):
                ordered.append(buckets[0][idx_0])
                idx_0 += 1
        turn += 1

    for rank in (2, 3, 4):
        ordered.extend(buckets[rank])

    return ordered


def build_balanced_pool(
    articles: list[dict[str, Any]],
    max_analyze: int,
) -> list[dict[str, Any]]:
    """
    Construye una bolsa equilibrada de candidatos para el triaje editorial.
    Reserva hasta la mitad para rango 0 (SR/MA y guías) y hasta la mitad para
    rango 1 (ECA), reasignando cupos sobrantes entre ambos y rellenando el resto
    con rango 2 y después 3/4.
    """
    pool_size = min(max(max_analyze * 4, 20), 25)
    if len(articles) <= pool_size:
        return list(articles)

    buckets: dict[int, list[dict[str, Any]]] = {0: [], 1: [], 2: [], 3: [], 4: []}
    for art in articles:
        rank = art.get("priority_rank")
        if rank not in buckets:
            rank = PubMedClient._priority_rank(art)
            art["priority_rank"] = rank
        buckets[rank].append(art)

    half_0 = pool_size // 2
    half_1 = pool_size - half_0

    take_0 = min(len(buckets[0]), half_0)
    take_1 = min(len(buckets[1]), half_1)

    # Reasignar cupos no cubiertos entre rango 0 y rango 1
    spare_0 = half_0 - take_0
    spare_1 = half_1 - take_1

    if spare_0 > 0 and len(buckets[1]) > take_1:
        extra_1 = min(spare_0, len(buckets[1]) - take_1)
        take_1 += extra_1
    if spare_1 > 0 and len(buckets[0]) > take_0:
        extra_0 = min(spare_1, len(buckets[0]) - take_0)
        take_0 += extra_0

    pool: list[dict[str, Any]] = []
    seen_pmids: set[str] = set()

    def _add_items(items: list[dict[str, Any]], limit: int | None = None) -> None:
        count = 0
        for item in items:
            if len(pool) >= pool_size:
                break
            if limit is not None and count >= limit:
                break
            pmid = str(item.get("pmid", ""))
            if pmid and pmid not in seen_pmids:
                seen_pmids.add(pmid)
                pool.append(item)
                count += 1

    _add_items(buckets[0], take_0)
    _add_items(buckets[1], take_1)

    # Rellenar huecos sobrantes primero con rango 2, luego 3 y finalmente 4
    for rank in (2, 3, 4):
        if len(pool) >= pool_size:
            break
        _add_items(buckets[rank])

    return pool


if __name__ == "__main__":
    client = PubMedClient()

    print("=== Prueba A: Temática 'Hombro y Codo' en todas las revistas (últimos 30 días) ===")
    articulos_hombro = client.fetch_articles(
        journals=None,
        theme="Hombro y Codo",
        days=30,
    )
    print(f"Total artículos encontrados (con abstract y filtrados): {len(articulos_hombro)}")
    pool = build_balanced_pool(articulos_hombro, max_analyze=5)
    print(f"Bolsa equilibrada para triaje ({len(pool)} candidatos):")
    for idx, art in enumerate(pool[:5], start=1):
        doi_str = art["doi"] or "Sin DOI"
        print(f"  {idx}. [Rango {art['priority_rank']} · {art['revista']}] {art['titulo']}")
        print(f"     DOI: {doi_str}")
