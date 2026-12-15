"""
Module de gestion et de sécurisation des interactions avec MongoDB.
RÈGLE ABSOLUE DE SÉCURITÉ :
Ce module n'autorise des écritures QUE ET UNIQUEMENT sur les 3 tableaux suivants :
- social_media_profiles.facebook
- social_media_profiles.instagram
- social_media_profiles.youtube
(ou attributes.social_media_profiles.<plateforme> selon le schéma du document).

Toute tentative de modification d'un autre champ, d'insertion ou de suppression de document
déclenche une exception bloquante immédiate (SecurityViolationError).
"""

import logging
import time
from typing import Optional, List, Dict, Any, Generator, Tuple
from bson import ObjectId
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.errors import AutoReconnect, ConnectionFailure, NetworkTimeout, ServerSelectionTimeoutError

from config import AppConfig, ALLOWED_PLATFORMS, PROTECTED_PLATFORMS, MAX_URLS_PER_PLATFORM, mask_mongo_uri
from url_verifier import canonical_url_key

logger = logging.getLogger("social_media.mongodb")


class SecurityViolationError(Exception):
    """Exception levée en cas de tentative de violation des consignes de sécurité MongoDB."""
    pass


class MongoDBService:
    """Service d'accès à MongoDB avec verrous stricts de sécurité."""

    def __init__(self, config: AppConfig):
        self.config = config
        self._client: Optional[MongoClient] = None
        self._collection: Optional[Collection] = None

    def connect(self) -> None:
        """Établit la connexion à la base MongoDB avec masquage de sécurité."""
        if self._client is not None:
            return

        safe_uri = mask_mongo_uri(self.config.mongodb_uri)
        logger.info(f"Connexion sécurisée à MongoDB : {safe_uri}")

        try:
            self._client = MongoClient(
                self.config.mongodb_uri,
                serverSelectionTimeoutMS=15000,
                connectTimeoutMS=15000,
                socketTimeoutMS=120000
            )
            # Test ping
            self._client.admin.command("ping")
            db = self._client[self.config.db_name]
            self._collection = db[self.config.collection_name]
            logger.info(
                f"Connexion réussie : Base={self.config.db_name}, Collection={self.config.collection_name}"
            )
        except Exception as e:
            logger.error(f"Échec de la connexion MongoDB ({safe_uri}): {e}")
            raise

    def close(self) -> None:
        """Ferme la connexion proprement."""
        if self._client:
            self._client.close()
            self._client = None
            self._collection = None
            logger.info("Connexion MongoDB fermée.")

    @property
    def collection(self) -> Collection:
        """Retourne la collection active en garantissant la connexion."""
        if self._collection is None:
            self.connect()
        return self._collection

    # --------------------------------------------------------------------------
    # LECTURE ET EXTRACTION NORMALISÉE
    # --------------------------------------------------------------------------
    def count_total_companies(self, filter_query: Optional[Dict[str, Any]] = None) -> int:
        """Compte le nombre de documents correspondant au filtre."""
        if not filter_query:
            return self.collection.estimated_document_count()
        return self.collection.count_documents(filter_query)

    def stream_companies(
        self,
        filter_query: Optional[Dict[str, Any]] = None,
        limit: Optional[int] = None,
        skip: int = 0,
        after_id: Optional[Any] = None,
        page_size: int = 100
    ) -> Generator[Dict[str, Any], None, None]:
        """Itère sur les entreprises par pagination déterministe (_id) avec reprise et reconnexion automatique."""
        base_query: Dict[str, Any] = dict(filter_query) if filter_query else {}
        page_size = max(1, int(page_size))
        remaining_skip = max(0, int(skip)) if after_id is None else 0

        last_id: Optional[Any] = None
        if after_id is not None:
            if isinstance(after_id, str) and ObjectId.is_valid(after_id):
                last_id = ObjectId(after_id)
            else:
                last_id = after_id

        yielded = 0
        max_retries = 3

        while limit is None or yielded < limit:
            fetch_limit = page_size if limit is None else min(page_size, limit - yielded)
            if last_id is not None:
                if "_id" in base_query:
                    page_query: Dict[str, Any] = {"$and": [base_query, {"_id": {"$gt": last_id}}]}
                else:
                    page_query = {**base_query, "_id": {"$gt": last_id}}
            else:
                page_query = base_query

            batch: List[Dict[str, Any]] = []
            for attempt in range(1, max_retries + 1):
                try:
                    cursor = self.collection.find(page_query).sort("_id", 1)
                    if remaining_skip > 0:
                        cursor = cursor.skip(remaining_skip)
                    cursor = cursor.limit(fetch_limit).batch_size(fetch_limit)
                    batch = list(cursor)
                    remaining_skip = 0
                    break
                except (AutoReconnect, NetworkTimeout) as exc:
                    if attempt >= max_retries:
                        raise
                    logger.warning(
                        f"Perte temporaire de connexion lors du streaming MongoDB (tentative {attempt}/{max_retries}) : {exc}"
                    )
                    time.sleep(1.5 * attempt)

            if not batch:
                break

            for doc in batch:
                if "_id" in doc:
                    last_id = doc["_id"]
                yield doc
                yielded += 1
                if limit is not None and yielded >= limit:
                    break

    def find_by_id(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """Recherche une entreprise par son _id (ObjectId ou string) ou id d'enregistrement."""
        try:
            doc = self.collection.find_one({"_id": ObjectId(doc_id)})
            if doc:
                return doc
        except Exception:
            pass

        # Fallback recherche par _id textuel ou champ 'id'
        doc = self.collection.find_one({"_id": doc_id})
        if doc:
            return doc
        return self.collection.find_one({"id": doc_id})

    @staticmethod
    def extract_normalized_company_data(doc: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extrait de manière uniforme les informations essentielles de l'entreprise
        en gérant tant le schéma standard que le schéma imbriqué 'attributes'.
        """
        attrs = doc.get("attributes") if isinstance(doc.get("attributes"), dict) else {}

        # 1. Nom
        name = (
            attrs.get("name")
            or doc.get("companyName")
            or doc.get("name")
            or doc.get("nom")
            or ""
        )

        # 2. Site web
        link = attrs.get("link") or doc.get("website") or doc.get("url") or doc.get("site_web") or ""
        app_url = attrs.get("app_url") or ""
        source_url = attrs.get("source_url") or ""
        alt_urls = attrs.get("alternative_urls") or doc.get("alternative_urls") or []

        # 3. Adresse / Localisation
        address = attrs.get("address") if isinstance(attrs.get("address"), dict) else {}
        city = (
            address.get("city")
            or doc.get("city")
            or doc.get("ville")
            or ""
        )
        country = (
            address.get("country")
            or doc.get("country")
            or doc.get("pays")
            or ""
        )
        street = address.get("street_address") or doc.get("street") or ""

        # 4. Profils sociaux existants
        smp = (
            attrs.get("social_media_profiles")
            or doc.get("social_media_profiles")
            or {}
        )
        if not isinstance(smp, dict):
            smp = {}

        # 5. Détection du chemin racine pour la mise à jour
        is_nested_in_attributes = "attributes" in doc and isinstance(doc["attributes"], dict)
        path_prefix = "attributes.social_media_profiles" if is_nested_in_attributes else "social_media_profiles"

        return {
            "doc_id": doc.get("_id"),
            "id": doc.get("id"),
            "name": name,
            "link": link,
            "app_url": app_url,
            "source_url": source_url,
            "alternative_urls": alt_urls,
            "city": city,
            "country": country,
            "address": address,
            "street": street,
            "legal_form": attrs.get("legal_form") or doc.get("legal_form") or "",
            "industries": attrs.get("industries") or doc.get("industries") or {},
            "description": attrs.get("description") or doc.get("description") or "",
            "social_media_profiles": smp,
            "path_prefix": path_prefix,
            "raw_doc": doc
        }

    # --------------------------------------------------------------------------
    # MODIFICATIONS CIBLÉES ET STRICTEMENT VÉRIFIÉES
    # --------------------------------------------------------------------------
    def add_verified_urls(
        self,
        doc_id: Any,
        platform: str,
        new_urls: List[Any],
        path_prefix: str,
        existing_profiles: List[Dict[str, Any]],
        dry_run: bool = True,
        max_per_platform: int = MAX_URLS_PER_PLATFORM,
    ) -> Tuple[int, int]:
        """
        Ajoute une ou plusieurs URL vérifiées (avec leur score 0..100 pour Facebook,
        Instagram et YouTube) dans le tableau de la plateforme concernée.

        GARANTIES FORMELLES :
        1. La plateforme DOIT être parmi 'facebook', 'instagram', 'youtube'.
        2. Format inséré pour ces 3 plateformes : {"url": "<clean_url>", "score": <int 0..100>}.
        3. Dédoublonnage canonique strict (http/https, www/m, trailing /) entre existants et lot.
        4. Plafond strict : maximum `max_per_platform` (2) URL enregistrées par plateforme.
        5. En mode DRY_RUN, AUCUNE écriture n'est exécutée sur la base.
        6. Utilise exclusivement $push avec $each pour ajouter sans remplacer les données existantes.

        Retourne un tuple : (nombre_urls_ajoutees, nombre_doublons_evites)
        """
        # CONTRÔLE DE SÉCURITÉ N°1 : Plateforme autorisée uniquement
        if platform not in ALLOWED_PLATFORMS:
            raise SecurityViolationError(
                f"INTERDICTION STRICTE : La plateforme '{platform}' n'est pas autorisée. "
                f"Plateformes autorisées : {ALLOWED_PLATFORMS}"
            )

        # CONTRÔLE DE SÉCURITÉ N°2 : Protection des autres réseaux
        if platform in PROTECTED_PLATFORMS:
            raise SecurityViolationError(
                f"INTERDICTION STRICTE : La plateforme '{platform}' est strictement réservée et protégée."
            )

        # Liste des URLs déjà enregistrées (normalisées canoniquement) pour éviter les doublons
        existing_urls_norm = set()
        for item in existing_profiles:
            raw_existing = item.get("url", "") if isinstance(item, dict) else str(item)
            key = canonical_url_key(str(raw_existing))
            if key:
                existing_urls_norm.add(key)

        remaining_slots = max(0, max_per_platform - len(existing_urls_norm))
        duplicate_count = 0
        dedup_batch: Dict[str, Dict[str, Any]] = {}

        for item in new_urls:
            if isinstance(item, dict):
                raw_url = str(item.get("url", ""))
                raw_score = item.get("score")
            else:
                raw_url = str(item)
                raw_score = None

            cleaned = raw_url.strip()
            if not cleaned:
                continue
            key = canonical_url_key(cleaned)
            if not key:
                continue

            if key in existing_urls_norm:
                duplicate_count += 1
                logger.debug(f"Doublon ignoré ({platform}) : {cleaned}")
                continue

            entry: Dict[str, Any] = {"url": cleaned}
            if platform in ALLOWED_PLATFORMS and raw_score is not None:
                entry["score"] = max(0, min(100, int(raw_score)))

            if key in dedup_batch:
                duplicate_count += 1
                # Conserver le meilleur score en cas de doublon dans le même lot
                prev_score = dedup_batch[key].get("score", -1)
                curr_score = entry.get("score", -1)
                if curr_score > prev_score:
                    dedup_batch[key] = entry
                continue

            dedup_batch[key] = entry

        if remaining_slots <= 0 or not dedup_batch:
            if dedup_batch and remaining_slots <= 0:
                logger.debug(
                    f"Plafond atteint ({len(existing_urls_norm)}/{max_per_platform}) sur {platform} pour {doc_id}"
                )
            return 0, duplicate_count

        # Trier par score décroissant puis respecter strictement le plafond de 2 URL max
        candidate_entries = list(dedup_batch.values())
        candidate_entries.sort(key=lambda x: x.get("score", -1), reverse=True)
        urls_to_add = candidate_entries[:remaining_slots]

        if not urls_to_add:
            return 0, duplicate_count

        field_path = f"{path_prefix}.{platform}"

        # CONTRÔLE DE SÉCURITÉ N°3 : Le chemin cible doit pointer sur l'une des 3 plateformes
        if not any(field_path.endswith(f".{p}") for p in ALLOWED_PLATFORMS):
            raise SecurityViolationError(
                f"INTERDICTION STRICTE : Le chemin cible '{field_path}' ne cible pas Facebook, Instagram ou YouTube."
            )

        if dry_run:
            logger.info(
                f"[SIMULATION] Entreprise {doc_id} -> {field_path} : "
                f"Ajout simulé de {len(urls_to_add)} URL(s) : {[u['url'] for u in urls_to_add]}"
            )
            return len(urls_to_add), duplicate_count

        # Exécution RÉELLE ciblée avec $push / $each
        update_op = {
            "$push": {
                field_path: {
                    "$each": urls_to_add
                }
            }
        }

        try:
            result = self.collection.update_one({"_id": doc_id}, update_op)
            if result.modified_count > 0:
                logger.info(
                    f"[LIVE] Entreprise {doc_id} -> {field_path} : "
                    f"{len(urls_to_add)} URL(s) ajoutée(s) avec succès."
                )
                return len(urls_to_add), duplicate_count
            else:
                logger.warning(
                    f"Aucun document modifié pour l'ID {doc_id} (peut-être déjà à jour ou introuvable)."
                )
                return 0, duplicate_count
        except Exception as e:
            logger.error(f"Erreur lors de la mise à jour MongoDB pour {doc_id} ({field_path}): {e}")
            raise
