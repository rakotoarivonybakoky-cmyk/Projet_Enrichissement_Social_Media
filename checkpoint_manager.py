"""
Gestionnaire de progression et de reprise fiable (checkpoint) pour l'enrichissement Social Media.

Sauvegarde atomiquement l'avancement localement sur disque (aucune modification du schéma MongoDB) :
- Un fichier JSON atomique (`checkpoint_<mode>.json`) conservant le dernier `_id` traité.
- Un journal des identifiants déjà traités (`processed_<mode>.ids`) synchronisé sur disque
  afin d'éviter tout retraitement inutile ou perte de progression en cas d'interruption brutale.
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Set

logger = logging.getLogger("social_media.checkpoint")


class CheckpointManager:
    """Gère la sauvegarde automatique et la reprise exacte du traitement."""

    def __init__(self, checkpoint_dir: Path, mode: str = "dry_run"):
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self.mode = mode.lower()  # "live" ou "dry_run"

        self.state_file = self.checkpoint_dir / f"checkpoint_{self.mode}.json"
        self.ids_file = self.checkpoint_dir / f"processed_{self.mode}.ids"

        self.last_processed_id: Optional[str] = None
        self.last_processed_name: str = ""
        self.processed_count: int = 0
        self.provider: str = "hybrid"
        self.started_at: str = datetime.now().isoformat(timespec="seconds")
        self.updated_at: str = self.started_at
        self.status: str = "NEW"
        self.processed_ids: Set[str] = set()

    def load(self) -> bool:
        """
        Charge l'état sauvegardé depuis le disque s'il existe.
        Retourne True si un checkpoint valide a été trouvé, False sinon.
        """
        found = False

        if self.ids_file.exists():
            try:
                with self.ids_file.open("r", encoding="utf-8") as f:
                    for line in f:
                        cid = line.strip()
                        if cid:
                            self.processed_ids.add(cid)
                            self.last_processed_id = cid
                if self.processed_ids:
                    self.processed_count = len(self.processed_ids)
                    found = True
            except Exception as e:
                logger.warning(f"Lecture partielle du journal d'IDs ({self.ids_file}): {e}")

        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                self.last_processed_id = data.get("last_processed_id") or self.last_processed_id
                self.last_processed_name = data.get("last_processed_name", "")
                self.processed_count = max(
                    int(data.get("processed_count", 0)),
                    len(self.processed_ids),
                )
                self.provider = data.get("provider", self.provider)
                self.started_at = data.get("started_at", self.started_at)
                self.updated_at = data.get("updated_at", self.updated_at)
                self.status = data.get("status", "IN_PROGRESS")
                if self.last_processed_id or self.processed_ids:
                    found = True
            except Exception as e:
                logger.warning(f"Impossible de lire {self.state_file}, secours via journal d'IDs: {e}")

        return found

    def reset(self) -> None:
        """Réinitialise explicitement le checkpoint du mode courant."""
        self.last_processed_id = None
        self.last_processed_name = ""
        self.processed_count = 0
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self.updated_at = self.started_at
        self.status = "NEW"
        self.processed_ids.clear()

        for path in (self.state_file, self.ids_file):
            if path.exists():
                path.unlink()
        logger.info(f"Checkpoint réinitialisé pour le mode '{self.mode}'.")

    def is_processed(self, doc_id: Any) -> bool:
        """Indique si une entreprise a déjà été traitée."""
        return str(doc_id) in self.processed_ids

    def mark_processed(
        self,
        doc_id: Any,
        company_name: str = "",
        provider: str = "hybrid",
        advance_cursor: bool = True,
    ) -> None:
        """
        Enregistre immédiatement l'entreprise traitée sur disque de manière atomique
        pour éviter toute perte de progression en cas d'arrêt brutal.
        """
        cid = str(doc_id)
        is_new = cid not in self.processed_ids

        if is_new:
            self.processed_ids.add(cid)
            with self.ids_file.open("a", encoding="utf-8") as f:
                f.write(cid + "\n")
                f.flush()
                os.fsync(f.fileno())

        if advance_cursor:
            self.last_processed_id = cid
            self.last_processed_name = company_name or ""

        self.processed_count = len(self.processed_ids)
        self.provider = provider
        self.updated_at = datetime.now().isoformat(timespec="seconds")
        self.status = "IN_PROGRESS"
        self._write_state_atomic()

    def mark_status(self, status: str) -> None:
        """Met à jour le statut global (IN_PROGRESS, INTERRUPTED, COMPLETED) de façon atomique."""
        self.status = status
        self.updated_at = datetime.now().isoformat(timespec="seconds")
        self._write_state_atomic()

    def _write_state_atomic(self) -> None:
        """Écrit le fichier JSON temporaire puis le remplace atomiquement via os.replace."""
        payload: Dict[str, Any] = {
            "version": 1,
            "mode": self.mode,
            "provider": self.provider,
            "last_processed_id": self.last_processed_id,
            "last_processed_name": self.last_processed_name,
            "processed_count": self.processed_count,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "status": self.status,
        }
        tmp_path = self.checkpoint_dir / f".{self.state_file.name}.tmp"
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.state_file)
