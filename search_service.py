"""
Module de recherche automatisée des profils Facebook, Instagram et YouTube.
Met en œuvre deux stratégies complémentaires :
1. Extraction directe et analyse du site web officiel de l'entreprise (balises <a>, regex).
2. Recherche ciblée via `ddgs` (backends `google` puis `yandex` en secours) avec capture
   du titre et de l'extrait (snippet).
"""

import time
import logging
import re
import warnings
from typing import Optional, List, Dict, Any, Set
import requests
from bs4 import BeautifulSoup
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore", category=RuntimeWarning)

from config import AppConfig
from url_verifier import URLVerifier, ValidationResult, canonical_url_key

logger = logging.getLogger("social_media.search")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr,fr-FR;q=0.9,en;q=0.8,de;q=0.7",
}

# Backend ddgs fiable sur ce réseau (yahoo fonctionne sans l'opérateur site:)
SEARCH_BACKENDS = ("yahoo",)


class SearchService:
    """Service d'orchestration de recherche et de découverte de profils sociaux."""

    def __init__(self, config: AppConfig, verifier: Optional[URLVerifier] = None):
        self.config = config
        self.verifier = verifier or URLVerifier(confidence_threshold=config.confidence_threshold)
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)

    # --------------------------------------------------------------------------
    # 1. EXTRACTION DEPUIS LE SITE WEB OFFICIEL
    # --------------------------------------------------------------------------
    def extract_from_official_website(
        self,
        urls: List[str],
        company_data: Dict[str, Any]
    ) -> Dict[str, List[ValidationResult]]:
        """
        Scrape les sites web officiels fournis pour extraire les liens Facebook,
        Instagram et YouTube présents dans le code source HTML.
        """
        results: Dict[str, List[ValidationResult]] = {
            "facebook": [],
            "instagram": [],
            "youtube": []
        }
        seen_urls: Set[str] = set()

        for raw_url in urls:
            if not raw_url or not isinstance(raw_url, str):
                continue

            target_url = raw_url.strip()
            if not target_url.startswith("http://") and not target_url.startswith("https://"):
                target_url = f"https://{target_url}"

            try:
                logger.debug(f"Inspection du site web de l'entreprise : {target_url}")
                response = self.session.get(
                    target_url,
                    timeout=self.config.request_timeout,
                    verify=False,
                    allow_redirects=True
                )

                if response.status_code != 200 or not response.text:
                    continue

                soup = BeautifulSoup(response.text, "html.parser")

                # Extraction de toutes les balises <a>
                for a_tag in soup.find_all("a", href=True):
                    href = a_tag["href"].strip()
                    platform = self.verifier.identify_platform(href)
                    if platform and href not in seen_urls:
                        seen_urls.add(href)
                        val_res = self.verifier.verify_candidate(
                            candidate_url=href,
                            company_data=company_data,
                            target_platform=platform,
                            source="official_website"
                        )
                        if val_res.is_valid and val_res.clean_url:
                            if not any(r.clean_url == val_res.clean_url for r in results[platform]):
                                results[platform].append(val_res)

                # Détection par expressions régulières directes dans le texte HTML
                patterns = {
                    "facebook": r"https?://(?:www\.)?facebook\.com/[A-Za-z0-9._-]+/?(?=[\"'\s,])",
                    "instagram": r"https?://(?:www\.)?instagram\.com/[A-Za-z0-9._-]+/?(?=[\"'\s,])",
                    "youtube": (
                        r"https?://(?:www\.)?youtube\.com/"
                        r"(?:@[A-Za-z0-9._-]+|channel/UC[A-Za-z0-9_-]+|c/[A-Za-z0-9._-]+)"
                        r"/?(?=[\"'\s,])"
                    )
                }

                for platform, regex in patterns.items():
                    for match in re.findall(regex, response.text):
                        if match not in seen_urls:
                            seen_urls.add(match)
                            val_res = self.verifier.verify_candidate(
                                candidate_url=match,
                                company_data=company_data,
                                target_platform=platform,
                                source="official_website"
                            )
                            if val_res.is_valid and val_res.clean_url:
                                if not any(r.clean_url == val_res.clean_url for r in results[platform]):
                                    results[platform].append(val_res)

            except Exception as e:
                logger.debug(f"Impossible d'analyser le site '{target_url}': {e}")
                continue

        return results

    # --------------------------------------------------------------------------
    # 2. RECHERCHE PAR MOTEUR DE RECHERCHE (ddgs : google + yandex)
    # --------------------------------------------------------------------------
    def _query_ddgs(self, query: str) -> List[Dict[str, Any]]:
        """
        Exécute une requête via `ddgs` en essayant successivement les backends
        fiables (google, puis yandex).
        """
        from ddgs import DDGS

        timeout = max(getattr(self.config, "request_timeout", 15), 15)
        max_results = getattr(self.config, "max_search_results", 8)

        for backend in SEARCH_BACKENDS:
            try:
                time.sleep(self.config.rate_limit_delay)
                raw = DDGS(timeout=timeout).text(
                    query,
                    backend=backend,
                    max_results=max_results
                )
                if raw:
                    logger.debug(f"ddgs [{backend}] : {len(raw)} résultat(s) pour '{query}'")
                    return list(raw)
            except Exception as e:
                logger.debug(f"ddgs [{backend}] échec pour '{query}': {e}")
                continue

        return []

    def search_platform(
        self,
        company_data: Dict[str, Any],
        platform: str
    ) -> List[ValidationResult]:
        """
        Recherche des profils candidats sur les moteurs de recherche pour une plateforme donnée.
        Utilise le nom de l'entreprise, le domaine autorisé et les infos géographiques.
        """
        results: List[ValidationResult] = []
        seen_urls: Set[str] = set()

        company_name = (
            company_data.get("name")
            or company_data.get("companyName")
            or company_data.get("nom")
            or ""
        )
        if not company_name:
            return results

        # Récupération de la géographie pour affiner la requête
        address_info = company_data.get("address", {})
        city = (
            company_data.get("city")
            or (address_info.get("city") if isinstance(address_info, dict) else "")
            or ""
        )
        country = (
            company_data.get("country")
            or (address_info.get("country") if isinstance(address_info, dict) else "")
            or ""
        )

        platform_keyword = {
            "facebook": "facebook",
            "instagram": "instagram",
            "youtube": "youtube"
        }.get(platform, platform)

        def _process_raw(raw_results: List[Dict[str, Any]]) -> None:
            for r in raw_results:
                href = r.get("href") or r.get("link", "")
                title = r.get("title", "")
                snippet = r.get("body") or r.get("snippet", "")

                if not href:
                    continue
                canon_href = canonical_url_key(href) or href
                if href in seen_urls or canon_href in seen_urls:
                    continue
                seen_urls.add(href)
                seen_urls.add(canon_href)

                val_res = self.verifier.verify_candidate(
                    candidate_url=href,
                    company_data=company_data,
                    target_platform=platform,
                    source="search_engine",
                    profile_metadata={"title": title, "snippet": snippet}
                )

                if val_res.is_valid and val_res.clean_url:
                    if not any(existing.clean_url == val_res.clean_url for existing in results):
                        results.append(val_res)
                elif val_res.reasons_rejected:
                    # Conserver la trace des candidats rejetés de la même plateforme pour le rapport d'audit
                    if self.verifier.identify_platform(href) == platform:
                        results.append(val_res)

        # Requête principale : nom exact + plateforme + ville/pays
        query_parts = [f'"{company_name}"', platform_keyword]
        if city:
            query_parts.append(city)
        elif country:
            query_parts.append(country)

        query = " ".join(query_parts)
        logger.debug(f"Requête recherche [{platform}] : {query}")

        try:
            raw_results = self._query_ddgs(query)
            if raw_results:
                _process_raw(raw_results)

            # Fallback requête simplifiée (sans guillemets ni ville) si rien n'a été validé
            if not any(r.is_valid for r in results):
                clean_name = re.sub(r"[^\w\s]", " ", company_name).strip()
                if clean_name:
                    query_fallback = f"{clean_name} {platform_keyword}"
                    if query_fallback != query:
                        logger.debug(f"Requête fallback [{platform}] : {query_fallback}")
                        raw_fb = self._query_ddgs(query_fallback)
                        if raw_fb:
                            _process_raw(raw_fb)

        except Exception as e:
            logger.warning(f"Erreur recherche pour '{company_name}' ({platform}): {e}")

        return results

    # Alias de compatibilité
    search_duckduckgo_platform = search_platform
    search_bing_platform = search_platform

    # --------------------------------------------------------------------------
    # 3. RECHERCHE COMBINÉE HYBRIDE
    # --------------------------------------------------------------------------
    def search_candidates_for_company(
        self,
        company_data: Dict[str, Any],
        platforms_to_search: List[str]
    ) -> Dict[str, List[ValidationResult]]:
        """
        Orchestre la recherche pour une entreprise sur les plateformes demandées.
        Respecte la stratégie configurée (hybrid, website_only, ddg_only).
        """
        all_results: Dict[str, List[ValidationResult]] = {
            p: [] for p in platforms_to_search
        }

        # Étape 1 : Inspection du site officiel (si disponible)
        if self.config.search_provider in ("hybrid", "website_only"):
            websites = self._extract_company_websites(company_data)
            if websites:
                logger.info(f"Analyse des sites officiels : {websites}")
                site_results = self.extract_from_official_website(websites, company_data)
                for p in platforms_to_search:
                    if site_results.get(p):
                        all_results[p].extend(site_results[p])

        # Étape 2 : Moteur de recherche pour les plateformes non complétées
        if self.config.search_provider in ("hybrid", "ddg_only"):
            for p in platforms_to_search:
                if not all_results[p]:
                    logger.debug(f"Recherche moteur pour {p}...")
                    found = self.search_platform(company_data, p)
                    all_results[p].extend(found)

        return all_results

    @staticmethod
    def _extract_company_websites(company_data: Dict[str, Any]) -> List[str]:
        """Extrait toutes les URL de site web potentielles présentes dans le document."""
        candidates: List[str] = []

        for key in ("link", "website", "url", "site_web", "app_url", "source_url"):
            val = company_data.get(key)
            if val and isinstance(val, str) and ("http://" in val or "https://" in val or "." in val):
                if "zefix.admin.ch" not in val and "infogreffe" not in val:
                    candidates.append(val)

        alt_urls = company_data.get("alternative_urls")
        if isinstance(alt_urls, list):
            for u in alt_urls:
                if isinstance(u, str) and u:
                    candidates.append(u)

        return list(dict.fromkeys(candidates))
