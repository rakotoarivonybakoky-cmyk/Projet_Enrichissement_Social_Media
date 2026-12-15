"""
Tests unitaires du gestionnaire de progression (checkpoint) et de la reprise incrémentale
sur le curseur MongoDB sans retraitement ni doublons.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from bson import ObjectId
from pymongo.errors import AutoReconnect

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checkpoint_manager import CheckpointManager
from config import AppConfig
from mongodb_service import MongoDBService


class TestCheckpointAndResume(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.cp_dir = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_checkpoint_persists_and_survives_multiple_interruptions(self):
        # 1ère exécution : traite 2 entreprises puis s'interrompt
        cp1 = CheckpointManager(self.cp_dir, mode="live")
        self.assertFalse(cp1.load())
        cp1.mark_processed("id_1", company_name="Entreprise 1", provider="hybrid")
        cp1.mark_processed("id_2", company_name="Entreprise 2", provider="hybrid")
        cp1.mark_status("INTERRUPTED")

        # 2ème exécution (--resume) : recharge id_1, id_2, traite id_3 puis nouvelle interruption
        cp2 = CheckpointManager(self.cp_dir, mode="live")
        self.assertTrue(cp2.load())
        self.assertEqual(cp2.last_processed_id, "id_2")
        self.assertEqual(cp2.processed_count, 2)
        self.assertTrue(cp2.is_processed("id_1"))
        self.assertTrue(cp2.is_processed("id_2"))
        self.assertFalse(cp2.is_processed("id_3"))

        cp2.mark_processed("id_3", company_name="Entreprise 3", provider="hybrid")
        cp2.mark_status("INTERRUPTED")

        # 3ème exécution (--resume) : reprend à id_3, évite doublons d'IDs
        cp3 = CheckpointManager(self.cp_dir, mode="live")
        self.assertTrue(cp3.load())
        self.assertEqual(cp3.last_processed_id, "id_3")
        self.assertEqual(cp3.processed_count, 3)
        cp3.mark_processed("id_3", company_name="Entreprise 3", provider="hybrid")  # idempotent
        self.assertEqual(cp3.processed_count, 3)
        cp3.mark_status("COMPLETED")
        self.assertEqual(cp3.status, "COMPLETED")

    def test_modes_dry_run_and_live_are_isolated(self):
        cp_dry = CheckpointManager(self.cp_dir, mode="dry_run")
        cp_dry.mark_processed("doc_a", company_name="Test A", provider="hybrid")

        cp_live = CheckpointManager(self.cp_dir, mode="live")
        self.assertFalse(cp_live.load())
        self.assertIsNone(cp_live.last_processed_id)
        self.assertFalse(cp_live.is_processed("doc_a"))

    def test_targeted_run_does_not_overwrite_global_cursor(self):
        cp = CheckpointManager(self.cp_dir, mode="live")
        cp.mark_processed("id_100", company_name="Globale 100", provider="hybrid", advance_cursor=True)
        cp.mark_processed("id_999", company_name="Ciblée 999", provider="hybrid", advance_cursor=False)

        reloaded = CheckpointManager(self.cp_dir, mode="live")
        self.assertTrue(reloaded.load())
        self.assertEqual(reloaded.last_processed_id, "id_100")
        self.assertTrue(reloaded.is_processed("id_999"))

    def test_mongodb_stream_keyset_resume_and_retry(self):
        id1, id2, id3, id4 = ObjectId(), ObjectId(), ObjectId(), ObjectId()
        docs = [
            {"_id": id1, "name": "A"},
            {"_id": id2, "name": "B"},
            {"_id": id3, "name": "C"},
            {"_id": id4, "name": "D"},
        ]
        captured_queries = []
        call_counter = {"n": 0}

        class FakeCursor:
            def __init__(self, items, fail_once=False):
                self._items = items
                self._fail_once = fail_once

            def sort(self, *args, **kwargs):
                return self

            def skip(self, n):
                self._items = self._items[n:]
                return self

            def limit(self, n):
                self._items = self._items[:n]
                return self

            def batch_size(self, n):
                return self

            def __iter__(self):
                if self._fail_once:
                    raise AutoReconnect("Simulated network drop")
                return iter(self._items)

        def fake_find(query):
            captured_queries.append(query)
            call_counter["n"] += 1
            gt = (query.get("_id") or {}).get("$gt")
            filtered = [d for d in docs if gt is None or d["_id"] > gt]
            return FakeCursor(filtered, fail_once=(call_counter["n"] == 1))

        svc = MongoDBService(
            AppConfig(mongodb_uri="mongodb://user:pass@localhost:27017/testdb", dry_run=True)
        )
        svc._collection = MagicMock()
        svc._collection.find.side_effect = fake_find

        resumed = list(svc.stream_companies(after_id=str(id2), page_size=1))
        self.assertEqual([d["_id"] for d in resumed], [id3, id4])
        self.assertEqual(captured_queries[0], {"_id": {"$gt": id2}})


if __name__ == "__main__":
    unittest.main()
