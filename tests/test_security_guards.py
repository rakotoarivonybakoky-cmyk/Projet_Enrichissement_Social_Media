"""
Tests unitaires pour les garde-fous de sécurité MongoDB.
Garantit qu'aucune donnée interdite ne peut être modifiée.
"""

import sys
from pathlib import Path

# Assure que le dossier racine du projet est dans le PYTHONPATH
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import unittest
from unittest.mock import MagicMock
from config import AppConfig
from mongodb_service import MongoDBService, SecurityViolationError


class TestSecurityGuards(unittest.TestCase):

    def setUp(self):
        self.config = AppConfig(
            mongodb_uri="mongodb://fakeuser:fakepass@localhost:27017/testdb",
            db_name="prospectdataset",
            collection_name="big_data",
            dry_run=True
        )
        self.service = MongoDBService(self.config)
        self.service._collection = MagicMock()

    def test_forbid_unauthorized_platform(self):
        # Tentative d'écriture sur LinkedIn
        with self.assertRaises(SecurityViolationError):
            self.service.add_verified_urls(
                doc_id="123",
                platform="linkedin",
                new_urls=["https://www.linkedin.com/company/test"],
                path_prefix="social_media_profiles",
                existing_profiles=[]
            )

        # Tentative d'écriture sur Twitter
        with self.assertRaises(SecurityViolationError):
            self.service.add_verified_urls(
                doc_id="123",
                platform="twitter",
                new_urls=["https://twitter.com/test"],
                path_prefix="social_media_profiles",
                existing_profiles=[]
            )

        # Tentative d'écriture sur Pinterest
        with self.assertRaises(SecurityViolationError):
            self.service.add_verified_urls(
                doc_id="123",
                platform="pinterest",
                new_urls=["https://pinterest.com/test"],
                path_prefix="social_media_profiles",
                existing_profiles=[]
            )

    def test_dry_run_does_not_call_mongodb_write(self):
        added, dups = self.service.add_verified_urls(
            doc_id="test_id_123",
            platform="facebook",
            new_urls=["https://www.facebook.com/kusterpartner/"],
            path_prefix="attributes.social_media_profiles",
            existing_profiles=[],
            dry_run=True
        )
        self.assertEqual(added, 1)
        self.assertEqual(dups, 0)
        # La collection MongoDB réelle n'a reçu aucun appel update_one
        self.service._collection.update_one.assert_not_called()

    def test_deduplication(self):
        existing = [{"url": "https://www.facebook.com/kusterpartner/"}]
        added, dups = self.service.add_verified_urls(
            doc_id="test_id_123",
            platform="facebook",
            new_urls=[
                "https://www.facebook.com/kusterpartner/",          # Exact déjà présent
                "http://m.facebook.com/KusterPartner?ref=bookmarks",  # Variante canonique déjà présente
                {"url": "https://www.facebook.com/kusterpartner-groupe/", "score": 88},
                {"url": "http://facebook.com/kusterpartner-groupe", "score": 92},  # Doublon dans le lot
            ],
            path_prefix="attributes.social_media_profiles",
            existing_profiles=existing,
            dry_run=True
        )
        self.assertEqual(added, 1)
        self.assertEqual(dups, 3)

    def test_max_two_urls_per_platform_enforced(self):
        self.service._collection.reset_mock()
        mock_res = MagicMock()
        mock_res.modified_count = 1
        self.service._collection.update_one.return_value = mock_res

        added, _ = self.service.add_verified_urls(
            doc_id="test_max_2",
            platform="instagram",
            new_urls=[
                {"url": "https://www.instagram.com/a/", "score": 70},
                {"url": "https://www.instagram.com/b/", "score": 95},
                {"url": "https://www.instagram.com/c/", "score": 88},
                {"url": "https://www.instagram.com/d/", "score": 60},
            ],
            path_prefix="attributes.social_media_profiles",
            existing_profiles=[],
            dry_run=False,
        )
        self.assertEqual(added, 2)
        update_op = self.service._collection.update_one.call_args[0][1]
        pushed = update_op["$push"]["attributes.social_media_profiles.instagram"]["$each"]
        self.assertEqual(len(pushed), 2)
        self.assertEqual([x["url"] for x in pushed], ["https://www.instagram.com/b/", "https://www.instagram.com/c/"])

        # Si déjà 2 URL présentes, aucun ajout permis
        added_full, _ = self.service.add_verified_urls(
            doc_id="test_max_2",
            platform="instagram",
            new_urls=[{"url": "https://www.instagram.com/e/", "score": 99}],
            path_prefix="attributes.social_media_profiles",
            existing_profiles=[
                {"url": "https://www.instagram.com/b/", "score": 95},
                {"url": "https://www.instagram.com/c/", "score": 88},
            ],
            dry_run=True,
        )
        self.assertEqual(added_full, 0)

    def test_format_with_url_and_score(self):
        # Vérifie que les objets générés pour FB/IG/YT contiennent 'url' et 'score' (entier 0..100)
        for platform, url, score in [
            ("facebook", "https://www.facebook.com/laposte/", 85),
            ("instagram", "https://www.instagram.com/example/", 92),
            ("youtube", "https://www.youtube.com/@example", 88),
        ]:
            self.service._collection.reset_mock()
            mock_res = MagicMock()
            mock_res.modified_count = 1
            self.service._collection.update_one.return_value = mock_res

            self.service.add_verified_urls(
                doc_id="test_id_123",
                platform=platform,
                new_urls=[{"url": url, "score": score}],
                path_prefix="attributes.social_media_profiles",
                existing_profiles=[],
                dry_run=False
            )

            call_args = self.service._collection.update_one.call_args
            self.assertIsNotNone(call_args)
            update_op = call_args[0][1]
            pushed_items = update_op["$push"][f"attributes.social_media_profiles.{platform}"]["$each"]

            self.assertEqual(len(pushed_items), 1)
            self.assertEqual(pushed_items[0], {"url": url, "score": score})
            self.assertIsInstance(pushed_items[0]["score"], int)
            self.assertGreaterEqual(pushed_items[0]["score"], 0)
            self.assertLessEqual(pushed_items[0]["score"], 100)


if __name__ == "__main__":
    unittest.main()
