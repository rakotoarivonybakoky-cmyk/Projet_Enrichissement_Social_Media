"""
Tests unitaires pour le module de validation et nettoyage des URL.
Vérifie la conformité rigoureuse des URL Facebook, Instagram et YouTube.
"""

import sys
from pathlib import Path

# Assure que le dossier racine du projet est dans le PYTHONPATH
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import unittest
from unittest.mock import patch
from url_verifier import (
    URLVerifier,
    are_company_names_equivalent,
    canonical_url_key,
    extract_meaningful_tokens,
    normalize_text,
    clean_company_name,
    compute_match_score,
)


class TestURLVerifier(unittest.TestCase):

    def setUp(self):
        self.verifier = URLVerifier(confidence_threshold=0.65, min_score_threshold=50)

    def test_identify_platform(self):
        self.assertEqual(self.verifier.identify_platform("https://facebook.com/nestle"), "facebook")
        self.assertEqual(self.verifier.identify_platform("https://www.instagram.com/nestle/"), "instagram")
        self.assertEqual(self.verifier.identify_platform("https://youtube.com/@nestle"), "youtube")
        self.assertEqual(self.verifier.identify_platform("https://youtu.be/watch?v=123"), "youtube")
        self.assertIsNone(self.verifier.identify_platform("https://linkedin.com/company/nestle"))
        self.assertIsNone(self.verifier.identify_platform("https://twitter.com/nestle"))

    def test_clean_facebook_url(self):
        # Valide
        self.assertEqual(
            self.verifier.clean_and_canonicalize("https://www.facebook.com/KusterPartnerAG/?ref=bookmarks", "facebook"),
            "https://www.facebook.com/KusterPartnerAG/"
        )
        self.assertEqual(
            self.verifier.clean_and_canonicalize("https://facebook.com/pages/Kuster-Partner/123456789?fbclid=xyz", "facebook"),
            "https://www.facebook.com/pages/Kuster-Partner/123456789/"
        )
        # Invalides / Chemins système / Partages / Reels / People
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://facebook.com/sharer/sharer.php?u=xyz", "facebook"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://facebook.com/login.php", "facebook"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://www.facebook.com/reel/", "facebook"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://www.facebook.com/people/Jean-Mondoloni/100063683693246/", "facebook"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://facebook.com/", "facebook"))

    def test_canonical_url_key(self):
        k1 = canonical_url_key("https://www.facebook.com/KusterPartner/")
        k2 = canonical_url_key("http://m.facebook.com/kusterpartner?ref=bookmarks")
        k3 = canonical_url_key("https://fb.com/KusterPartner")
        self.assertEqual(k1, k2)
        self.assertEqual(k1, k3)
        self.assertEqual(
            canonical_url_key("https://www.facebook.com/profile.php?id=123456&ref=abc"),
            "facebook.com/profile.php?id=123456"
        )

    def test_clean_instagram_url(self):
        # Valide
        self.assertEqual(
            self.verifier.clean_and_canonicalize("https://www.instagram.com/kuster_partner/?igshid=abc123", "instagram"),
            "https://www.instagram.com/kuster_partner/"
        )
        # Invalides / Posts / Reels / Chemins système
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://instagram.com/p/C123456789/", "instagram"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://instagram.com/reel/C123456789/", "instagram"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://instagram.com/explore/", "instagram"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://instagram.com/", "instagram"))

    def test_clean_youtube_url(self):
        # Valide
        self.assertEqual(
            self.verifier.clean_and_canonicalize("https://www.youtube.com/@KusterPartner?sub_confirmation=1", "youtube"),
            "https://www.youtube.com/@KusterPartner"
        )
        self.assertEqual(
            self.verifier.clean_and_canonicalize("https://youtube.com/channel/UC1234567890123456789012", "youtube"),
            "https://www.youtube.com/channel/UC1234567890123456789012"
        )
        # Invalides : Vidéos unitaires (watch?v=, youtu.be/<id>)
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://youtu.be/dQw4w9WgXcQ", "youtube"))
        self.assertIsNone(self.verifier.clean_and_canonicalize("https://youtube.com/shorts/abcdef", "youtube"))

    def test_extract_meaningful_tokens(self):
        tokens = extract_meaningful_tokens("Kuster + Partner AG")
        self.assertIn("kuster", tokens)
        self.assertIn("partner", tokens)
        self.assertNotIn("ag", tokens)  # Forme juridique écartée

        tokens2 = extract_meaningful_tokens("Société Nouvelle de Transports SARL")
        self.assertIn("transports", tokens2)
        self.assertNotIn("sarl", tokens2)
        self.assertNotIn("sa", tokens2)

    def test_clean_company_name_and_compute_match_score(self):
        # Suppression des parenthèses comme dans pipeline_global.py
        self.assertEqual(clean_company_name("LA POSTE (GROUPE)"), "LA POSTE")
        self.assertEqual(clean_company_name("(Test)"), "(Test)")

        # Cas réel de F:\stage : boost à 85+ quand le slug du nom est dans l'URL
        score_laposte = compute_match_score(
            "LA POSTE (GROUPE)",
            "La Poste - Accueil | Facebook",
            "https://www.facebook.com/laposte/",
        )
        self.assertGreaterEqual(score_laposte, 85)
        self.assertLessEqual(score_laposte, 100)
        self.assertIsInstance(score_laposte, int)

        # Cas réel MongoDB : Kuster + Partner AG + @kusterpartner + titre propre -> >= 85
        score_kuster = compute_match_score(
            "Kuster + Partner AG",
            "Kuster + Partner AG (@kusterpartner) • Instagram photos and videos",
            "https://www.instagram.com/kusterpartner/",
            company_data={"name": "Kuster + Partner AG", "city": "Münchenstein", "country": "Switzerland"},
            extra_text="Münchenstein Switzerland",
        )
        self.assertGreaterEqual(score_kuster, 90)

        # Cas réel MongoDB : Kälte AG + titre bruité Yahoo + ville Münchenstein -> >= 50
        score_kalte = compute_match_score(
            "Kälte AG",
            "Kälte AG Basel | Münchenstein - FacebookKälte AG BaselKontakt | Kälte AG Basel",
            "https://www.facebook.com/kaeltebasel/",
            company_data={"name": "Kälte AG", "city": "Münchenstein", "country": "Switzerland"},
            extra_text="Kälte AG Basel, Münchenstein. 104 followers",
        )
        self.assertGreaterEqual(score_kalte, 50)
        self.assertNotEqual(score_kalte, score_kuster)  # Scores différenciés selon la cohérence

        # Cas faux positif corrigé : kym_aguilar420 NE doit PAS recevoir le boost 85 pour Kym AG
        score_kym_fake = compute_match_score(
            "Kym AG",
            "Kym Ag/ (@kym_aguilar420) • Instagram photos and videos",
            "https://www.instagram.com/kym_aguilar420/",
        )
        self.assertLess(score_kym_fake, 85)

        # Cas non concordant -> < 50
        score_bad = compute_match_score(
            "LA POSTE",
            "Boulangerie Dupont",
            "https://www.facebook.com/boulangeriedupont/",
        )
        self.assertLess(score_bad, 50)

    def test_verify_candidate_official_website(self):
        company = {
            "name": "Kuster + Partner AG",
            "city": "Münchenstein",
            "country": "Switzerland"
        }
        res = self.verifier.verify_candidate(
            candidate_url="https://facebook.com/kusterpartner",
            company_data=company,
            target_platform="facebook",
            source="official_website"
        )
        self.assertTrue(res.is_valid)
        self.assertEqual(res.clean_url, "https://www.facebook.com/kusterpartner/")
        self.assertIsInstance(res.confidence_score, int)
        self.assertGreaterEqual(res.confidence_score, 85)
        self.assertGreaterEqual(res.confidence_score, 50)

    def test_verify_candidate_rejection_fanpage(self):
        company = {"name": "Kuster AG"}
        res = self.verifier.verify_candidate(
            candidate_url="https://facebook.com/kuster-fanclub",
            company_data=company,
            target_platform="facebook",
            source="search_engine"
        )
        self.assertFalse(res.is_valid)
        self.assertTrue(any("rejeté" in r for r in res.reasons_rejected))

    def test_verify_candidate_rejection_personal_and_incoherent(self):
        # Profil personnel avec .5 (ex: kym.ag.5)
        res_num = self.verifier.verify_candidate(
            candidate_url="https://www.facebook.com/kym.ag.5/",
            company_data={"name": "Kym AG", "city": "Diegten", "country": "Switzerland"},
            target_platform="facebook",
            source="search_engine",
            profile_metadata={"title": "Kym AG - Facebook", "snippet": "Diegten"}
        )
        self.assertFalse(res_num.is_valid)

        # Faux positif réel observé : kym_aguilar420 pour "Kym AG" -> rejeté
        res_aguilar = self.verifier.verify_candidate(
            candidate_url="https://www.instagram.com/kym_aguilar420/",
            company_data={"name": "Kym AG", "city": "Diegten", "country": "Switzerland"},
            target_platform="instagram",
            source="search_engine",
            profile_metadata={"title": "Kym Ag/ (@kym_aguilar420)", "snippet": "0 Posts"}
        )
        self.assertFalse(res_aguilar.is_valid)

        # Profil ambigu sans nom affiché ni confirmation géographique : (@kym_ag) pour "Kym AG" -> rejeté
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {"og_title": " (@kym_ag) • Instagram photos and videos", "og_description": "341 Followers, 1 Posts"},
            ),
        ):
            res_empty_kym = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/kym_ag/",
                company_data={"name": "Kym AG", "city": "Diegten", "country": "Switzerland"},
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "(@kym_ag) • Instagram photos and videos", "snippet": ""}
            )
            self.assertFalse(res_empty_kym.is_valid)

        # Profil ambigu sans nom affiché pour nom > 4 car. (ex: '(@kaegen)' sur Kägen Holding AG)
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {"og_title": "(@kaegen) • Instagram photos and videos", "og_description": "27 Followers, 27 Posts"},
            ),
        ):
            res_empty_kaegen = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/kaegen/",
                company_data={"name": "Kägen Holding AG", "city": "Reinach BL", "country": "Switzerland"},
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "(@kaegen)", "snippet": ""}
            )
            self.assertFalse(res_empty_kaegen.is_valid)

        # Compte personnel Facebook détecté via la bio 'Join Facebook to connect with...'
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {"og_title": "Ag Kym", "og_description": "Ag Kym is on Facebook. Join Facebook to connect with Ag Kym."},
            ),
        ):
            res_personal_fb = self.verifier.verify_candidate(
                candidate_url="https://www.facebook.com/ag.kym/",
                company_data={"name": "Kym AG", "city": "Diegten", "country": "Switzerland"},
                target_platform="facebook",
                source="search_engine",
                profile_metadata={"title": "Ag Kym", "snippet": ""}
            )
            self.assertFalse(res_personal_fb.is_valid)

        # Profil personnel initiale.nom (ex: j.kusterschweizer)
        res_init = self.verifier.verify_candidate(
            candidate_url="https://www.instagram.com/j.kusterschweizer/",
            company_data={"name": "Kuster Lichttechnik", "city": "Allschwil", "country": "Switzerland"},
            target_platform="instagram",
            source="search_engine",
            profile_metadata={"title": "J. Kuster (@j.kusterschweizer)", "snippet": "Allschwil"}
        )
        self.assertFalse(res_init.is_valid)

        # Pays incompatible (.at pour une entreprise suisse)
        res_tld = self.verifier.verify_candidate(
            candidate_url="https://www.facebook.com/kuster.at/",
            company_data={"name": "Kuster Lichttechnik", "city": "Allschwil", "country": "Switzerland"},
            target_platform="facebook",
            source="search_engine",
            profile_metadata={"title": "Kuster Lichttechnik - Facebook", "snippet": "Wien"}
        )
        self.assertFalse(res_tld.is_valid)

    def test_verify_candidate_coherent_search_engine(self):
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {
                    "og_title": "Kuster + Partner AG (@kusterpartner) • Instagram photos and videos",
                    "og_description": "966 Followers - Kuster + Partner AG, Münchenstein",
                },
            ),
        ):
            res = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/kusterpartner/",
                company_data={"name": "Kuster + Partner AG", "city": "Münchenstein", "country": "Switzerland"},
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "Kuster + Partner AG (@kusterpartner)", "snippet": "Münchenstein Switzerland"}
            )
            self.assertTrue(res.is_valid)
            self.assertEqual(res.clean_url, "https://www.instagram.com/kusterpartner/")
            self.assertGreaterEqual(res.confidence_score, 90)

    def test_verify_candidate_rejected_below_threshold_50(self):
        with patch.object(self.verifier, "_verify_live_page", return_value=(True, "Page vérifiée (HTTP 200)")):
            res = self.verifier.verify_candidate(
                candidate_url="https://www.facebook.com/autreentreprise/",
                company_data={"name": "LA POSTE"},
                target_platform="facebook",
                source="search_engine",
                profile_metadata={"title": "Autre Entreprise - Facebook", "snippet": ""}
            )
            self.assertFalse(res.is_valid)
            self.assertLess(res.confidence_score, 50)

    def test_verify_candidate_rejected_when_live_page_missing(self):
        with patch.object(self.verifier, "_verify_live_page", return_value=(False, "Page inexistante (HTTP 404)")):
            res = self.verifier.verify_candidate(
                candidate_url="https://www.youtube.com/@kuvertland",
                company_data={"name": "Kuvertland", "city": "Aesch BL", "country": "Switzerland"},
                target_platform="youtube",
                source="search_engine",
                profile_metadata={"title": "Kuvertland - YouTube", "snippet": "Aesch BL Switzerland"}
            )
            self.assertFalse(res.is_valid)
            self.assertTrue(any("404" in r for r in res.reasons_rejected))

    def test_reject_false_positive_distinctive_tokens_and_geo_conflicts(self):
        false_cases = [
            # Faux positifs sur mots génériques ou patronymes seuls
            ("https://www.facebook.com/rolandkusterfb/", {"name": "Kuster + Partner AG", "city": "Münchenstein", "country": "Switzerland"}, "facebook", {"title": "Roland Kuster"}),
            ("https://www.instagram.com/konvekta_ag/", {"name": "Kuvertland AG", "city": "Aesch BL", "country": "Switzerland"}, "instagram", {"title": "Konvekta AG"}),
            ("https://www.instagram.com/et.transport/", {"name": "Kutgan Transport", "city": "Ettingen", "country": "Switzerland"}, "instagram", {"title": "ET Transport"}),
            ("https://www.youtube.com/@kocherimmobilienag", {"name": "Kuttlersboden-Immobilien AG", "city": "Allschwil", "country": "Switzerland"}, "youtube", {"title": "Kocher Immobilien AG"}),
            ("https://www.youtube.com/@KusTeR_official", {"name": "Kuster Lichttechnik", "city": "Allschwil", "country": "Switzerland"}, "youtube", {"title": "KusTeR"}),
            ("https://www.youtube.com/@kuester-licht", {"name": "Kuster Lichttechnik", "city": "Allschwil", "country": "Switzerland"}, "youtube", {"title": "Küster Licht"}),
            ("https://www.instagram.com/objektsuk/", {"name": "Kuster Objekts", "city": "Zwingen", "country": "Switzerland"}, "instagram", {"title": "Objekts UK"}),
            ("https://www.instagram.com/sanjakuzmanovicbl/", {"name": "Kuzmanovic Schlosserei", "city": "Reinach BL", "country": "Switzerland"}, "instagram", {"title": "Sanja Kuzmanovic"}),
            ("https://www.instagram.com/kueblerag/", {"name": "Kübler Backwaren AG", "city": "Grellingen", "country": "Switzerland"}, "instagram", {"title": "Kübler AG"}),
            ("https://www.instagram.com/kaeltech_gmbh/", {"name": "Kältewerk GmbH", "city": "Liestal", "country": "Switzerland"}, "instagram", {"title": "KälTech GmbH"}),
            # Conflit géographique explicite (Graz / Düsseldorf / autre ville)
            ("https://www.facebook.com/handymeistergraz/", {"name": "Handymeister GmbH in Liquidation", "city": "Basel", "country": "Switzerland"}, "facebook", {"title": "Handymeister Graz"}),
            ("https://www.youtube.com/@kaltewerkdusseldorf3346", {"name": "Kältewerk GmbH", "city": "Liestal", "country": "Switzerland"}, "youtube", {"title": "Kältewerk Düsseldorf"}),
            ("https://www.facebook.com/kusterreisen/", {"name": "Kuster AG Car-Reisen", "city": "Pratteln", "country": "Switzerland"}, "facebook", {"title": "Kuster Reisen | Rapperswil"}),
            # Anti-collision de sous-chaîne et suffixes génériques de fondation/activité
            ("https://www.instagram.com/hanssauerstiftung/", {"name": "Hans-Balmer-Stiftung in Liquidation", "city": "Basel", "country": "Switzerland"}, "instagram", {"title": "Hans Sauer Stiftung"}),
            ("https://www.instagram.com/kuehnertimmobilien/", {"name": "Kühner Immobilien", "city": "Muttenz", "country": "Switzerland"}, "instagram", {"title": "Kühnert Immobilien"}),
            ("https://www.instagram.com/alpsteinkaelte/", {"name": "Kälte AG", "city": "Münchenstein", "country": "Switzerland"}, "instagram", {"title": "Alpstein Kälte"}),
            ("https://www.youtube.com/@kelvinkaelteag", {"name": "Kälte AG", "city": "Münchenstein", "country": "Switzerland"}, "youtube", {"title": "Kelvin Kälte AG"}),
            ("https://www.instagram.com/hanslimbach/", {"name": "Hans Imbach Holding AG", "city": "Basel", "country": "Switzerland"}, "instagram", {"title": "Hans Limbach"}),
            ("https://www.instagram.com/hans.busse/", {"name": "Hans Buss Stiftung", "city": "Basel", "country": "Switzerland"}, "instagram", {"title": "Hans Busse"}),
            ("https://www.instagram.com/kym_ag_ss/", {"name": "Kym AG", "city": "Diegten", "country": "Switzerland"}, "instagram", {"title": "kym_♡ (@kym_ag_ss) • Instagram photos and videos"}),
        ]
        with patch.object(self.verifier, "_verify_live_page", return_value=(True, "Page vérifiée (HTTP 200)")):
            for url, comp, plat, meta in false_cases:
                res = self.verifier.verify_candidate(
                    candidate_url=url,
                    company_data=comp,
                    target_platform=plat,
                    source="search_engine",
                    profile_metadata=meta,
                )
                self.assertFalse(res.is_valid, f"Aurait dû rejeter {url} pour {comp['name']} (score={res.confidence_score})")
                self.assertLess(res.confidence_score, 50)

    def test_variants_legal_forms_and_mongo_identity_verification(self):
        # 1. Variantes d'accents, ligatures, apostrophe génitive et formes juridiques ponctuées
        self.assertTrue(
            are_company_names_equivalent("Boulangerie L'Œuvre S.à r.l.", "Boulangerie L'Oeuvre Sàrl")
        )
        self.assertTrue(
            are_company_names_equivalent("Müller Technik AG", "Mueller Technik SA")
        )
        # Formes juridiques incompatibles -> entreprises distinctes
        self.assertFalse(
            are_company_names_equivalent("Kuster KLG", "Kuster GmbH")
        )
        self.assertFalse(
            are_company_names_equivalent(
                "Müller Bau AG",
                "Müller Bau AG",
                data_a={"name": "Müller Bau AG", "city": "Basel"},
                data_b={"name": "Müller Bau AG", "city": "Zürich"},
            )
        )

        # 2. Génitif 's + ligature dans le calcul du score
        score_gen = compute_match_score(
            "Kübli's Café S.à r.l.",
            "Küblis Café",
            "https://www.facebook.com/kuebliscafe/",
            company_data={"name": "Kübli's Café S.à r.l.", "city": "Basel", "country": "Switzerland"},
            extra_text="Basel Switzerland",
        )
        self.assertGreaterEqual(score_gen, 80)

        # 3. Rejet d'une forme juridique incompatible sur candidat
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(True, "Page vérifiée (HTTP 200)", {"og_title": "Muster GmbH", "og_description": "Basel"}),
        ):
            res_lf = self.verifier.verify_candidate(
                candidate_url="https://www.facebook.com/mustergmbh/",
                company_data={"name": "Muster KLG", "city": "Basel", "country": "Switzerland"},
                target_platform="facebook",
                source="search_engine",
                profile_metadata={"title": "Muster GmbH", "snippet": "Basel Switzerland"},
            )
            self.assertFalse(res_lf.is_valid)

        # 4. Rejet d'un nom court à 1 mot si page live sans aucune confirmation MongoDB
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(True, "Page vérifiée (HTTP 200)", {"og_title": "Kym", "og_description": "Lifestyle blog"}),
        ):
            res_uncertain = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/kym/",
                company_data={"name": "Kym AG", "city": "Diegten", "country": "Switzerland", "link": "https://www.kym-ag.ch"},
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "Kym (@kym)"},
            )
            self.assertFalse(res_uncertain.is_valid)

        # 5. Acceptation quand le domaine officiel et le secteur MongoDB confirment l'identité
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {"og_title": "Kym AG", "og_description": "Transport & Logistik Diegten www.kym-ag.ch"},
            ),
        ):
            res_confirmed = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/kym_ag/",
                company_data={
                    "name": "Kym AG",
                    "city": "Diegten",
                    "country": "Switzerland",
                    "link": "https://www.kym-ag.ch",
                    "industries": {"main": "Transport"},
                },
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "Kym AG (@kym_ag)", "snippet": "Diegten www.kym-ag.ch"},
            )
            self.assertTrue(res_confirmed.is_valid)
            self.assertGreaterEqual(res_confirmed.confidence_score, 85)

        # 6. Rejet des faux positifs détectés en recherche réelle (snippet moteur hors-sujet / nom incomplet)
        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {"og_title": "Philipp Kuster (@schweizerkristalle.ch) • Instagram photos and videos", "og_description": "Kristalle"},
            ),
        ):
            res_kris = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/schweizerkristalle.ch/",
                company_data={"name": "Kuster Lichttechnik", "city": "Allschwil", "country": "Switzerland", "legal_form": "Entreprise individuelle"},
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "Philipp Kuster (@schweizerkristalle.ch)", "snippet": "Kuster Lichttechnik"},
            )
            self.assertFalse(res_kris.is_valid)

        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {"og_title": "objekts (@objektsllc) • Instagram photos and videos", "og_description": "Design"},
            ),
        ):
            res_obj = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/objektsllc/",
                company_data={"name": "Kuster Objekts", "city": "Zwingen", "country": "Switzerland", "legal_form": "Entreprise individuelle"},
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "objekts (@objektsllc)", "snippet": "Kuster Objekts"},
            )
            self.assertFalse(res_obj.is_valid)

        with patch.object(
            self.verifier,
            "_verify_live_page",
            return_value=(
                True,
                "Page vérifiée (HTTP 200)",
                {"og_title": "Ku\u0308ster (@kusterdesign) • Instagram photos and videos", "og_description": "Design studio"},
            ),
        ):
            res_kd = self.verifier.verify_candidate(
                candidate_url="https://www.instagram.com/kusterdesign/",
                company_data={"name": "Kuster Objekts", "city": "Zwingen", "country": "Switzerland", "legal_form": "Entreprise individuelle"},
                target_platform="instagram",
                source="search_engine",
                profile_metadata={"title": "Kuster (@kusterdesign)", "snippet": "Kuster Objekts"},
            )
            self.assertFalse(res_kd.is_valid)


if __name__ == "__main__":
    unittest.main()
