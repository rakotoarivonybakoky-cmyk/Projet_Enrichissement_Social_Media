"""
Script de nettoyage des liens incorrects dans MongoDB.
===========================================================
Ce script identifie et supprime (via $pull) les entrées invalides dans les tableaux
attributes.social_media_profiles.{facebook|instagram|youtube} de la collection big_data.

Critères de suppression :
 1. URL qui n'est PAS une vraie URL HTTP(S) : ex. "Non disponible", "", None
 2. URL de profil Facebook personnel détecté :
    - slug qui correspond au pattern "initiale.nom" (ex: j.kusterschweizer)
    - slug qui contient un point suivi de chiffres à la fin (ex: kym.ag.5)
 3. URL YouTube qui retourne HTTP 404 (page inexistante)
 4. URL Facebook qui affiche "This content isn't available" (page supprimée)
 5. Toute URL dont le domaine ne correspond pas à la plateforme
    (ex: instagram.com dans facebook[], facebook.com dans youtube[])

Modes :
  python clean_bad_links.py --dry-run    → affiche ce qui serait supprimé (défaut)
  python clean_bad_links.py --live       → suppression réelle en base

Usage :
  cd F:\\Projet_Enrichissement_Social_Media
  venv\Scripts\activate
  python clean_bad_links.py --dry-run
  python clean_bad_links.py --live
"""

import argparse
import logging
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import primp
from dotenv import load_dotenv
from pymongo import MongoClient, UpdateOne
from pymongo.collection import Collection

# ---------------------------------------------------------------------------
# Configuration de base
# ---------------------------------------------------------------------------
load_dotenv()

from config import AppConfig, mask_mongo_uri  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("clean_bad_links")

PLATFORMS = ["facebook", "instagram", "youtube"]

# Domaines attendus pour chaque plateforme
EXPECTED_DOMAINS: Dict[str, List[str]] = {
    "facebook":  ["facebook.com", "fb.com", "fb.watch"],
    "instagram": ["instagram.com"],
    "youtube":   ["youtube.com", "youtu.be"],
}

# Patterns de profils Facebook personnels à rejeter
RE_PERSONAL_FB_INITIALE = re.compile(r"^[a-z]\.[a-z]{3,}$")        # j.kusterschweizer
RE_PERSONAL_FB_TRAILING_DIGIT = re.compile(r"\.\d+$")               # kym.ag.5  → se termine par .N

# Timeout pour les vérifications HTTP (secondes)
HTTP_TIMEOUT = 12
HTTP_RETRIES = 2


# ---------------------------------------------------------------------------
# Helpers URL
# ---------------------------------------------------------------------------

def is_valid_http_url(url: Any) -> bool:
    """Renvoie True uniquement si url est une chaîne commençant par http(s)://."""
    if not isinstance(url, str):
        return False
    url = url.strip()
    return url.startswith("http://") or url.startswith("https://")


def extract_slug(url: str) -> str:
    """Extrait le dernier segment significatif du chemin de l'URL."""
    path = url.rstrip("/").split("?")[0].split("#")[0]
    parts = [p for p in path.split("/") if p]
    return parts[-1] if parts else ""


def belongs_to_platform_domain(url: str, platform: str) -> bool:
    """Vérifie que l'URL appartient bien au domaine de la plateforme attendue."""
    url_lower = url.lower()
    expected = EXPECTED_DOMAINS.get(platform, [])
    return any(d in url_lower for d in expected)


def is_facebook_personal_profile(url: str) -> bool:
    """
    Heuristique : détecte les profils personnels Facebook à rejeter.
    Exemples rejetés : j.kusterschweizer (initiale.nom), kym.ag.5 (.N final)
    """
    slug = extract_slug(url).lower().split("?")[0]
    if RE_PERSONAL_FB_TRAILING_DIGIT.search(slug):
        logger.debug(f"  → Profil personnel détecté (chiffre final) : {slug}")
        return True
    if RE_PERSONAL_FB_INITIALE.match(slug):
        logger.debug(f"  → Profil personnel détecté (initiale.nom) : {slug}")
        return True
    return False


# ---------------------------------------------------------------------------
# Vérification HTTP live (primp)
# ---------------------------------------------------------------------------

def _get_primp_client() -> primp.Client:
    return primp.Client(
        impersonate="random",
        impersonate_os="random",
        timeout=HTTP_TIMEOUT,
        follow_redirects=True,
        verify=False,
    )


def check_url_live(url: str, platform: str) -> Tuple[bool, str]:
    """
    Vérifie qu'une URL est réellement accessible et valide en ligne.
    Retourne (est_valide, raison_rejet).
    """
    for attempt in range(1, HTTP_RETRIES + 1):
        try:
            client = _get_primp_client()
            resp = client.get(url)
            status = resp.status_code

            if platform == "youtube":
                if status == 404:
                    return False, f"YouTube 404 (page inexistante) : {url}"
                if status >= 200 and status < 400:
                    return True, ""
                return False, f"YouTube HTTP {status} : {url}"

            if platform == "facebook":
                if status == 404:
                    return False, f"Facebook 404 : {url}"
                # Vérifier le contenu (page supprimée / indisponible)
                html = resp.text if hasattr(resp, "text") else ""
                if "This content isn't available" in html or "content_not_available" in html:
                    return False, f"Facebook page supprimée/indisponible : {url}"
                if status >= 200 and status < 400:
                    return True, ""
                return False, f"Facebook HTTP {status} : {url}"

            if platform == "instagram":
                if status == 404:
                    return False, f"Instagram 404 : {url}"
                if status >= 200 and status < 400:
                    return True, ""
                return False, f"Instagram HTTP {status} : {url}"

            # Générique
            if 200 <= status < 400:
                return True, ""
            return False, f"HTTP {status} : {url}"

        except Exception as e:
            if attempt < HTTP_RETRIES:
                logger.debug(f"  Tentative {attempt} échouée pour {url} : {e} — retry...")
                time.sleep(2)
            else:
                # En cas de timeout réseau répété → on garde le lien par précaution
                logger.warning(f"  Timeout réseau ({HTTP_RETRIES} tentatives) pour {url} → conservé par précaution")
                return True, ""  # on ne supprime pas si on ne peut pas vérifier

    return True, ""


# ---------------------------------------------------------------------------
# Analyse d'un tableau de profils
# ---------------------------------------------------------------------------

def analyze_profile_array(
    urls_in_db: List[Any],
    platform: str,
    check_live: bool = False,
) -> Tuple[List[str], List[str]]:
    """
    Analyse le tableau de profils d'une plateforme.
    Retourne (urls_a_supprimer, urls_a_conserver).
    """
    to_remove: List[str] = []
    to_keep: List[str] = []

    for entry in urls_in_db:
        url = entry.get("url", "") if isinstance(entry, dict) else str(entry)

        # Règle 1 : pas une vraie URL HTTP
        if not is_valid_http_url(url):
            to_remove.append(url)
            logger.debug(f"  INVALIDE (pas HTTP) [{platform}] : '{url}'")
            continue

        # Règle 2 : domaine ne correspond pas à la plateforme
        if not belongs_to_platform_domain(url, platform):
            to_remove.append(url)
            logger.debug(f"  INVALIDE (mauvais domaine) [{platform}] : '{url}'")
            continue

        # Règle 3 : profil Facebook personnel
        if platform == "facebook" and is_facebook_personal_profile(url):
            to_remove.append(url)
            logger.debug(f"  INVALIDE (profil perso FB) : '{url}'")
            continue

        # Règle 4 : vérification live (si demandée)
        if check_live:
            valid, reason = check_url_live(url, platform)
            if not valid:
                to_remove.append(url)
                logger.debug(f"  INVALIDE (live) : {reason}")
                continue

        to_keep.append(url)

    return to_remove, to_keep


# ---------------------------------------------------------------------------
# Connexion et nettoyage principal
# ---------------------------------------------------------------------------

def build_pull_operations(
    doc: Dict[str, Any],
    check_live: bool,
) -> Optional[Tuple[Any, Dict, List[str]]]:
    """
    Pour un document donné, détermine les opérations $pull nécessaires.
    Retourne (doc_id, pull_op, descriptions) ou None si rien à faire.
    """
    attrs = doc.get("attributes", {}) or {}
    smp = attrs.get("social_media_profiles", {}) or {}
    doc_name = attrs.get("name", str(doc.get("_id", "?")))

    pull_ops: Dict[str, Any] = {}
    descriptions: List[str] = []

    for platform in PLATFORMS:
        profiles = smp.get(platform, [])
        if not profiles:
            continue

        to_remove, to_keep = analyze_profile_array(profiles, platform, check_live)

        for bad_url in to_remove:
            field = f"attributes.social_media_profiles.{platform}"
            # $pull retire les objets {"url": bad_url} ET les chaînes nues
            if field not in pull_ops:
                pull_ops[field] = {"$in": []}
            # On construit une liste de valeurs à retirer (objets ET chaînes)
            descriptions.append(f"[{platform}] SUPPRIMER: '{bad_url}'")

    if not descriptions:
        return None

    # Construire l'opération $pull pour chaque champ affecté
    final_pull: Dict[str, Any] = {}
    for platform in PLATFORMS:
        profiles = smp.get(platform, [])
        if not profiles:
            continue
        to_remove, _ = analyze_profile_array(profiles, platform, check_live)
        if to_remove:
            field = f"attributes.social_media_profiles.{platform}"
            # Retire à la fois les objets {"url": x} et les chaînes brutes x
            final_pull[field] = {
                "$in": [{"url": u} for u in to_remove] + to_remove
            }

    return doc.get("_id"), final_pull, descriptions


def run_cleanup(collection: Collection, dry_run: bool, check_live: bool, page_size: int = 200):
    """
    Parcourt tous les documents ayant au moins un profil social non-vide
    et supprime les entrées invalides.

    Stratégie : pagination par _id croissant (keyset pagination).
    Chaque page fait une requête courte et indépendante → évite WinError 10054
    causé par les connexions longues avec getMore sur connexion instable.
    """
    # Filtre de base : documents ayant au moins une plateforme non vide
    base_filter = {
        "$or": [
            {f"attributes.social_media_profiles.{p}": {"$ne": [], "$exists": True}}
            for p in PLATFORMS
        ]
    }

    total = collection.count_documents(base_filter)
    logger.info(f"Documents avec profils sociaux non-vides : {total}")
    logger.info(f"Mode : {'DRY-RUN (simulation)' if dry_run else 'LIVE (écriture réelle)'}")
    logger.info(f"Vérification live HTTP : {'OUI' if check_live else 'NON'}")
    logger.info(f"Taille de page : {page_size} documents")
    logger.info("=" * 60)

    docs_scanned = 0
    docs_to_clean = 0
    total_bad_urls = 0
    bulk_ops: List[UpdateOne] = []
    report_lines: List[str] = []
    last_id = None  # curseur de pagination keyset

    while True:
        # Construction de la requête de page
        page_filter = dict(base_filter)
        if last_id is not None:
            page_filter = {"$and": [base_filter, {"_id": {"$gt": last_id}}]}

        # Requête courte et indépendante — batch_size = page_size pour zéro getMore
        page_docs = list(
            collection.find(
                page_filter,
                {
                    "_id": 1,
                    "attributes.name": 1,
                    "attributes.social_media_profiles": 1,
                },
            )
            .sort("_id", 1)
            .limit(page_size)
            .batch_size(page_size)   # 1 seul aller-retour réseau par page, pas de getMore
        )

        if not page_docs:
            break  # toutes les pages traitées

        for doc in page_docs:
            last_id = doc["_id"]
            docs_scanned += 1

            result = build_pull_operations(doc, check_live)
            if result is None:
                continue

            doc_id, pull_op, descriptions = result
            attrs = doc.get("attributes", {}) or {}
            doc_name = attrs.get("name", str(doc_id))

            docs_to_clean += 1
            total_bad_urls += len(descriptions)

            for desc in descriptions:
                line = f"[{doc_name}] {desc}"
                report_lines.append(line)
                logger.info(f"  {line}")

            if not dry_run:
                bulk_ops.append(UpdateOne({"_id": doc_id}, {"$pull": pull_op}))

        # Flush les opérations d'écriture après chaque page
        if not dry_run and bulk_ops:
            collection.bulk_write(bulk_ops, ordered=False)
            logger.info(f"  → {len(bulk_ops)} suppression(s) envoyée(s) (page traitée).")
            bulk_ops.clear()

        logger.info(f"  [Progression] {docs_scanned}/{total} documents analysés...")

    logger.info("=" * 60)
    logger.info("RÉSUMÉ :")
    logger.info(f"  Documents analysés     : {docs_scanned}")
    logger.info(f"  Documents à nettoyer   : {docs_to_clean}")
    logger.info(f"  URLs invalides trouvées: {total_bad_urls}")
    if dry_run:
        logger.info("  AUCUNE écriture effectuée (mode DRY-RUN)")
    else:
        logger.info(f"  URLs supprimées en base: {total_bad_urls}")

    if report_lines:
        report_path = r"F:\Projet_Enrichissement_Social_Media\reports\cleanup_report.txt"
        import os
        os.makedirs(os.path.dirname(report_path), exist_ok=True)
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(f"{'DRY-RUN' if dry_run else 'LIVE'} — Rapport nettoyage liens invalides\n")
            f.write("=" * 60 + "\n")
            for line in report_lines:
                f.write(line + "\n")
        logger.info(f"  Rapport écrit : {report_path}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Nettoyage des liens incorrects dans MongoDB (big_data)."
    )
    mode_grp = parser.add_mutually_exclusive_group()
    mode_grp.add_argument(
        "--dry-run", action="store_true", default=True,
        help="Simulation uniquement (défaut — aucune écriture)."
    )
    mode_grp.add_argument(
        "--live", action="store_true",
        help="Écriture réelle dans MongoDB."
    )
    parser.add_argument(
        "--check-live", action="store_true", default=False,
        help="Vérifier chaque URL en ligne (HTTP). Plus lent mais plus précis."
    )
    args = parser.parse_args()

    dry_run = not args.live

    config = AppConfig.from_env()
    safe_uri = mask_mongo_uri(config.mongodb_uri)
    logger.info(f"Connexion : {safe_uri}")

    client = MongoClient(
        config.mongodb_uri,
        serverSelectionTimeoutMS=15000,
        connectTimeoutMS=15000,
        socketTimeoutMS=300000,  # 5 minutes — itération longue sur 5890 docs
    )
    client.admin.command("ping")
    logger.info("Connexion MongoDB OK.")

    db = client[config.db_name]
    collection = db[config.collection_name]

    try:
        run_cleanup(collection, dry_run=dry_run, check_live=args.check_live)
    finally:
        client.close()
        logger.info("Connexion fermée.")


if __name__ == "__main__":
    main()
