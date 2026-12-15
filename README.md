# Projet d'Enrichissement Social Media — Facebook, Instagram, YouTube

Système Python de haute précision pour la recherche, la vérification automatique et l'enrichissement des profils **Facebook**, **Instagram** et **YouTube** des entreprises dans la base de données MongoDB `prospectdataset` (collection `big_data`).

---

## 1. Emplacement du Projet

Le projet est installé et directement exécutable sur votre disque `F:` :
```
F:\Projet_Enrichissement_Social_Media\
```

Pour travailler dessus dans **Visual Studio Code** :
1. Lancez **Visual Studio Code**.
2. Allez dans le menu `Fichier` > `Ouvrir le dossier...` (ou `Ctrl + K, Ctrl + O`).
3. Sélectionnez le dossier : `F:\Projet_Enrichissement_Social_Media`.

---

## 2. Architecture et Fichiers du Projet

```
F:\Projet_Enrichissement_Social_Media\
│
├── .env                              # Configuration locale avec URI MongoDB (sécurisé, non versionné)
├── .env.example                      # Modèle de configuration sans identifiants
├── .gitignore                        # Protection des fichiers sensibles et caches
├── requirements.txt                  # Dépendances Python nécessaires
├── README.md                         # Documentation complète du projet
│
├── config.py                         # Gestionnaire de configuration et masquage des identifiants
├── mongodb_service.py                # Service MongoDB avec verrous stricts de sécurité
├── url_verifier.py                   # Moteur de validation stricte et nettoyage canonique d'URLs
├── search_service.py                 # Recherche hybride (site web officiel + requêtes ciblées)
├── processor.py                      # Orchestrateur du traitement indépendant par entreprise
├── report_manager.py                 # Générateur de métriques, audits et bilans finaux
├── main.py                           # Point d'entrée principal en ligne de commande (CLI)
│
├── logs/                             # Fichiers de logs horodatés (enrichissement.log)
├── reports/                          # Rapports de synthèse et fichiers JSON d'audit des décisions
└── tests/                            # Suite de tests unitaires
    ├── test_url_verifier.py          # Tests des filtres syntaxiques et sémantiques
    └── test_security_guards.py       # Tests des verrous de sécurité MongoDB
```

---

## 3. Respect Absolu des Consignes de Sécurité MongoDB

### A. Plateformes exclusivement autorisées
Le script intervient **UNIQUEMENT** sur les 3 tableaux suivants :
- `social_media_profiles.facebook` (ou `attributes.social_media_profiles.facebook`)
- `social_media_profiles.instagram` (ou `attributes.social_media_profiles.instagram`)
- `social_media_profiles.youtube` (ou `attributes.social_media_profiles.youtube`)

### B. Interdictions formelles garanties par le code
- **LinkedIn, Twitter, Pinterest, Xing, TikTok** : STRICTEMENT PROTÉGÉS. Toute tentative de ciblage lève immédiatement une `SecurityViolationError`.
- **Informations d'entreprises** : Le nom, l'adresse, le site web, le SIREN, les identifiants et les autres champs sont en lecture seule.
- **Documents** : Aucun document n'est créé (`docs_created = 0`), aucun document n'est supprimé (`docs_deleted = 0`).
- **Structure** : Aucun écrasement global d'objet, utilisation exclusive d'opérations ciblées `$push` avec `$each` pour ajouter sans écraser.
- **Format et plafond** : Chaque URL vérifiée pour Facebook/Instagram/YouTube est ajoutée sous la forme `{ "url": "https://...", "score": 0..100 }`, avec un maximum strict de **2 URL par plateforme**.

---

## 4. Système de Vérification en 5 Étapes Avant Enregistrement

Une URL candidate n'est JAMAIS enregistrée directement :

1. **Vérification technique de l'URL** :
   - Domaine officiel autorisé (`facebook.com`, `instagram.com`, `youtube.com`).
   - Élimination des paramètres de tracking (`fbclid`, `igshid`, `utm_*`, `ref`, etc.).
   - Rejet des pages de partage (`/sharer/`), de connexion (`/login/`), de recherche, de posts (`/p/`), de reels, de stories ou de vidéos unitaires (`/watch?v=`, `youtu.be/id`).
2. **Vérification lexicale et nominale** :
   - Normalisation du nom de l'entreprise (suppression des formes juridiques `AG`, `SA`, `SARL`, `GmbH`, `LLC`, `Ltd`, etc.).
   - Analyse par recouvrement de tokens et calcul de similarité de chaîne avec le slug/handle.
3. **Vérification depuis le site officiel** :
   - Si le site web de l'entreprise est disponible, il est inspecté en priorité pour extraire les liens sociaux officiels certifiés.
4. **Vérification géographique et sectorielle** :
   - Comparaison avec la ville et le pays si disponibles dans les métadonnées.
5. **Filtre anti-faux-positifs** :
   - Rejet automatique des pages de fans, des communautés, des comptes de revendeurs et des profils personnels.

---

## 5. Installation et Configuration

### Prérequis
- Python 3.10+ (Python 3.12 installé sur votre machine)
- Dépendances du projet :

```bash
cd F:\Projet_Enrichissement_Social_Media
pip install -r requirements.txt
```

### Configuration du fichier `.env`
Le fichier `.env` est déjà configuré à la racine avec vos accès :
```env
MONGODB_URI=mongodb://uprospect:***@57.129.18.234:27017/prospectdataset?authSource=prospectdataset
MONGODB_DB_NAME=prospectdataset
MONGODB_COLLECTION_NAME=big_data
DRY_RUN=true
SEARCH_PROVIDER=hybrid
CONFIDENCE_THRESHOLD=0.65
LOG_LEVEL=INFO
```

---

## 6. Utilisation du Programme

### A. Mode Simulation (DRY_RUN — Recommandé au départ)
Le mode simulation effectue l'intégralité du travail de recherche, d'analyse et de vérification **SANS écrire une seule donnée dans MongoDB**. Il affiche pour chaque décision les critères d'acceptation ou de rejet.

```bash
# Tester sur les 10 premières entreprises de la base
python main.py --dry-run --limit 10

# Tester sur une entreprise spécifique par son nom
python main.py --dry-run --company-name "Kuster"

# Tester sur une entreprise spécifique par son ID MongoDB
python main.py --dry-run --company-id "6afc0d3c4fd8a6a65c28a878"

# Tester uniquement la recherche YouTube sur 5 entreprises
python main.py --dry-run --platform youtube --limit 5
```

### B. Mode Réel (LIVE — Écriture ciblée dans MongoDB)
Une fois les résultats vérifiés en simulation, activez le mode réel :

```bash
# Exécution avec confirmation interactive dans le terminal
python main.py --live --limit 5

# Exécution avec confirmation directe
python main.py --live --confirm --limit 20
```

### C. Options CLI disponibles

| Option | Description |
| :--- | :--- |
| `--dry-run` | Force le mode simulation (0 écriture). |
| `--live` | Active le mode d'écriture réelle. |
| `--confirm` | Confirme l'exécution réelle sans invite interactive. |
| `--limit N` | Limite l'exécution à `N` entreprises. |
| `--skip N` | Ignore les `N` premières entreprises (pagination). |
| `--company-name "NOM"` | Cible une entreprise précise par son nom. |
| `--company-id "ID"` | Cible un document précis par son `_id` ou `id`. |
| `--platform {all,facebook,instagram,youtube}` | Cible une plateforme précise ou toutes les 3. |
| `--search-even-if-present` | Recherche des profils additionnels même si le tableau contient déjà des URL. |

---

## 7. Exécution des Tests Unitaires

Une suite de tests vérifie l'intégrité de la logique et les verrous de sécurité :

```bash
cd F:\Projet_Enrichissement_Social_Media
python -m unittest discover -s tests -v
```

Tous les tests doivent afficher `OK` :
- `test_clean_facebook_url` : Nettoyage canonique et rejet des partages Facebook.
- `test_clean_instagram_url` : Nettoyage et rejet des posts/reels Instagram.
- `test_clean_youtube_url` : Nettoyage canonique des chaînes/handles et rejet des vidéos.
- `test_extract_meaningful_tokens` : Élimination des formes juridiques.
- `test_forbid_unauthorized_platform` : Blocage strict de LinkedIn, Twitter, Pinterest.
- `test_dry_run_does_not_call_mongodb_write` : Garantie de 0 écriture en simulation.
- `test_deduplication` : Évitement des doublons existants.
- `test_format_without_score` : Insertion exclusive de `{"url": "..."}` sans score.

---

## 8. Rapports et Journaux d'Audit

À chaque exécution, le système génère :
1. Un rapport d'exécution synthétique complet dans `reports/rapport_enrichissement_YYYYMMDD_HHMMSS.txt`.
2. Un journal d'audit JSON détaillé avec chaque décision (score, motifs d'acceptation/rejet) dans `reports/audit_decisions_YYYYMMDD_HHMMSS.json`.
3. Le fichier journal des opérations dans `logs/enrichissement.log`.
