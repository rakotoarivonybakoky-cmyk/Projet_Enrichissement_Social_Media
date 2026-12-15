"""
Module de configuration centralisée pour le projet d'enrichissement Social Media.
Charge les paramètres depuis le fichier .env et applique des valeurs par défaut sécurisées.
Masque systématiquement les identifiants sensibles lors de l'affichage.
"""

import os
import re
from pathlib import Path
from dataclasses import dataclass
from typing import Set, Tuple
from dotenv import load_dotenv

# Chemin de base du projet
BASE_DIR = Path(__file__).resolve().parent

# Chargement du fichier .env local
ENV_FILE = BASE_DIR / ".env"
if ENV_FILE.exists():
    load_dotenv(dotenv_path=ENV_FILE)
else:
    load_dotenv()


def mask_mongo_uri(uri: str) -> str:
    """
    Masque le mot de passe dans l'URI MongoDB pour sécuriser les logs.
    Exemple : mongodb://user:pass@host:port/db -> mongodb://user:***@host:port/db
    """
    if not uri:
        return ""
    return re.sub(r":([^:@]+)@", r":***@", uri)


# Plateformes exclusivement autorisées à la modification
ALLOWED_PLATFORMS: Tuple[str, ...] = ("facebook", "instagram", "youtube")

# Seuil minimum de validation (0 à 100) issu de pipeline_global.py pour FB/IG/YT
MIN_SCORE_THRESHOLD: int = 50

# Nombre maximum d'URL enregistrées par plateforme et par entreprise dans MongoDB
MAX_URLS_PER_PLATFORM: int = 2

# Plateformes strictement protégées (interdiction absolue de modification)
PROTECTED_PLATFORMS: Set[str] = {
    "linkedin", "pinterest", "twitter", "xing", "tiktok", "snapchat", "threads"
}

# Domaines autorisés par plateforme
ALLOWED_DOMAINS = {
    "facebook": {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"},
    "instagram": {"instagram.com", "www.instagram.com"},
    "youtube": {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
}


@dataclass
class AppConfig:
    """Structure de configuration immuable de l'application."""

    # MongoDB
    mongodb_uri: str
    db_name: str = "prospectdataset"
    collection_name: str = "big_data"

    # Modes d'exécution
    dry_run: bool = True

    # Recherche
    search_provider: str = "hybrid"  # "hybrid", "website_only", "ddg_only"
    request_timeout: int = 8
    rate_limit_delay: float = 1.0
    max_search_results: int = 5

    # Seuils de validation
    confidence_threshold: float = 0.65

    # Logs
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "AppConfig":
        """Instancie la configuration depuis les variables d'environnement."""
        raw_uri = os.getenv("MONGODB_URI", "")
        if not raw_uri:
            raise ValueError(
                "La variable MONGODB_URI est obligatoire dans le fichier .env."
            )

        dry_run_env = os.getenv("DRY_RUN", "true").lower() in ("true", "1", "yes", "y")

        return cls(
            mongodb_uri=raw_uri,
            db_name=os.getenv("MONGODB_DB_NAME", "prospectdataset"),
            collection_name=os.getenv("MONGODB_COLLECTION_NAME", "big_data"),
            dry_run=dry_run_env,
            search_provider=os.getenv("SEARCH_PROVIDER", "hybrid"),
            request_timeout=int(os.getenv("REQUEST_TIMEOUT", "8")),
            rate_limit_delay=float(os.getenv("RATE_LIMIT_DELAY", "1.0")),
            max_search_results=int(os.getenv("MAX_SEARCH_RESULTS", "5")),
            confidence_threshold=float(os.getenv("CONFIDENCE_THRESHOLD", "0.65")),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper()
        )

    @property
    def safe_mongo_uri(self) -> str:
        """Retourne l'URI sans exposer les identifiants."""
        return mask_mongo_uri(self.mongodb_uri)

    def __repr__(self) -> str:
        return (
            f"AppConfig("
            f"db_name={self.db_name!r}, "
            f"collection={self.collection_name!r}, "
            f"dry_run={self.dry_run}, "
            f"provider={self.search_provider!r}, "
            f"uri={self.safe_mongo_uri!r})"
        )
