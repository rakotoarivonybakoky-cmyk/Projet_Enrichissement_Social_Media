"""
Module d'orchestration du traitement des entreprises.
Relie l'extraction MongoDB, la découverte de profils, la vérification rigoureuse
et l'insertion ciblée dans les 3 tableaux autorisés.
"""

import logging
from typing import Dict, List, Any, Optional

from config import AppConfig, ALLOWED_PLATFORMS, MAX_URLS_PER_PLATFORM
from mongodb_service import MongoDBService
from search_service import SearchService
from url_verifier import URLVerifier, ValidationResult, canonical_url_key
from report_manager import ReportManager

logger = logging.getLogger("social_media.processor")


class CompanyProcessor:
    """Orchestrateur du flux de recherche, vérification et mise à jour."""

    def __init__(
        self,
        config: AppConfig,
        mongo_service: MongoDBService,
        search_service: SearchService,
        verifier: URLVerifier,
        report_manager: ReportManager
    ):
        self.config = config
        self.mongo_service = mongo_service
        self.search_service = search_service
        self.verifier = verifier
        self.report = report_manager

    def process_company(
        self,
        doc: Dict[str, Any],
        target_platforms: Optional[List[str]] = None,
        search_even_if_present: bool = False
    ) -> Dict[str, Any]:
        """
        Traite une entreprise unique de façon rigoureusement indépendante pour chaque réseau social.

        Règles de gestion :
        - Conserve intégralement les URL déjà présentes.
        - Identifie les plateformes à enrichir (vides ou recherche de profils supplémentaires).
        - Exécute les vérifications automatiques multi-rubriques.
        - Ajoute les nouvelles URL fiables dans MongoDB (ou simulation si dry_run=True).
        """
        company_data = self.mongo_service.extract_normalized_company_data(doc)
        company_name = company_data["name"]
        doc_id = company_data["doc_id"]

        self.report.log_company_start(company_name, doc_id)
        logger.info(f"--- Traitement entreprise : '{company_name}' (ID: {doc_id}) ---")

        # Sélection des plateformes à traiter
        platforms = [p for p in (target_platforms or ALLOWED_PLATFORMS) if p in ALLOWED_PLATFORMS]

        # 1. Analyse des URL existantes
        existing_smp = company_data["social_media_profiles"]
        platforms_to_search: List[str] = []

        for p in platforms:
            existing_list = existing_smp.get(p, [])
            if not isinstance(existing_list, list):
                existing_list = []

            # Enregistrement des URL existantes conservées
            if existing_list:
                self.report.record_already_present(p, len(existing_list))
                logger.debug(f"Plateforme {p} : {len(existing_list)} profil(s) déjà présent(s) conservé(s).")
                if search_even_if_present and len(existing_list) < MAX_URLS_PER_PLATFORM:
                    platforms_to_search.append(p)
            else:
                platforms_to_search.append(p)

        if not platforms_to_search:
            logger.info(f"Toutes les plateformes cibles sont déjà renseignées pour '{company_name}'.")
            return {"status": "SKIPPED", "reason": "ALL_PLATFORMS_ALREADY_PRESENT"}

        # 2. Recherche des candidats
        logger.info(f"Recherche lancée pour : {platforms_to_search}")
        search_results = self.search_service.search_candidates_for_company(
            company_data,
            platforms_to_search
        )

        company_summary = {
            "name": company_name,
            "doc_id": str(doc_id),
            "added": {},
            "rejected": {},
            "already_present": {}
        }

        # 3. Traitement indépendant par plateforme
        for p in platforms_to_search:
            candidates: List[ValidationResult] = search_results.get(p, [])
            existing_list = existing_smp.get(p, [])
            if not isinstance(existing_list, list):
                existing_list = []

            self.report.record_found(p, len(candidates))

            if not candidates:
                logger.info(f"[{p.upper()}] Aucun profil fiable trouvé pour '{company_name}'. Tableau laissé vide/intact.")
                self.report.add_audit_entry(
                    company_name=company_name,
                    platform=p,
                    urls_found=[],
                    status="NO_PROFILE_FOUND",
                    reasons=["Aucun résultat conforme trouvé lors de l'investigation"]
                )
                continue

            verified_by_key: Dict[str, Dict[str, Any]] = {}
            rejected_entries: List[Dict[str, Any]] = []
            local_dups = 0

            for cand in candidates:
                if cand.is_valid and cand.clean_url:
                    score_int = max(0, min(100, int(cand.confidence_score)))
                    key = canonical_url_key(cand.clean_url)
                    if key in verified_by_key:
                        local_dups += 1
                        if score_int > verified_by_key[key]["score"]:
                            verified_by_key[key] = {"url": cand.clean_url, "score": score_int}
                        continue
                    verified_by_key[key] = {"url": cand.clean_url, "score": score_int}
                    self.report.add_audit_entry(
                        company_name=company_name,
                        platform=p,
                        urls_found=[cand.clean_url],
                        status="ACCEPTED",
                        confidence_score=score_int,
                        clean_urls_added=[cand.clean_url],
                        reasons=cand.reasons_accepted
                    )
                else:
                    primary_reason = cand.reasons_rejected[0] if cand.reasons_rejected else "Non conforme"
                    self.report.record_rejected(p, primary_reason)

                    # Si le score est intermédiaire (entre 35 et le seuil 50), noter pour vérification manuelle
                    if 35 <= cand.confidence_score < self.verifier.min_score_threshold:
                        self.report.record_manual_review(p)

                    rejected_entries.append({
                        "url": cand.clean_url or "URL_INVALIDE",
                        "score": cand.confidence_score,
                        "reasons": cand.reasons_rejected
                    })

                    self.report.add_audit_entry(
                        company_name=company_name,
                        platform=p,
                        urls_found=[cand.clean_url] if cand.clean_url else [],
                        status="REJECTED",
                        confidence_score=cand.confidence_score,
                        reasons=cand.reasons_rejected
                    )

            # Tri décroissant par score puis plafonnement à MAX_URLS_PER_PLATFORM (2 max au total)
            remaining_slots = max(0, MAX_URLS_PER_PLATFORM - len(existing_list))
            verified_items: List[Dict[str, Any]] = sorted(
                verified_by_key.values(), key=lambda x: x["score"], reverse=True
            )[:remaining_slots]

            # 4. Enregistrement ciblé dans MongoDB
            if verified_items:
                added_count, dup_count = self.mongo_service.add_verified_urls(
                    doc_id=doc_id,
                    platform=p,
                    new_urls=verified_items,
                    path_prefix=company_data["path_prefix"],
                    existing_profiles=existing_list,
                    dry_run=self.config.dry_run
                )
                self.report.record_added(p, added_count)
                self.report.record_duplicates_avoided(p, dup_count + local_dups)
                company_summary["added"][p] = added_count
            else:
                if local_dups:
                    self.report.record_duplicates_avoided(p, local_dups)
                company_summary["added"][p] = 0

            company_summary["rejected"][p] = len(rejected_entries)

        return company_summary
