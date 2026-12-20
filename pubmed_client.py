from __future__ import annotations

import os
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


class PubMedClient:
    """Cliente para consultar y filtrar artículos de COT en PubMed."""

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

        # Filtro de revistas
        journal_clause = " OR ".join(f'"{tag}"[ta]' for tag in journal_tags)
        parts.append(f"({journal_clause})")

        # Filtro opcional de temática
        if theme and theme != "Todas las temáticas":
            themes_map: dict[str, list[str]] = self.config.get("themes", {})
            keywords = themes_map.get(theme)
            if keywords is None:
                raise ValueError(f"Temática desconocida: {theme}")
            if keywords:
                theme_clause = " OR ".join(f'"{kw}"[tiab]' for kw in keywords)
                parts.append(f"({theme_clause})")

        # Modo opcional Publish Ahead of Print
        if pap_only:
            parts.append("aheadofprint[sb]")

        query = " AND ".join(parts)

        # Exclusiones duras de tipos de publicación
        excluded_types: list[str] = self.config.get("excluded_pub_types", [])
        if excluded_types:
            excl_pt_clause = " OR ".join(f'"{pt}"[pt]' for pt in excluded_types)
            query = f"({query}) NOT ({excl_pt_clause})"

        # Exclusiones por palabras clave en título
        excluded_title_kws: list[str] = self.config.get("excluded_title_keywords", [])
        if excluded_title_kws:
            excl_ti_clause = " OR ".join(f'"{kw}"[ti]' for kw in excluded_title_kws)
            query = f"({query}) NOT ({excl_ti_clause})"

        return query

    def esearch(
        self,
        query: str,
        days: int = 30,
        retmax: int = 500,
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
        return data.get("esearchresult", {}).get("idlist", [])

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

            # Extraer abstract completo; descartar artículos sin abstract
            abstract = self._extract_abstract(article_el)
            if not abstract:
                continue

            # Extraer título y filtrar palabras clave excluidas
            titulo = self._itertext(article_el.find(".//Article/ArticleTitle"))
            titulo_lower = titulo.lower()
            if any(kw in titulo_lower for kw in excluded_title_kws):
                continue

            # Extraer tipos de publicación y filtrar tipos excluidos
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
                self._text(article_el.find(".//MedlineCitation/MedlineJournalInfo/MedlineTA"))
                or self._text(article_el.find(".//Article/Journal/ISOAbbreviation"))
                or self._text(article_el.find(".//Article/Journal/Title"))
            )
            fecha = self._extract_date(article_el)
            primer_autor = self._extract_first_author(article_el)

            parsed.append(
                {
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
            )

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
        # Priorizar PubDate; si falta día/mes completo, usar ArticleDate electrónica si existe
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
        0: Meta-Analysis / Systematic Review
        1: Randomized Controlled Trial
        2: Resto de artículos
        """
        pub_types_lower = {pt.lower() for pt in article.get("tipo_publicacion", [])}
        title_lower = article.get("titulo", "").lower()

        if (
            "meta-analysis" in pub_types_lower
            or "systematic review" in pub_types_lower
            or "meta-analysis" in title_lower
            or "systematic review" in title_lower
            or "metaanálisis" in title_lower
            or "revisión sistemática" in title_lower
        ):
            return 0

        if (
            "randomized controlled trial" in pub_types_lower
            or "randomized controlled" in title_lower
            or "randomised controlled" in title_lower
            or "ensayo clínico aleatorizado" in title_lower
        ):
            return 1

        return 2

    def fetch_articles(
        self,
        journals: list[str] | None = None,
        theme: str | None = None,
        days: int = 30,
        pap_only: bool = False,
        retmax: int = 500,
    ) -> list[dict[str, Any]]:
        query = self.build_query(journals=journals, theme=theme, pap_only=pap_only)
        pmids = self.esearch(query=query, days=days, retmax=retmax)
        if not pmids:
            return []

        articles = self.efetch(pmids)

        # Ordenar priorizando Meta-análisis/Revisiones sistemáticas y ECA,
        # y luego por fecha y PMID descendentes.
        articles.sort(
            key=lambda art: (
                self._priority_rank(art),
                -(int(art["pmid"]) if art["pmid"].isdigit() else 0),
            )
        )
        return articles


if __name__ == "__main__":
    client = PubMedClient()

    print("=== Prueba A: Temática 'Hombro y Codo' en las 13 revistas (últimos 30 días) ===")
    articulos_hombro = client.fetch_articles(
        journals=None,
        theme="Hombro y Codo",
        days=30,
    )
    print(f"Total artículos encontrados (con abstract y filtrados): {len(articulos_hombro)}")
    for idx, art in enumerate(articulos_hombro[:3], start=1):
        doi_str = art["doi"] or "Sin DOI"
        print(f"  {idx}. [{art['revista']}] {art['titulo']}")
        print(f"     DOI: {doi_str} | Tipo: {', '.join(art['tipo_publicacion'])}")

    print("\n=== Prueba B: Solo revista 'JBJS' (todas las temáticas, últimos 30 días) ===")
    articulos_jbjs = client.fetch_articles(
        journals=["JBJS"],
        theme="Todas las temáticas",
        days=30,
    )
    print(f"Total artículos encontrados (con abstract y filtrados): {len(articulos_jbjs)}")
    for idx, art in enumerate(articulos_jbjs[:3], start=1):
        doi_str = art["doi"] or "Sin DOI"
        print(f"  {idx}. [{art['revista']}] {art['titulo']}")
        print(f"     DOI: {doi_str} | Tipo: {', '.join(art['tipo_publicacion'])}")
