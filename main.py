"""
Point d'entrée principal du programme d'enrichissement Social Media (Facebook, Instagram, YouTube).
Permet le lancement en mode simulation (DRY_RUN) ou en mode réel (LIVE) avec des arguments CLI complets.
"""

import sys
import os
import signal
import argparse
import logging
from pathlib import Path
from typing import List, Optional

# Configuration du chemin d'import local
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from config import AppConfig, ALLOWED_PLATFORMS, BASE_DIR
from checkpoint_manager import CheckpointManager
from mongodb_service import MongoDBService
from search_service import SearchService
from url_verifier import URLVerifier
from report_manager import ReportManager
from processor import CompanyProcessor


def setup_logging(log_level: str) -> logging.Logger:
    """Configure les logs avec sortie console et fichier journal dans logs/."""
    logs_dir = BASE_DIR / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    numeric_level = getattr(logging, log_level, logging.INFO)

    # Format de log
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)-7s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # Handler fichier journal
    log_file = logs_dir / "enrichissement.log"
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)

    # Handler console
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)

    # Logger racine
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    root_logger.handlers.clear()
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    return logging.getLogger("social_media.main")


def parse_arguments() -> argparse.Namespace:
    """Parse et valide les arguments de la ligne de commande."""
    parser = argparse.ArgumentParser(
        description="Système d'identification, vérification et enrichissement des URL Facebook, Instagram et YouTube dans MongoDB.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemples d'utilisation :
  python main.py --dry-run --limit 10
  python main.py --dry-run --company-name "Nestlé"
  python main.py --dry-run --company-id "6afc0d3c4fd8a6a65c28a878"
  python main.py --live --limit 5 --confirm
        """
    )

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        help="Force le mode SIMULATION (aucune écriture en base, affichage détaillé)."
    )
    mode_group.add_argument(
        "--live",
        action="store_true",
        default=False,
        help="Active le mode d'écriture RÉELLE dans MongoDB."
    )

    parser.add_argument(
        "--confirm",
        action="store_true",
        default=False,
        help="Confirmation explicite requise pour exécuter en mode réel (--live)."
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Nombre maximal d'entreprises à traiter."
    )

    parser.add_argument(
        "--skip",
        type=int,
        default=0,
        help="Nombre d'entreprises à sauter au début (pagination)."
    )

    parser.add_argument(
        "--company-name",
        type=str,
        default=None,
        help="Traite une entreprise spécifique via son nom."
    )

    parser.add_argument(
        "--company-id",
        type=str,
        default=None,
        help="Traite une entreprise spécifique via son identifiant MongoDB (_id ou id)."
    )

    parser.add_argument(
        "--platform",
        choices=["all", "facebook", "instagram", "youtube"],
        default="all",
        help="Cible une plateforme spécifique ou toutes les 3 (défaut: all)."
    )

    parser.add_argument(
        "--search-even-if-present",
        action="store_true",
        default=False,
        help="Effectue la recherche même si la plateforme possède déjà des URL (pour profils supplémentaires)."
    )

    parser.add_argument(
        "--provider",
        choices=["hybrid", "website_only", "ddg_only"],
        default=None,
        help="Stratégie de recherche (hybrid, website_only, ddg_only). Surcharge SEARCH_PROVIDER du .env."
    )

    parser.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="Reprend automatiquement le traitement à partir du dernier checkpoint sauvegardé."
    )

    parser.add_argument(
        "--reset-checkpoint",
        action="store_true",
        default=False,
        help="Réinitialise le checkpoint du mode courant avant de démarrer."
    )

    return parser.parse_args()


def _install_signal_handlers() -> None:
    """Convertit SIGTERM en KeyboardInterrupt pour sauvegarder proprement la progression avant arrêt."""
    def _handle_stop(signum, frame):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGINT, signal.default_int_handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)


def main():
    args = parse_arguments()

    # Chargement de la configuration
    try:
        config = AppConfig.from_env()
    except Exception as e:
        print(f"[ERREUR CRITIQUE] Impossible de charger la configuration : {e}")
        sys.exit(1)

    # Détermination du mode d'exécution
    if args.live:
        if not args.confirm:
            print("\n[ATTENTION SÉCURITÉ] Vous avez demandé le mode --live sans le drapeau --confirm.")
            print("Pour appliquer des modifications réelles sur la base de données, confirmez :")
            try:
                reponse = input("Voulez-vous réellement modifier MongoDB ? (oui/non) : ").strip().lower()
                if reponse not in ("oui", "o", "yes", "y"):
                    print("Exécution annulée. Basculement sécurisé en mode simulation (DRY_RUN).")
                    config.dry_run = True
                else:
                    config.dry_run = False
            except (KeyboardInterrupt, EOFError):
                print("\nAnnulé par l'utilisateur. Basculement en DRY_RUN.")
                config.dry_run = True
        else:
            config.dry_run = False
    elif args.dry_run is not None:
        config.dry_run = args.dry_run

    if args.provider:
        config.search_provider = args.provider

    _install_signal_handlers()

    # Initialisation du logger
    logger = setup_logging(config.log_level)

    checkpoint_mode = "dry_run" if config.dry_run else "live"
    checkpoint = CheckpointManager(BASE_DIR / "checkpoints", mode=checkpoint_mode)
    if args.reset_checkpoint:
        checkpoint.reset()
        has_checkpoint = False
    else:
        has_checkpoint = checkpoint.load()

    resume_after_id: Optional[str] = None
    if args.resume and has_checkpoint and checkpoint.last_processed_id:
        resume_after_id = checkpoint.last_processed_id

    logger.info("=" * 70)
    logger.info("  DÉMARRAGE DU PROGRAMME D'ENRICHISSEMENT SOCIAL MEDIA")
    logger.info(f"  Emplacement projet : {BASE_DIR}")
    logger.info(f"  Mode d'exécution   : {'[SIMULATION - DRY_RUN]' if config.dry_run else '[LIVE - ÉCRITURE ACTIVE]'}")
    logger.info(f"  Provider recherche : {config.search_provider}")
    if args.resume:
        if resume_after_id:
            logger.info(
                f"  Reprise (Resume)   : ACTIVE (après ID={resume_after_id}, "
                f"déjà traitées={checkpoint.processed_count})"
            )
        else:
            logger.info("  Reprise (Resume)   : ACTIVE (aucun checkpoint précédent trouvé, démarrage initial)")
    logger.info(f"  Base MongoDB       : {config.db_name}")
    logger.info(f"  Collection         : {config.collection_name}")
    logger.info(f"  Plateformes        : Facebook, Instagram, YouTube UNIQUEMENT")
    logger.info("=" * 70)

    # Initialisation des services
    mongo_service = MongoDBService(config)
    verifier = URLVerifier(confidence_threshold=config.confidence_threshold)
    search_service = SearchService(config, verifier=verifier)
    reports_dir = BASE_DIR / "reports"
    report_manager = ReportManager(output_dir=reports_dir)
    processor = CompanyProcessor(
        config=config,
        mongo_service=mongo_service,
        search_service=search_service,
        verifier=verifier,
        report_manager=report_manager
    )

    try:
        mongo_service.connect()
    except Exception as e:
        logger.error(f"Arrêt immédiat : impossible de se connecter à MongoDB : {e}")
        sys.exit(1)

    # Détermination des plateformes cibles
    if args.platform == "all":
        target_platforms = list(ALLOWED_PLATFORMS)
    else:
        target_platforms = [args.platform]

    # Récupération des documents à traiter
    companies_cursor = None

    if args.company_id:
        doc = mongo_service.find_by_id(args.company_id)
        if not doc:
            logger.error(f"Entreprise introuvable avec l'ID : {args.company_id}")
            sys.exit(1)
        companies_to_process = [doc]
    elif args.company_name:
        # Recherche par nom dans attributes.name ou companyName
        query = {
            "$or": [
                {"attributes.name": {"$regex": args.company_name, "$options": "i"}},
                {"companyName": {"$regex": args.company_name, "$options": "i"}},
                {"name": {"$regex": args.company_name, "$options": "i"}}
            ]
        }
        companies_to_process = list(mongo_service.stream_companies(
            filter_query=query,
            limit=args.limit or 10
        ))
        if not companies_to_process:
            logger.warning(f"Aucune entreprise trouvée avec le nom : '{args.company_name}'")
            sys.exit(0)
    else:
        total_in_db = mongo_service.count_total_companies()
        logger.info(f"Total entreprises dans la collection '{config.collection_name}' : {total_in_db}")
        if args.resume and resume_after_id and args.skip:
            logger.info("Option --skip ignorée en mode --resume (reprise directe par curseur _id).")
        companies_to_process = mongo_service.stream_companies(
            limit=args.limit,
            skip=0 if resume_after_id else args.skip,
            after_id=resume_after_id,
        )

    # Traitement des entreprises
    processed_count = 0
    interrupted = False
    is_targeted_run = bool(args.company_id or args.company_name)
    try:
        for doc in companies_to_process:
            doc_id = doc.get("_id")
            if args.resume and doc_id is not None and checkpoint.is_processed(doc_id):
                logger.debug(f"Entreprise {doc_id} déjà enregistrée dans le checkpoint -> ignorée.")
                continue

            processor.process_company(
                doc=doc,
                target_platforms=target_platforms,
                search_even_if_present=args.search_even_if_present
            )
            processed_count += 1

            if doc_id is not None:
                company_info = mongo_service.extract_normalized_company_data(doc)
                checkpoint.mark_processed(
                    doc_id=doc_id,
                    company_name=company_info.get("name", ""),
                    provider=config.search_provider,
                    advance_cursor=not is_targeted_run,
                )

    except KeyboardInterrupt:
        interrupted = True
        checkpoint.mark_status("INTERRUPTED")
        logger.warning(
            f"\nInterruption manuelle détectée. Progression sauvegardée "
            f"(dernier ID: {checkpoint.last_processed_id}). Génération du rapport intermédiaire..."
        )
    except Exception as e:
        interrupted = True
        checkpoint.mark_status("INTERRUPTED")
        logger.critical(f"Erreur inattendue durant le traitement : {e}", exc_info=True)
    finally:
        if not interrupted and not is_targeted_run:
            if args.limit is not None and processed_count >= args.limit:
                checkpoint.mark_status("IN_PROGRESS")
            else:
                checkpoint.mark_status("COMPLETED")
        # Déconnexion propre
        mongo_service.close()

    # Génération et affichage du bilan final
    report_text = report_manager.generate_final_report(dry_run=config.dry_run)
    print("\n" + report_text)


if __name__ == "__main__":
    main()
