"""
Module de vérification, fiabilisation et validation des URL de réseaux sociaux.
Prend en charge exclusivement : Facebook, Instagram, YouTube.

Vérifications techniques et sémantiques obligatoires :
1. Structure et syntaxe valide de l'URL.
2. Domaine officiel autorisé.
3. Filtrage strict des pages système, partages, vidéos unitaires, posts et recherches.
4. Comparaison du nom d'entreprise avec le slug/nom du profil (avec suppression des formes juridiques).
5. Validation géographique et sectorielle si les informations sont disponibles.
6. Rejet immédiat des pages de fans, comptes communautaires, revendeurs et comptes personnels.

NOTE FONDAMENTALE : Aucun score n'est inséré dans MongoDB. Le score calculé est
strictement interne à ce module pour garantir une acceptation rigoureuse.
"""

import re
import unicodedata
from urllib.parse import urlparse, parse_qs
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Set, Tuple, Any

from rapidfuzz import fuzz

from config import ALLOWED_DOMAINS, ALLOWED_PLATFORMS, MIN_SCORE_THRESHOLD

# Formes juridiques et termes d'entreprise à écarter pour la comparaison de noms
LEGAL_EXTENSIONS: Set[str] = {
    "sa", "sarl", "sas", "sasu", "eurl", "snc", "scs", "sci",
    "ag", "gmbh", "kgaa", "ug", "ev", "klg", "sagl", "ohg",
    "kollektivgesellschaft", "kommanditgesellschaft", "einzelfirma",
    "in", "liq", "liquidation", "faillite",
    "ltd", "limited", "inc", "incorporated", "corp", "corporation",
    "llc", "llp", "co", "company", "cie", "group", "groupe", "holding", "holdings",
    "srl", "sl", "bv", "nv", "sp", "spa", "z", "oo", "pte", "plc"
}

# Familles de formes juridiques (permet d'accepter AG/SA ou GmbH/Sàrl tout en rejetant KLG vs GmbH ou Stiftung vs AG)
LEGAL_FORM_FAMILIES: Dict[str, str] = {
    "ag": "corp_ag_sa",
    "sa": "corp_ag_sa",
    "sas": "corp_ag_sa",
    "sasu": "corp_ag_sa",
    "kgaa": "corp_ag_sa",
    "plc": "corp_ag_sa",
    "inc": "corp_ag_sa",
    "corp": "corp_ag_sa",
    "corporation": "corp_ag_sa",
    "ltd": "corp_ag_sa",
    "limited": "corp_ag_sa",
    "gmbh": "corp_gmbh_sarl",
    "sarl": "corp_gmbh_sarl",
    "sagl": "corp_gmbh_sarl",
    "srl": "corp_gmbh_sarl",
    "eurl": "corp_gmbh_sarl",
    "llc": "corp_gmbh_sarl",
    "ug": "corp_gmbh_sarl",
    "klg": "partnership",
    "snc": "partnership",
    "ohg": "partnership",
    "kollektivgesellschaft": "partnership",
    "kommanditgesellschaft": "partnership",
    "einzelfirma": "sole",
    "stiftung": "nonprofit",
    "familienstiftung": "nonprofit",
    "fondation": "nonprofit",
    "verein": "nonprofit",
    "association": "nonprofit",
    "genossenschaft": "cooperative",
    "cooperative": "cooperative",
}

# Domaines plateformes/techniques ignorés lors de la détection d'un site externe divergent
_IGNORED_EXTERNAL_DOMAINS: Set[str] = {
    "facebook.com", "fb.com", "fb.me", "m.facebook.com", "l.facebook.com",
    "instagram.com", "instagr.am", "youtube.com", "youtu.be", "m.youtube.com",
    "linkedin.com", "twitter.com", "x.com", "tiktok.com", "pinterest.com",
    "meta.com", "google.com", "goo.gl", "bit.ly", "linktr.ee", "t.co",
    "schema.org", "w3.org", "apple.com", "play.google.com", "whatsapp.com",
    "wa.me", "bing.com", "yahoo.com", "duckduckgo.com",
}

# Mots de liaison et statuts non distinctifs dans un nom d'entreprise
NON_DISTINCTIVE_WORDS: Set[str] = LEGAL_EXTENSIONS | {
    "de", "du", "des", "la", "le", "les", "et", "en", "au", "aux", "pour",
    "und", "der", "die", "das", "im", "am", "von", "zum", "zur", "bei",
    "the", "and", "of", "for", "with", "by", "plus", "more", "inh", "nachf",
    "stiftung", "familienstiftung", "fondation", "verein", "association",
    "genossenschaft", "cooperative", "syndicat", "copropriete", "residence"
}

# Suffixes/villes étrangers incompatibles avec des entreprises suisses/françaises
# (sauf si explicitement présents dans le nom ou l'adresse de l'entreprise)
COUNTRY_GEO_CONFLICTS: Dict[str, Set[str]] = {
    "switzerland": {
        "usa", "deutschland", "germany", "austria", "oesterreich",
        "graz", "wien", "vienna", "dusseldorf", "duesseldorf", "hannover",
        "berlin", "hamburg", "munich", "muenchen", "munchen", "koeln", "cologne",
        "stuttgart", "frankfurt", "leipzig",
    },
    "suisse": {
        "usa", "deutschland", "germany", "austria", "oesterreich",
        "graz", "wien", "vienna", "dusseldorf", "duesseldorf", "hannover",
        "berlin", "hamburg", "munich", "muenchen", "munchen", "koeln", "cologne",
    },
    "ch": {
        "usa", "deutschland", "germany", "austria", "oesterreich",
        "graz", "wien", "vienna", "dusseldorf", "duesseldorf", "hannover",
        "berlin", "hamburg", "munich", "muenchen", "munchen", "koeln", "cologne",
    },
    "france": {
        "usa", "deutschland", "germany", "austria", "graz", "wien",
        "suisse", "schweiz", "switzerland", "zuerich", "zurich", "basel", "bern",
    },
    "fr": {
        "usa", "deutschland", "germany", "austria", "graz", "wien",
        "suisse", "schweiz", "switzerland", "zuerich", "zurich", "basel", "bern",
    },
}

# Chemins et mots réservés Facebook (ne sont PAS des pages d'entreprises)
RESERVED_FB_PATHS: Set[str] = {
    "sharer", "share", "share.php", "sharer.php", "login", "login.php", "checkpoint",
    "dialog", "recover", "help", "policies", "privacy", "terms", "marketplace",
    "messages", "hashtag", "watch", "events", "photo.php", "story.php",
    "permalink.php", "l.php", "reel", "reels", "videos", "photos", "people",
    "public", "profile", "p", "pg", "biz", "media", "live",
    "groups", "search", "directory", "settings", "notifications", "support",
    "about", "ads", "business", "legal"
}

# Chemins et mots réservés Instagram (ne sont PAS des profils d'entreprises)
RESERVED_IG_PATHS: Set[str] = {
    "p", "reel", "reels", "tv", "stories", "explore", "accounts",
    "about", "legal", "direct", "developer", "help", "directory",
    "privacy", "terms", "channel", "graphql", "ar", "business",
    "creators", "session", "challenge", "login", "emails", "support",
    "static", "web", "api", "download", "oauth", "press", "tags"
}

# Chemins et mots réservés YouTube (ne sont PAS des chaînes)
RESERVED_YT_PATHS: Set[str] = {
    "watch", "embed", "shorts", "playlist", "feed", "live",
    "attribution_link", "redirect", "results", "upload", "t",
    "premium", "gaming", "music", "howyoutubeworks", "creators",
    "about", "jobs", "press", "terms", "privacy", "testtube"
}

# Termes caractéristiques de pages non officielles ou indésirables
REJECT_PATTERNS: Set[str] = {
    "fanpage", "fan-page", "fan_page", "fanclub", "fan-club", "fans",
    "revendeur", "reseller", "dealer", "distributeur", "unofficial",
    "non-officiel", "parodie", "parody", "tribute", "memes", "actu",
    "community", "communaute", "forum"
}

# Termes personnels (personnes physiques vs entreprises)
PERSONAL_INDICATORS: Set[str] = {
    "photographer", "photographe", "model", "modele", "influencer", "influenceur",
    "blogger", "vlogger", "artist", "artiste", "singer", "chanteur",
    "actor", "acteur", "dancer", "danseur", "my life", "ma vie", "perso",
    "personal account", "compte personnel", "etudiant", "student"
}


@dataclass
class ValidationResult:
    """Résultat interne détaillé de la vérification d'une URL."""
    is_valid: bool
    platform: str
    clean_url: Optional[str]
    confidence_score: int  # Pourcentage entier (0 à 100) calculé selon pipeline_global.py
    reasons_accepted: List[str] = field(default_factory=list)
    reasons_rejected: List[str] = field(default_factory=list)
    source: str = "search"  # "official_website" ou "search_engine"


def normalize_text(text: str) -> str:
    """Normalise un texte : minuscules, suppression des accents et caractères non alphanumériques."""
    if not text:
        return ""
    normalized = unicodedata.normalize("NFKD", str(text)).encode("ASCII", "ignore").decode("utf-8")
    return re.sub(r"[^a-z0-9]", "", normalized.lower())


def extract_meaningful_tokens(name: str) -> List[str]:
    """Découpe un nom d'entreprise en mots significatifs en retirant les formes juridiques."""
    if not name:
        return []
    normalized = unicodedata.normalize("NFKD", str(name)).encode("ASCII", "ignore").decode("utf-8").lower()
    tokens = re.findall(r"[a-z0-9]+", normalized)
    return [t for t in tokens if t not in LEGAL_EXTENSIONS and len(t) >= 2]


def _to_ascii_lower(text: str, umlaut_expand: bool = False) -> str:
    """
    Normalise en minuscules ASCII (NFC préliminaire, ligatures æ/œ, apostrophes, formes juridiques ponctuées) ;
    transcrit éventuellement les umlauts (ä->ae, ö->oe, ü->ue, ß->ss).
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFC", str(text)).lower()
    s = (
        s.replace("œ", "oe")
        .replace("æ", "ae")
        .replace("’", "'")
        .replace("‘", "'")
    )
    # Unifier les formes juridiques ponctuées (S.à r.l., G.m.b.H., S.A., K.L.G., etc.)
    s = re.sub(r"(?<![a-z0-9])s\.\s*[aà]\s*r\.\s*l\.?(?![a-z0-9])", " sarl ", s)
    s = re.sub(r"(?<![a-z0-9])g\.\s*m\.\s*b\.\s*h\.?(?![a-z0-9])", " gmbh ", s)
    s = re.sub(r"(?<![a-z0-9])k\.\s*l\.\s*g\.?(?![a-z0-9])", " klg ", s)
    s = re.sub(r"(?<![a-z0-9])s\.\s*a\.\s*s\.\s*u\.?(?![a-z0-9])", " sasu ", s)
    s = re.sub(r"(?<![a-z0-9])s\.\s*a\.\s*s\.?(?![a-z0-9])", " sas ", s)
    s = re.sub(r"(?<![a-z0-9])s\.\s*p\.\s*a\.?(?![a-z0-9])", " spa ", s)
    s = re.sub(r"(?<![a-z0-9])s\.\s*r\.\s*l\.?(?![a-z0-9])", " srl ", s)
    s = re.sub(r"(?<![a-z0-9])s\.\s*a\.?(?![a-z0-9])", " sa ", s)

    if umlaut_expand:
        s = (
            s.replace("ä", "ae")
            .replace("ö", "oe")
            .replace("ü", "ue")
            .replace("ß", "ss")
        )
    return unicodedata.normalize("NFKD", s).encode("ASCII", "ignore").decode("utf-8")


def clean_company_name(name: str) -> str:
    """Nettoie le nom de l'entreprise (parenthèses et mention de liquidation/faillite)."""
    if not name:
        return ""
    cleaned = re.sub(r"\(.*?\)", "", str(name)).strip()
    cleaned = re.sub(
        r"\b(?:in|en)\s+(?:liq\.?|liquidation|faillite)\b",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    return cleaned if cleaned else str(name)


def canonical_url_key(raw_url: str) -> str:
    """
    Calcule une clé canonique unique pour dédupliquer les URL indépendamment du schéma
    (http/https), des sous-domaines (www/m/mbasic/web/fr-fr), des slashs finaux et des
    paramètres de tracking (?fbclid, ?igshid, ?ref...). Conserve ?id=... sur profile.php.
    """
    if not raw_url or not isinstance(raw_url, str):
        return ""
    u = raw_url.strip()
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        return f"raw:{u.lower()}"
    try:
        parsed = urlparse(u)
        host = parsed.netloc.lower().split(":")[0]
        for prefix in ("www.", "m.", "mbasic.", "mobile.", "web.", "l.", "fr-fr.", "de-de."):
            if host.startswith(prefix):
                host = host[len(prefix):]
        if host == "fb.com":
            host = "facebook.com"
        path = parsed.path.strip("/").lower()
        if path == "profile.php":
            qs = parse_qs(parsed.query)
            if "id" in qs and qs["id"]:
                return f"{host}/profile.php?id={qs['id'][0]}"
        return f"{host}/{path}" if path else host
    except Exception:
        return u.lower()


def extract_distinctive_tokens(name: str) -> List[Tuple[str, str]]:
    """
    Extrait les mots distinctifs d'un nom d'entreprise sous forme de paires
    (forme_ascii_sans_accent, forme_umlaut_etendue), en écartant formes juridiques
    et mots de liaison.
    """
    if not name:
        return []
    cleaned = clean_company_name(name)
    raw_norm = _to_ascii_lower(cleaned, umlaut_expand=False)
    uml_norm = _to_ascii_lower(cleaned, umlaut_expand=True)
    raw_words = re.findall(r"[a-z0-9]+", raw_norm)
    uml_words = re.findall(r"[a-z0-9]+", uml_norm)

    pairs: List[Tuple[str, str]] = []
    # Aligner quand la longueur des listes correspond ; sinon reconstruire depuis cleaned
    if len(raw_words) == len(uml_words):
        candidates = list(zip(raw_words, uml_words))
    else:
        candidates = [(w, w) for w in raw_words]

    filtered = [(r, u) for r, u in candidates if r not in NON_DISTINCTIVE_WORDS and len(r) >= 3]
    if not filtered:
        filtered = [(r, u) for r, u in candidates if r not in NON_DISTINCTIVE_WORDS and len(r) >= 2]
    # Dédupliquer tout en conservant l'ordre
    seen: Set[str] = set()
    for r, u in filtered:
        if r not in seen:
            seen.add(r)
            pairs.append((r, u))
    return pairs


def _match_token_cleanly(
    tok_raw: str,
    tok_uml: str,
    all_words: Set[str],
    norm_ascii: str,
    norm_uml: str,
    pairs: List[Tuple[str, str]],
    idx: int,
    slug_raw_words: List[str],
    allow_genitive_s: bool = False,
) -> bool:
    """
    Vérifie qu'un mot distinctif apparaît réellement (sans collision de sous-chaîne
    comme 'imbach' dans 'limbach', 'buss' dans 'busse', 'kuehner' dans 'kuehnert',
    ni préfixe d'une autre marque devant un nom commun unique ex: 'kelvin'+'kaelte').
    """
    base_variants = [tok_raw] + ([tok_uml] if tok_uml != tok_raw else [])
    if allow_genitive_s:
        variants = tuple(dict.fromkeys(base_variants + [f"{v}s" for v in base_variants]))
    else:
        variants = tuple(base_variants)

    # 1. Correspondance exacte sur un mot délimité
    if any(v in all_words for v in variants):
        return True

    # 2. Mot collé dans un segment d'un seul tenant (sans altérer la fin de mot par 1-2 lettres ex: 'hansbusse')
    def _clean_compound_match(compound: str) -> bool:
        if len(compound) < 5:
            return False
        for w in all_words:
            pos = w.find(compound)
            if pos == -1:
                continue
            before_c = w[:pos]
            after_c = w[pos + len(compound):]
            if before_c and before_c not in NON_DISTINCTIVE_WORDS:
                continue
            if not after_c or after_c in NON_DISTINCTIVE_WORDS or after_c.isdigit() or len(after_c) >= 3:
                return True
        return False

    joined_all_raw = "".join(r for r, _ in pairs)
    joined_all_uml = "".join(u for _, u in pairs)
    if _clean_compound_match(joined_all_raw) or (joined_all_uml != joined_all_raw and _clean_compound_match(joined_all_uml)):
        return True

    # Paires adjacentes collées (ex: 'hans'+'kohler' -> 'hanskohlerag')
    if idx > 0:
        for prev_v in (pairs[idx - 1][0], pairs[idx - 1][1]):
            for cur_v in variants:
                if _clean_compound_match(prev_v + cur_v):
                    return True
    if idx + 1 < len(pairs):
        for next_v in (pairs[idx + 1][0], pairs[idx + 1][1]):
            for cur_v in variants:
                if _clean_compound_match(cur_v + next_v):
                    return True

    if len(tok_raw) <= 3:
        return False

    # 3. Correspondance dans un segment composé (ex: 'kaeltebasel', 'kaeltechklima')
    # Tout en rejetant un nom altéré par 1-2 lettres collées ('kuehnert', 'busse', 'limbach')
    # ou un préfixe tiers inconnu devant un mot unique ('alpsteinkaelte', 'kelvinkaelteag')
    legal_or_geo_re = "|".join(sorted(LEGAL_EXTENSIONS | {"basel", "zuerich", "zurich", "bern", "genf", "geneve", "lausanne", "lugano", "luzern", "ch", "ag", "sa", "gmbh", "klima", "foods", "shop", "official", "group", "reisen", "taxis"}))
    for w in all_words:
        if len(w) <= len(tok_raw):
            continue
        for v in variants:
            pos = w.find(v)
            if pos == -1:
                continue
            before = w[:pos]
            after = w[pos + len(v):]
            # Si before est non vide : autoriser seulement un autre mot de l'entreprise,
            # un mot non distinctif ('la', 'le'...) ou (si >=2 tokens) un préfixe complet (>=3 car.) sans résidu de 1-2 lettres collé
            if before:
                prev_toks = {r for r, _ in pairs} | {u for _, u in pairs}
                if before in NON_DISTINCTIVE_WORDS or before in prev_toks:
                    pass
                elif any(before.startswith(pt) for pt in prev_toks):
                    # ex: 'hansl' dans 'hanslimbach' (résidu 'l' entre 'hans' et 'imbach') -> rejeter
                    continue
                elif len(pairs) == 1 or len(before) <= 2:
                    continue
            # Vérifier la suite : soit vide, soit suffixe connu/long (>=3 car.), jamais 1-2 lettres seules ('t', 'e')
            if not after or after in NON_DISTINCTIVE_WORDS or re.match(rf"^(?:{legal_or_geo_re}|\d+)$", after):
                return True
            if len(after) >= 4 and not after.startswith(("t", "e", "s")) or re.match(r"^[a-z]{4,}$", after):
                # Rejeter les cas type 'kuehnertimmobilien' (after commence par 1 lettre résiduelle avant mot connu)
                if len(after) > 10 and after[0] in "tsen" and any(after[1:].startswith(suf) for suf in ("immobilien", "bau", "technik", "gmbh", "ag")):
                    continue
                return True

    return False


def _compute_distinctive_coverage(
    company_name: str,
    candidate_text: str,
    slug: str = ""
) -> Tuple[int, int, List[str]]:
    """
    Évalue combien de mots distinctifs du nom d'entreprise figurent réellement dans le
    candidat (slug + titre + bio/extrait). Retourne (nb_trouvés, nb_total, mots_manquants).
    """
    pairs = extract_distinctive_tokens(company_name)
    if not pairs:
        return 0, 0, []

    combined = f"{slug or ''} {candidate_text or ''}"
    norm_ascii = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(combined, umlaut_expand=False))
    norm_uml = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(combined, umlaut_expand=True))
    words_ascii = set(re.findall(r"[a-z0-9]+", _to_ascii_lower(combined, umlaut_expand=False)))
    words_uml = set(re.findall(r"[a-z0-9]+", _to_ascii_lower(combined, umlaut_expand=True)))
    all_words = words_ascii | words_uml
    slug_raw_words = re.findall(r"[a-z0-9]+", _to_ascii_lower(slug or "", umlaut_expand=True))

    company_low_raw = _to_ascii_lower(clean_company_name(company_name), umlaut_expand=False)
    company_low_uml = _to_ascii_lower(clean_company_name(company_name), umlaut_expand=True)
    matched = 0
    missing: List[str] = []
    for idx, (tok_raw, tok_uml) in enumerate(pairs):
        has_genitive = bool(
            re.search(rf"(?<![a-z0-9])(?:{re.escape(tok_raw)}|{re.escape(tok_uml)})'s(?![a-z0-9])", company_low_raw)
            or re.search(rf"(?<![a-z0-9])(?:{re.escape(tok_raw)}|{re.escape(tok_uml)})'s(?![a-z0-9])", company_low_uml)
        )
        if _match_token_cleanly(
            tok_raw,
            tok_uml,
            all_words,
            norm_ascii,
            norm_uml,
            pairs,
            idx,
            slug_raw_words,
            allow_genitive_s=has_genitive,
        ):
            matched += 1
        else:
            missing.append(tok_raw)

    return matched, len(pairs), missing


def _find_country_geo_conflict(
    company_data: Optional[Dict[str, Any]],
    candidate_text: str,
    slug: str = ""
) -> Optional[str]:
    """
    Détecte si un profil contient explicitement un pays/une ville étrangère incompatible
    avec le pays enregistré dans MongoDB (ex: 'graz', 'dusseldorf', 'usa').
    """
    if not company_data:
        return None
    address = company_data.get("address") if isinstance(company_data.get("address"), dict) else {}
    country = str(company_data.get("country") or address.get("country") or "").strip()
    city = str(company_data.get("city") or address.get("city") or "").strip()
    company_name = str(company_data.get("name") or "").strip()

    country_norm = normalize_text(country)
    if not country_norm:
        return None

    conflicts: Set[str] = set()
    for c_key, markers in COUNTRY_GEO_CONFLICTS.items():
        if c_key in country_norm:
            conflicts.update(markers)
    if not conflicts:
        return None

    allowed_words = set(
        re.findall(r"[a-z0-9]+", _to_ascii_lower(f"{company_name} {city} {country}", umlaut_expand=True))
        + re.findall(r"[a-z0-9]+", _to_ascii_lower(f"{company_name} {city} {country}", umlaut_expand=False))
    )

    combined = f"{slug or ''} {candidate_text or ''}"
    tokens = set(
        re.findall(r"[a-z0-9]+", _to_ascii_lower(combined, umlaut_expand=True))
        + re.findall(r"[a-z0-9]+", _to_ascii_lower(combined, umlaut_expand=False))
    )
    slug_norm = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(slug, umlaut_expand=True))

    for marker in sorted(conflicts):
        if marker in allowed_words:
            continue
        if marker in tokens:
            return marker
        # Vérifier les marqueurs ville/pays longs collés dans un slug (ex: handymeistergraz, kaltewerkdusseldorf3346)
        if len(marker) >= 4 and marker in slug_norm:
            return marker
    return None


def clean_result_title(raw_title: str) -> str:
    """
    Nettoie le titre d'un résultat de recherche ou d'une balise og:title :
    supprime les suffixes de plateforme ('| Facebook', '• Instagram photos...', '- YouTube'),
    les handles '(@...)', et tronque les sous-liens concaténés par Yahoo.
    """
    if not raw_title:
        return ""
    title = str(raw_title).strip()

    # Couper les sous-liens concaténés par Yahoo après '- Facebook...', '- Instagram...', '- YouTube...'
    title = re.sub(
        r"\s*(?:-|•|·|\|)\s*(?:Facebook|Instagram|YouTube).*$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    title = re.sub(r"\s*\(@[^)]+\)\s*", " ", title).strip()
    return title


def _extract_profile_slug_from_url(url: str) -> str:
    """Extrait l'identifiant du profil depuis une URL sociale pour éviter le bruit du domaine."""
    if not url:
        return ""
    try:
        parsed = urlparse(url if "://" in url else f"https://{url}")
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if not parts:
            return ""
        first = parts[0].lower()
        if first == "pages" and len(parts) >= 2:
            return parts[1]
        if first in ("channel", "c", "user") and len(parts) >= 2:
            return parts[1]
        if first.startswith("@"):
            return parts[0][1:]
        return parts[0]
    except Exception:
        return ""


def _extract_legal_form_families(text: str) -> Set[str]:
    """Identifie les familles de formes juridiques explicitement présentes dans un texte."""
    if not text:
        return set()
    norm = _to_ascii_lower(text, umlaut_expand=True)
    families: Set[str] = set()
    if re.search(r"\b(?:entreprise|raison)\s+individuelle\b|\beinzelunternehmen\b", norm):
        families.add("sole")
    # Détecter également les formes juridiques collées en fin de slug (ex: objektsllc, kusterag)
    norm = re.sub(r"\b([a-z0-9]{3,})(gmbh|sarl|sagl|llc|sasu|sas)\b", r"\1 \2", norm)
    words = re.findall(r"[a-z0-9]+", norm)
    for w in words:
        fam = LEGAL_FORM_FAMILIES.get(w)
        if fam:
            families.add(fam)
    return families


def _has_legal_form_conflict(
    company_name: str,
    company_data: Optional[Dict[str, Any]],
    candidate_title: str,
    slug: str = ""
) -> Optional[Tuple[str, str]]:
    """
    Détecte une incompatibilité explicite de forme juridique (ex: KLG vs GmbH,
    Stiftung/Fondation vs AG/SA, AG vs GmbH), tout en acceptant AG/SA et GmbH/Sàrl.
    """
    expected = _extract_legal_form_families(company_name)
    if company_data and company_data.get("legal_form"):
        expected |= _extract_legal_form_families(str(company_data.get("legal_form")))
    if not expected:
        return None

    cand_text = f"{candidate_title or ''} {slug or ''}".strip()
    cand_families = _extract_legal_form_families(cand_text)
    if not cand_families:
        return None

    if expected.isdisjoint(cand_families):
        return (",".join(sorted(expected)), ",".join(sorted(cand_families)))
    return None


def _extract_company_hosts(company_data: Optional[Dict[str, Any]]) -> Set[str]:
    """Extrait les noms de domaine officiels associés à l'entreprise dans MongoDB."""
    if not company_data:
        return set()
    raw_urls: List[str] = []
    for key in ("link", "website", "url", "site_web", "app_url"):
        val = company_data.get(key)
        if isinstance(val, str) and val.strip():
            raw_urls.append(val.strip())
    alt = company_data.get("alternative_urls")
    if isinstance(alt, list):
        raw_urls.extend(str(u).strip() for u in alt if u)

    hosts: Set[str] = set()
    for u in raw_urls:
        candidate = u if u.startswith(("http://", "https://")) else f"https://{u}"
        try:
            host = urlparse(candidate).netloc.lower().split(":")[0]
            if host.startswith("www."):
                host = host[4:]
            if host and "." in host and host not in _IGNORED_EXTERNAL_DOMAINS:
                hosts.add(host)
        except Exception:
            continue
    return hosts


def _flatten_strings(obj: Any) -> List[str]:
    """Aplatit récursivement chaînes/listes/dicts (ex: champ MongoDB industries)."""
    if isinstance(obj, str):
        return [obj] if obj.strip() else []
    if isinstance(obj, dict):
        out: List[str] = []
        for v in obj.values():
            out.extend(_flatten_strings(v))
        return out
    if isinstance(obj, (list, tuple, set)):
        out = []
        for v in obj:
            out.extend(_flatten_strings(v))
        return out
    return []


def _extract_industry_keywords(company_data: Optional[Dict[str, Any]]) -> Set[str]:
    """Extrait des mots-clés sectoriels distinctifs depuis industries/description MongoDB."""
    if not company_data:
        return set()
    texts = _flatten_strings(company_data.get("industries"))
    desc = company_data.get("description")
    if isinstance(desc, str) and desc.strip():
        texts.append(desc.strip())
    if not texts:
        return set()

    stop = NON_DISTINCTIVE_WORDS | {
        "switzerland", "suisse", "schweiz", "france", "deutschland", "germany",
        "entreprise", "company", "services", "service", "activite", "activites",
        "autres", "other", "general", "commerce", "handel", "gmbh", "sarl", "ag", "sa",
    }
    keywords: Set[str] = set()
    for txt in texts:
        for w in re.findall(r"[a-z]{5,}", _to_ascii_lower(txt, umlaut_expand=True)):
            if w not in stop:
                keywords.add(w)
        if len(keywords) >= 20:
            break
    return keywords


def _compute_company_mongo_bonus(
    company_data: Optional[Dict[str, Any]],
    comparison_text: str,
    live_display_name: str = ""
) -> Tuple[int, List[str]]:
    """
    Calcule un ajustement de cohérence basé sur les informations complètes MongoDB
    (ville, rue, code postal, pays, site officiel, secteur/industries, forme juridique)
    afin de confirmer l'identité réelle et rejeter les homonymes.
    """
    if not company_data:
        return 0, []

    bonus = 0
    notes: List[str] = []
    norm_text = normalize_text(comparison_text)
    norm_text_umlaut = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(comparison_text, umlaut_expand=True))
    haystack = f"{norm_text} {norm_text_umlaut}"
    cand_words = set(re.findall(r"[a-z0-9]+", _to_ascii_lower(comparison_text, umlaut_expand=True))) | set(
        re.findall(r"[a-z0-9]+", _to_ascii_lower(comparison_text, umlaut_expand=False))
    )

    address = company_data.get("address") if isinstance(company_data.get("address"), dict) else {}
    city = str(company_data.get("city") or address.get("city") or "").strip()
    country = str(company_data.get("country") or address.get("country") or "").strip()
    postal_code = str(address.get("postal_code") or "").strip()
    street = str(company_data.get("street") or address.get("street_address") or "").strip()

    city_found = False
    if city and len(normalize_text(city)) >= 3:
        c_norm = normalize_text(city)
        c_umlaut = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(city, umlaut_expand=True))
        if c_norm in haystack or (c_umlaut and c_umlaut in haystack):
            bonus += 6
            city_found = True
            notes.append(f"Ville MongoDB '{city}' confirmée (+6)")

    if postal_code and len(postal_code) >= 4 and postal_code in comparison_text:
        bonus += 4
        notes.append(f"Code postal '{postal_code}' confirmé (+4)")

    if country and len(normalize_text(country)) >= 3:
        co_norm = normalize_text(country)
        if co_norm in haystack:
            bonus += 2
            notes.append(f"Pays '{country}' confirmé (+2)")

    if street:
        street_tokens = [
            w for w in re.findall(r"[a-z]{5,}", _to_ascii_lower(street, umlaut_expand=True))
            if w not in {"strasse", "route", "avenue", "chemin", "place", "gasse", "weg"}
            and w != normalize_text(city)
        ]
        if any(st in cand_words or st in haystack for st in street_tokens):
            bonus += 4
            notes.append(f"Adresse/rue '{street}' confirmée (+4)")

    # Vérification du site web officiel enregistré dans MongoDB
    expected_hosts = _extract_company_hosts(company_data)
    if expected_hosts:
        comp_low = (comparison_text or "").lower()
        matched_host = next((h for h in expected_hosts if h in comp_low), None)
        if matched_host:
            bonus += 12
            notes.append(f"Domaine officiel '{matched_host}' confirmé (+12)")
        else:
            found_domains = set(re.findall(r"(?:https?://|www\.)([a-z0-9.-]+\.[a-z]{2,})", comp_low))
            divergent = []
            for dom in found_domains:
                dom_clean = dom[4:] if dom.startswith("www.") else dom
                if dom_clean in _IGNORED_EXTERNAL_DOMAINS or any(
                    dom_clean.endswith("." + ign) for ign in _IGNORED_EXTERNAL_DOMAINS
                ):
                    continue
                is_expected = any(
                    dom_clean == exp or dom_clean.endswith("." + exp) or exp.endswith("." + dom_clean)
                    for exp in expected_hosts
                )
                if not is_expected:
                    divergent.append(dom_clean)
            if divergent:
                bonus -= 20
                notes.append(f"Site externe divergent {divergent[0]!r} vs {sorted(expected_hosts)} (-20)")

    # Vérification du domaine d'activité / industries MongoDB
    sector_kw = _extract_industry_keywords(company_data)
    if sector_kw and (sector_kw & cand_words):
        bonus += 4
        notes.append("Secteur d'activité MongoDB confirmé (+4)")

    # Vérification conflit de forme juridique
    lf_conflict = _has_legal_form_conflict(
        str(company_data.get("name") or ""),
        company_data,
        live_display_name,
    )
    if lf_conflict:
        bonus -= 45
        notes.append(f"Forme juridique discordante {lf_conflict[0]} vs {lf_conflict[1]} (-45)")

    # Pénalité si le titre contient explicitement "| AutreVille" alors que la ville MongoDB est absente
    if city and not city_found and "|" in live_display_name:
        after_pipe = live_display_name.split("|", 1)[1].strip()
        after_norm = normalize_text(after_pipe)
        if len(after_norm) >= 4 and after_norm not in normalize_text(company_data.get("name", "")):
            bonus -= 55
            notes.append(f"Lieu discordant '{after_pipe}' vs ville attendue '{city}' (-55)")

    return bonus, notes


def _has_city_conflict(company_data: Optional[Dict[str, Any]], comparison_text: str, live_display_name: str) -> Optional[str]:
    """Retourne le lieu discordant si le titre indique '| AutreVille' alors que la ville MongoDB est absente."""
    if not company_data or "|" not in live_display_name:
        return None
    address = company_data.get("address") if isinstance(company_data.get("address"), dict) else {}
    city = str(company_data.get("city") or address.get("city") or "").strip()
    if not city or len(normalize_text(city)) < 3:
        return None
    norm_text = normalize_text(f"{comparison_text} {live_display_name}")
    norm_uml = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(f"{comparison_text} {live_display_name}", True))
    haystack = f"{norm_text} {norm_uml}"
    c_norm = normalize_text(city)
    c_uml = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(city, True))
    if c_norm in haystack or (c_uml and c_uml in haystack):
        return None
    after_pipe = live_display_name.split("|", 1)[1].strip()
    after_norm = normalize_text(after_pipe)
    if len(after_norm) >= 4 and after_norm not in normalize_text(company_data.get("name", "")):
        return after_pipe
    return None


def compute_match_score(
    company_name: str,
    result_title: str,
    result_url: str,
    company_data: Optional[Dict[str, Any]] = None,
    extra_text: str = "",
) -> int:
    """
    Calcule un pourcentage de correspondance entier (0 à 100) entre le nom de l'entreprise,
    ses informations MongoDB et le résultat (titre + URL), basé sur rapidfuzz.fuzz.token_sort_ratio
    et le boost à 85 sur correspondance propre du slug (méthode pipeline_global.py fiabilisée).
    """
    company_clean = clean_company_name(company_name).lower().strip()
    company_ascii = _to_ascii_lower(company_clean, umlaut_expand=False)
    company_umlaut = _to_ascii_lower(company_clean, umlaut_expand=True)

    core_tokens = extract_meaningful_tokens(company_clean)
    core_tokens_umlaut = extract_meaningful_tokens(company_umlaut)
    company_core = " ".join(core_tokens) if core_tokens else company_ascii
    company_core_umlaut = " ".join(core_tokens_umlaut) if core_tokens_umlaut else company_umlaut

    title_clean = clean_result_title(result_title)
    title_name_part = title_clean.split("|", 1)[0].strip() if "|" in title_clean else title_clean
    title_variants_ascii = [v for v in (_to_ascii_lower(title_clean), _to_ascii_lower(title_name_part)) if v]
    title_variants_uml = [
        v for v in (_to_ascii_lower(title_clean, True), _to_ascii_lower(title_name_part, True)) if v
    ]

    profile_slug = _extract_profile_slug_from_url(result_url)
    slug_spaced = re.sub(r"[._-]+", " ", _to_ascii_lower(profile_slug)).strip()

    # Calcul principal via rapidfuzz.fuzz.token_sort_ratio (titre + slug combinés)
    title_scores: List[float] = []
    for t_asc in title_variants_ascii:
        title_scores.append(fuzz.token_sort_ratio(company_ascii, t_asc))
        title_scores.append(fuzz.token_sort_ratio(company_core, t_asc))
    for t_uml in title_variants_uml:
        title_scores.append(fuzz.token_sort_ratio(company_core_umlaut, t_uml))
    best_title = max(title_scores) if title_scores else 0.0

    slug_scores: List[float] = []
    if slug_spaced:
        slug_scores.append(fuzz.token_sort_ratio(company_ascii, slug_spaced))
        slug_scores.append(fuzz.token_sort_ratio(company_core, slug_spaced))
        slug_scores.append(fuzz.token_sort_ratio(company_core_umlaut, slug_spaced))
    best_slug = max(slug_scores) if slug_scores else 0.0

    if title_variants_ascii and slug_spaced:
        score = 0.55 * best_title + 0.45 * best_slug
    elif title_variants_ascii:
        score = best_title
    else:
        score = best_slug

    # Boost à 85 sur correspondance exacte / frontière de mots du slug (évite kymag dans kymaguilar420)
    company_slug = re.sub(r"[^a-z0-9]", "", company_ascii)
    company_slug_uml = re.sub(r"[^a-z0-9]", "", company_umlaut)
    core_slug = re.sub(r"[^a-z0-9]", "", company_core)
    core_slug_uml = re.sub(r"[^a-z0-9]", "", company_core_umlaut)
    profile_slug_norm = re.sub(r"[^a-z0-9]", "", _to_ascii_lower(profile_slug))
    slug_parts = [re.sub(r"[^a-z0-9]", "", p.lower()) for p in re.split(r"[._-]+", profile_slug) if p]

    exact_slug_match = bool(
        profile_slug_norm
        and (
            (len(company_slug) > 2 and profile_slug_norm in (company_slug, company_slug_uml))
            or (len(core_slug) > 2 and profile_slug_norm in (core_slug, core_slug_uml))
        )
    )
    boundary_slug_match = bool(
        (len(company_slug) >= 5 and (company_slug in slug_parts or company_slug_uml in slug_parts))
        or (len(core_slug) >= 5 and (core_slug in slug_parts or core_slug_uml in slug_parts))
    )

    if exact_slug_match or boundary_slug_match:
        # Si le titre et le slug concordent déjà, on préserve la nuance 85..95 ; sinon boost plancher à 85
        score = max(score, 85.0)
        if best_title >= 85 and exact_slug_match:
            score = max(score, min(95.0, 0.5 * best_title + 45.0))

    # Pénalité si un nom court (<= 4 car.) a un slug avec chiffres/mots tiers (ex: kym_aguilar420)
    if len(core_slug) <= 4 and slug_parts:
        allowed_short = set(core_tokens) | LEGAL_EXTENSIONS
        if any(
            p not in allowed_short and (re.search(r"\d{2,}", p) or len(p) >= 4)
            for p in slug_parts
        ):
            score -= 25.0

    # Contrôle strict de couverture des mots distinctifs (évite les faux positifs sur suffixes génériques)
    combined_meta = f"{result_title or ''} {extra_text or ''}"
    matched_cnt, total_cnt, missing_toks = _compute_distinctive_coverage(
        company_name, combined_meta, profile_slug
    )
    if total_cnt == 1 and matched_cnt == 0:
        score = min(score, 35.0)
    elif total_cnt == 1 and matched_cnt == 1:
        # Si l'entreprise n'a qu'un seul mot distinctif et que le titre commence par un autre nom
        # de marque (ex: 'Alpstein Kälte', 'Kelvin Kälte AG' pour 'Kälte AG'), pénaliser fortement
        t_pairs = extract_distinctive_tokens(company_name)
        t_raw, t_uml = t_pairs[0]
        check_first_words = [
            w for w in re.findall(r"[a-z0-9]+", _to_ascii_lower(title_name_part, True))
            if w not in NON_DISTINCTIVE_WORDS and len(w) >= 3
        ]
        if check_first_words:
            first_brand = check_first_words[0]
            geo_allowed = set()
            if company_data:
                addr = company_data.get("address") if isinstance(company_data.get("address"), dict) else {}
                geo_allowed.update(re.findall(r"[a-z0-9]+", _to_ascii_lower(
                    f"{company_data.get('city') or addr.get('city') or ''} {company_data.get('country') or addr.get('country') or ''}",
                    True
                )))
            if first_brand not in (t_raw, t_uml) and first_brand not in geo_allowed and not first_brand.startswith((t_raw, t_uml)):
                score = min(score, 38.0)
    elif total_cnt in (2, 3) and matched_cnt < total_cnt:
        score = min(score, 38.0 if matched_cnt >= 1 else 20.0)
    elif total_cnt >= 4:
        primary_missing = bool(missing_toks and missing_toks[0] == extract_distinctive_tokens(company_name)[0][0])
        if primary_missing or (matched_cnt / total_cnt) < 0.75:
            score = min(score, 40.0)

    # Pénalité géographique si marqueur pays/ville étranger explicite (ex: handymeistergraz, dusseldorf)
    if _find_country_geo_conflict(company_data, combined_meta, profile_slug):
        score = min(score, 35.0)

    # Pénalité si les formes juridiques sont explicitement incompatibles (ex: KLG vs GmbH, AG vs GmbH)
    if _has_legal_form_conflict(company_name, company_data, title_clean, profile_slug):
        score = min(score, 30.0)

    # Ajustement selon la cohérence avec les informations MongoDB (ville, rue, CP, pays, site web, secteur)
    mongo_bonus, _ = _compute_company_mongo_bonus(company_data, combined_meta, title_clean)
    score += mongo_bonus

    return int(max(0, min(100, round(score))))


def are_company_names_equivalent(
    name_a: str,
    name_b: str,
    data_a: Optional[Dict[str, Any]] = None,
    data_b: Optional[Dict[str, Any]] = None,
) -> bool:
    """
    Vérifie si deux noms d'entreprises désignent réellement la même entité en tenant
    compte des accents/ligatures/umlauts, espaces, ponctuations, formes juridiques
    compatibles et informations MongoDB complémentaires (ville, site officiel).
    """
    if not name_a or not name_b:
        return False

    # 1. Formes juridiques incompatibles -> entités distinctes
    if _has_legal_form_conflict(name_a, data_a, name_b):
        return False
    if data_b and _has_legal_form_conflict(name_b, data_b, name_a):
        return False

    # 2. Métadonnées MongoDB contradictoires (villes ou sites officiels distincts) -> homonymes distincts
    if data_a and data_b:
        addr_a = data_a.get("address") if isinstance(data_a.get("address"), dict) else {}
        addr_b = data_b.get("address") if isinstance(data_b.get("address"), dict) else {}
        city_a = normalize_text(str(data_a.get("city") or addr_a.get("city") or ""))
        city_b = normalize_text(str(data_b.get("city") or addr_b.get("city") or ""))
        if len(city_a) >= 3 and len(city_b) >= 3 and city_a != city_b and city_a not in city_b and city_b not in city_a:
            return False

        hosts_a = _extract_company_hosts(data_a)
        hosts_b = _extract_company_hosts(data_b)
        if hosts_a and hosts_b and hosts_a.isdisjoint(hosts_b):
            return False

    # 3. Couverture bidirectionnelle des mots distinctifs
    ma, ta, _ = _compute_distinctive_coverage(name_a, name_b)
    mb, tb, _ = _compute_distinctive_coverage(name_b, name_a)
    if ta == 0 or tb == 0:
        return False
    if ma < ta or mb < tb:
        return False

    # 4. Similarité globale sur le cœur du nom
    core_a = normalize_text(" ".join(extract_meaningful_tokens(clean_company_name(name_a))))
    core_b = normalize_text(" ".join(extract_meaningful_tokens(clean_company_name(name_b))))
    if not core_a or not core_b:
        return False
    return fuzz.token_sort_ratio(core_a, core_b) >= 85


class URLVerifier:
    """Moteur de validation stricte des URL des profils sociaux."""

    def __init__(
        self,
        confidence_threshold: float = 0.65,
        min_score_threshold: int = MIN_SCORE_THRESHOLD
    ):
        self.confidence_threshold = confidence_threshold
        self.min_score_threshold = min_score_threshold
        self._http_client = None

    def _get_http_client(self):
        """Initialise paresseusement un client primp pour vérifier l'existence réelle des pages."""
        if self._http_client is None:
            import primp
            self._http_client = primp.Client(
                impersonate="random",
                impersonate_os="random",
                timeout=20,
                follow_redirects=True,
                cookie_store=True,
            )
        return self._http_client

    def _verify_live_page(
        self, clean_url: str, platform: str
    ) -> Tuple[bool, str, Dict[str, str]]:
        """
        Vérifie en ligne via primp que la page sociale existe réellement et n'est pas
        une page supprimée, indisponible ou HTTP 404 (avec 1 retry sur timeout réseau).
        Retourne (est_valide, message, métadonnées_live).
        """
        from bs4 import BeautifulSoup

        last_err = None
        for attempt in range(2):
            try:
                client = self._get_http_client()
                resp = client.get(clean_url)
                status = getattr(resp, "status_code", 0)

                if status in (404, 410):
                    return False, f"Page inexistante sur {platform} (HTTP {status})", {}

                if status >= 400:
                    return False, f"Erreur HTTP {status} lors de la vérification de {clean_url}", {}

                html = resp.text() if callable(resp.text) else (resp.text or "")
                if not html:
                    return False, "Réponse HTML vide lors de la vérification en ligne", {}

                if platform == "facebook" and (
                    "This content isn't available" in html or "content_not_available" in html
                ):
                    return False, "Page facebook supprimée ou indisponible", {}

                soup = BeautifulSoup(html, "lxml")
                title_tag = soup.title.string.strip() if soup.title and soup.title.string else ""
                og_tag = soup.find("meta", property="og:title")
                og_title = (og_tag.get("content") or "").strip() if og_tag else ""
                og_desc_tag = soup.find("meta", property="og:description")
                og_desc = (og_desc_tag.get("content") or "").strip() if og_desc_tag else ""

                if platform in ("facebook", "instagram"):
                    generic_titles = {
                        "facebook", "instagram", "log in to facebook",
                        "log into facebook", "page not found", "content not found", ""
                    }
                    if not og_title and title_tag.lower() in generic_titles:
                        return False, f"Page {platform} inexistante ou indisponible (aucun og:title)", {}

                live_meta = {
                    "og_title": og_title,
                    "og_description": og_desc,
                    "title_tag": title_tag,
                }
                return True, f"Page vérifiée en ligne (HTTP {status}, titre='{og_title or title_tag}')", live_meta

            except Exception as e:
                last_err = e
                self._http_client = None  # Réinitialiser le client avant retry

        return False, f"Impossible de vérifier l'existence en ligne ({type(last_err).__name__}: {last_err})", {}

    @staticmethod
    def identify_platform(url: str) -> Optional[str]:
        """Détecte la plateforme sociale cible depuis l'URL."""
        if not url or not isinstance(url, str):
            return None
        url_lower = url.lower()
        if "facebook.com" in url_lower or "fb.com" in url_lower:
            return "facebook"
        if "instagram.com" in url_lower:
            return "instagram"
        if "youtube.com" in url_lower or "youtu.be" in url_lower:
            return "youtube"
        return None

    def clean_and_canonicalize(self, raw_url: str, platform: str) -> Optional[str]:
        """
        Nettoie et transforme une URL brute en format canonique strict.
        Supprime tous les paramètres de tracking (fbclid, igshid, utm_*, ref, etc.).
        Vérifie les domaines et les chemins autorisés.
        """
        if not raw_url or not isinstance(raw_url, str):
            return None

        url = raw_url.strip()
        if not url.startswith("http://") and not url.startswith("https://"):
            url = "https://" + url

        try:
            parsed = urlparse(url)
        except Exception:
            return None

        domain = parsed.netloc.lower()
        # Retrait du port éventuel
        if ":" in domain:
            domain = domain.split(":")[0]

        # Vérification domaine
        allowed = ALLOWED_DOMAINS.get(platform, set())
        if not any(domain == d or domain.endswith("." + d) for d in allowed):
            return None

        path = parsed.path.strip("/")
        parts = [p for p in path.split("/") if p]

        if platform == "facebook":
            return self._clean_facebook(parts, parsed)
        elif platform == "instagram":
            return self._clean_instagram(parts)
        elif platform == "youtube":
            return self._clean_youtube(parts, domain)

        return None

    def _clean_facebook(self, parts: List[str], parsed: Any) -> Optional[str]:
        """Nettoie une URL Facebook vers son profil ou page canonique."""
        if not parts:
            # Simple domaine d'accueil (ex: facebook.com/)
            return None

        first = parts[0].lower()
        if first in RESERVED_FB_PATHS:
            return None

        # Cas /pages/nom-page/123456789
        if first == "pages" and len(parts) >= 3:
            slug = parts[1]
            page_id = parts[2]
            return f"https://www.facebook.com/pages/{slug}/{page_id}/"

        # Cas profil avec profile.php?id=...
        if first == "profile.php":
            query = parse_qs(parsed.query)
            if "id" in query and query["id"]:
                profile_id = query["id"][0]
                if re.match(r"^\d+$", profile_id):
                    return f"https://www.facebook.com/profile.php?id={profile_id}"
            return None

        # Cas classique : /nom_de_page/
        slug = parts[0]
        # Nettoyage des extensions indésirables dans le slug
        if slug.lower() in RESERVED_FB_PATHS:
            return None

        # Un slug de page Facebook est alphanumérique avec points et tirets
        if not re.match(r"^[A-Za-z0-9._-]{3,100}$", slug):
            return None

        return f"https://www.facebook.com/{slug}/"

    def _clean_instagram(self, parts: List[str]) -> Optional[str]:
        """Nettoie une URL Instagram vers son profil canonique."""
        if not parts:
            return None

        username = parts[0].lower().strip()
        if username in RESERVED_IG_PATHS:
            return None

        if not re.match(r"^[a-z0-9._]{1,30}$", username):
            return None

        if username.startswith(".") or username.endswith("."):
            return None

        return f"https://www.instagram.com/{username}/"

    def _clean_youtube(self, parts: List[str], domain: str) -> Optional[str]:
        """Nettoie une URL YouTube vers sa chaîne ou handle officiel."""
        # youtu.be/<video_id> est une vidéo, pas une chaîne -> rejet strict
        if "youtu.be" in domain:
            return None

        if not parts:
            return None

        first = parts[0]
        first_lower = first.lower()

        if first_lower in RESERVED_YT_PATHS:
            return None

        # Format avec handle (@handle)
        if first.startswith("@"):
            handle = first[1:]
            if re.match(r"^[A-Za-z0-9._-]{3,60}$", handle):
                return f"https://www.youtube.com/@{handle}"
            return None

        # Format /channel/UC...
        if first_lower == "channel" and len(parts) >= 2:
            channel_id = parts[1]
            if re.match(r"^UC[A-Za-z0-9_-]{20,30}$", channel_id):
                return f"https://www.youtube.com/channel/{channel_id}"
            return None

        # Format /c/customName
        if first_lower == "c" and len(parts) >= 2:
            custom_name = parts[1]
            if re.match(r"^[A-Za-z0-9._-]{2,60}$", custom_name):
                return f"https://www.youtube.com/c/{custom_name}"
            return None

        # Format /user/username
        if first_lower == "user" and len(parts) >= 2:
            user_name = parts[1]
            if re.match(r"^[A-Za-z0-9._-]{2,60}$", user_name):
                return f"https://www.youtube.com/user/{user_name}"
            return None

        # Si le premier élément a au moins 3 caractères et ressemble à un handle direct
        if re.match(r"^[A-Za-z0-9._-]{3,60}$", first):
            return f"https://www.youtube.com/@{first}"

        return None

    def verify_candidate(
        self,
        candidate_url: str,
        company_data: Dict[str, Any],
        target_platform: str,
        source: str = "search_engine",
        profile_metadata: Optional[Dict[str, str]] = None
    ) -> ValidationResult:
        """
        Procède à la vérification complète et approfondie d'un candidat social.
        Retourne un ValidationResult avec is_valid=True UNIQUEMENT si toutes
        les preuves nécessaires sont réunies.
        """
        reasons_acc: List[str] = []
        reasons_rej: List[str] = []

        # 1. Vérification plateforme
        identified_platform = self.identify_platform(candidate_url)
        if identified_platform != target_platform:
            reasons_rej.append(
                f"Plateforme discordante : attendue={target_platform}, identifiée={identified_platform}"
            )
            return ValidationResult(
                is_valid=False,
                platform=target_platform,
                clean_url=None,
                confidence_score=0,
                reasons_rejected=reasons_rej,
                source=source
            )

        # 2. Nettoyage et format canonique
        clean_url = self.clean_and_canonicalize(candidate_url, target_platform)
        if not clean_url:
            reasons_rej.append("URL syntaxiquement invalide ou chemin réservé/non-profil")
            return ValidationResult(
                is_valid=False,
                platform=target_platform,
                clean_url=None,
                confidence_score=0,
                reasons_rejected=reasons_rej,
                source=source
            )

        # 3. Extraction des données de l'entreprise
        company_name = (
            company_data.get("name")
            or company_data.get("companyName")
            or company_data.get("nom")
            or ""
        )
        if not company_name:
            reasons_rej.append("Document MongoDB sans nom d'entreprise valide")
            return ValidationResult(
                is_valid=False,
                platform=target_platform,
                clean_url=clean_url,
                confidence_score=0,
                reasons_rejected=reasons_rej,
                source=source
            )

        # Extraction de l'identifiant du profil (slug / handle / username)
        slug = self._extract_slug(clean_url, target_platform)

        # 4. Détection des motifs rédhibitoires (anti-false-positive — filtres généraux conservés)
        slug_lower = slug.lower()
        for pattern in REJECT_PATTERNS:
            if pattern in slug_lower:
                reasons_rej.append(f"Mot-clé rejeté détecté dans l'URL ({pattern!r})")
                return ValidationResult(
                    is_valid=False,
                    platform=target_platform,
                    clean_url=clean_url,
                    confidence_score=0,
                    reasons_rejected=reasons_rej,
                    source=source
                )

        # Détection des profils personnels évidents (ex: kym.ag.5, j.kusterschweizer)
        if source != "official_website":
            if re.search(r"\.\d+$", slug_lower):
                reasons_rej.append(f"Format de profil personnel détecté dans le slug ({slug!r})")
                return ValidationResult(
                    is_valid=False,
                    platform=target_platform,
                    clean_url=clean_url,
                    confidence_score=0,
                    reasons_rejected=reasons_rej,
                    source=source
                )
            if re.match(r"^[a-z]\.[a-z]{3,}", slug_lower) and not slug_lower.startswith("e.leclerc"):
                reasons_rej.append(f"Format initiale.nom de profil personnel détecté ({slug!r})")
                return ValidationResult(
                    is_valid=False,
                    platform=target_platform,
                    clean_url=clean_url,
                    confidence_score=0,
                    reasons_rejected=reasons_rej,
                    source=source
                )

            # Rejet si le slug porte un suffixe pays incompatible (ex: .at ou _tr pour une entreprise suisse/française)
            country_norm = normalize_text(
                str(company_data.get("country") or company_data.get("address", {}).get("country") or "")
            )
            conflicting_tlds = {
                "switzerland": (".at", ".de", "_tr", ".uk", ".us", ".ca", ".es", ".it"),
                "suisse": (".at", ".de", "_tr", ".uk", ".us", ".ca", ".es", ".it"),
                "ch": (".at", ".de", "_tr", ".uk", ".us", ".ca", ".es", ".it"),
                "france": (".at", ".de", "_tr", ".uk", ".us", ".ca", ".ch"),
                "fr": (".at", ".de", "_tr", ".uk", ".us", ".ca", ".ch"),
            }
            for c_key, bad_suffixes in conflicting_tlds.items():
                if c_key in country_norm and any(slug_lower.endswith(suf) for suf in bad_suffixes):
                    reasons_rej.append(f"Suffixe géographique incompatible avec le pays ({slug!r})")
                    return ValidationResult(
                        is_valid=False,
                        platform=target_platform,
                        clean_url=clean_url,
                        confidence_score=0,
                        reasons_rejected=reasons_rej,
                        source=source
                    )

            # Rejet des handles personnels/homonymes quand le nom principal est très court
            # (ex: "Kym AG" -> "kym_aguilar420" ne doit pas matcher par collision "kym"+"ag"uilar)
            company_tokens = extract_meaningful_tokens(clean_company_name(company_name))
            if len(company_tokens) == 1 and len(company_tokens[0]) <= 4:
                address_obj = company_data.get("address") if isinstance(company_data.get("address"), dict) else {}
                geo_tokens = set(
                    extract_meaningful_tokens(str(company_data.get("city") or address_obj.get("city") or ""))
                    + extract_meaningful_tokens(str(company_data.get("country") or address_obj.get("country") or ""))
                )
                allowed_parts = (
                    set(company_tokens)
                    | LEGAL_EXTENSIONS
                    | geo_tokens
                    | {"ch", "fr", "official", "officiel"}
                )
                slug_parts = [p for p in re.split(r"[._-]+", slug_lower) if p]
                for part in slug_parts:
                    if part in allowed_parts:
                        continue
                    if re.search(r"\d{2,}", part) or (len(part) >= 2 and not part.startswith(company_tokens[0])):
                        reasons_rej.append(
                            f"Handle incohérent avec le nom court '{company_name}' ({slug!r})"
                        )
                        return ValidationResult(
                            is_valid=False,
                            platform=target_platform,
                            clean_url=clean_url,
                            confidence_score=0,
                            reasons_rejected=reasons_rej,
                            source=source
                        )

        # 5. Calcul du score de cohérence (UNIQUEMENT pour Facebook, Instagram, YouTube)
        # Reproduction fidèle de l'algorithme de F:\stage (pipeline_global.py) fiabilisé
        result_title = ""
        meta_snippet = ""
        if profile_metadata:
            result_title = profile_metadata.get("title") or profile_metadata.get("display_name") or ""
            meta_snippet = profile_metadata.get("snippet") or profile_metadata.get("description") or ""

        if source != "official_website":
            pre_text = f"{result_title} {meta_snippet}".strip()
            geo_conflict = _find_country_geo_conflict(company_data, pre_text, slug)
            if geo_conflict:
                reasons_rej.append(f"Marqueur géographique incompatible avec le pays ({geo_conflict!r})")
                return ValidationResult(
                    is_valid=False,
                    platform=target_platform,
                    clean_url=clean_url,
                    confidence_score=0,
                    reasons_rejected=reasons_rej,
                    source=source
                )
            city_conflict_pre = _has_city_conflict(company_data, pre_text, clean_result_title(result_title))
            if city_conflict_pre:
                reasons_rej.append(f"Ville discordante détectée ({city_conflict_pre!r})")
                return ValidationResult(
                    is_valid=False,
                    platform=target_platform,
                    clean_url=clean_url,
                    confidence_score=0,
                    reasons_rejected=reasons_rej,
                    source=source
                )
            lf_conflict_pre = _has_legal_form_conflict(
                company_name, company_data, clean_result_title(result_title), slug
            )
            if lf_conflict_pre:
                reasons_rej.append(
                    f"Forme juridique discordante ({lf_conflict_pre[0]} vs {lf_conflict_pre[1]})"
                )
                return ValidationResult(
                    is_valid=False,
                    platform=target_platform,
                    clean_url=clean_url,
                    confidence_score=0,
                    reasons_rejected=reasons_rej,
                    source=source
                )

        score: int = 0
        if target_platform in ALLOWED_PLATFORMS:
            score = compute_match_score(
                company_name,
                result_title,
                clean_url,
                company_data=company_data,
                extra_text=meta_snippet,
            )
            reasons_acc.append(
                f"Score de cohérence ({target_platform}, rapidfuzz pipeline_global) : {score}/100"
            )

        # 6. Décision selon le seuil minimum de validation (50)
        is_valid = score >= self.min_score_threshold

        if not is_valid:
            reasons_rej.append(
                f"Score insuffisant : {score}% < seuil minimum {self.min_score_threshold}%"
            )
        elif source == "search_engine":
            # 7. Vérification en ligne réelle (HTTP + og:title + cohérence page live)
            live_res = self._verify_live_page(clean_url, target_platform)
            if isinstance(live_res, tuple) and len(live_res) == 3:
                live_ok, live_msg, live_meta = live_res
            else:
                live_ok, live_msg = live_res
                live_meta = {}

            if not live_ok:
                is_valid = False
                reasons_rej.append(live_msg)
            else:
                reasons_acc.append(live_msg)
                live_og_title = live_meta.get("og_title") or ""
                live_og_desc = live_meta.get("og_description") or ""
                live_display = clean_result_title(live_og_title)

                # Garde-fou pour noms courts/ambigus (ex: 'Kym AG' vs compte vide '(@kym_ag)')
                core_tokens = extract_meaningful_tokens(clean_company_name(company_name))
                core_len = len("".join(core_tokens))
                combined_live_text = f"{meta_snippet} {live_og_title} {live_og_desc}"
                mongo_bonus, _ = _compute_company_mongo_bonus(company_data, combined_live_text, live_display)

                city_conflict_live = _has_city_conflict(company_data, combined_live_text, live_display)
                geo_conflict_live = _find_country_geo_conflict(company_data, combined_live_text, slug)
                lf_conflict_live = _has_legal_form_conflict(
                    company_name, company_data, live_display or result_title, slug
                )
                distinctive_pairs = extract_distinctive_tokens(company_name)
                expected_lf = _extract_legal_form_families(company_name)
                if company_data and company_data.get("legal_form"):
                    expected_lf |= _extract_legal_form_families(str(company_data.get("legal_form")))
                cand_lf_live = _extract_legal_form_families(f"{live_display} {slug}")
                has_lf_confirmation = bool(expected_lf and cand_lf_live and not expected_lf.isdisjoint(cand_lf_live))
                has_mongo_metadata = bool(
                    company_data
                    and any(
                        company_data.get(k)
                        for k in ("city", "country", "link", "website", "industries", "street")
                    )
                )

                if city_conflict_live:
                    is_valid = False
                    reasons_rej.append(
                        f"Lieu discordant sur la page en ligne : '{city_conflict_live}' vs ville MongoDB"
                    )
                elif geo_conflict_live:
                    is_valid = False
                    reasons_rej.append(
                        f"Marqueur géographique étranger sur la page en ligne ({geo_conflict_live!r})"
                    )
                elif lf_conflict_live:
                    is_valid = False
                    reasons_rej.append(
                        f"Forme juridique discordante sur la page en ligne ({lf_conflict_live[0]} vs {lf_conflict_live[1]})"
                    )
                elif (live_og_title or live_og_desc) and not live_display and mongo_bonus <= 0:
                    is_valid = False
                    reasons_rej.append(
                        f"Profil ambigu '{clean_url}' sans nom d'entreprise affiché ni confirmation géographique"
                    )
                elif (
                    has_mongo_metadata
                    and (live_og_title or live_og_desc)
                    and len(distinctive_pairs) == 1
                    and len(distinctive_pairs[0][0]) <= 6
                    and mongo_bonus <= 0
                    and not has_lf_confirmation
                ):
                    is_valid = False
                    reasons_rej.append(
                        f"Appartenance incertaine pour nom court à 1 mot '{company_name}' sans confirmation MongoDB ni forme juridique"
                    )
                elif platform_is_personal_fb := (
                    target_platform == "facebook"
                    and "join facebook to connect with" in live_og_desc.lower()
                    and mongo_bonus <= 0
                ):
                    is_valid = False
                    reasons_rej.append(
                        f"Compte personnel Facebook détecté sur la page en ligne ({clean_url})"
                    )
                elif target_platform in ALLOWED_PLATFORMS and (live_og_title or live_og_desc):
                    # Recalculer le score final UNIQUEMENT avec le vrai titre/bio en ligne
                    # (sans meta_snippet du moteur de recherche qui peut masquer un hors-sujet)
                    best_title = live_og_title or result_title
                    live_only_text = f"{live_og_title} {live_og_desc}".strip()
                    score = compute_match_score(
                        company_name,
                        best_title,
                        clean_url,
                        company_data=company_data,
                        extra_text=live_only_text,
                    )
                    if score < self.min_score_threshold:
                        is_valid = False
                        reasons_rej.append(
                            f"Incohérence détectée sur la page en ligne : score {score}% < {self.min_score_threshold}%"
                        )

        return ValidationResult(
            is_valid=is_valid,
            platform=target_platform,
            clean_url=clean_url if is_valid else None,
            confidence_score=score,
            reasons_accepted=reasons_acc,
            reasons_rejected=reasons_rej,
            source=source
        )

    @staticmethod
    def _extract_slug(clean_url: str, platform: str) -> str:
        """Extrait l'identifiant représentatif du profil pour l'analyse lexicale."""
        if not clean_url:
            return ""
        parsed = urlparse(clean_url)
        path = parsed.path.strip("/")
        parts = path.split("/")

        if platform == "facebook":
            if parts and parts[0] == "pages" and len(parts) >= 2:
                return parts[1]
            return parts[0] if parts else ""
        elif platform == "instagram":
            return parts[0] if parts else ""
        elif platform == "youtube":
            if parts:
                first = parts[0]
                if first.startswith("@"):
                    return first[1:]
                if first in ("channel", "c", "user") and len(parts) >= 2:
                    return parts[1]
                return first
        return ""


def extract_company_keywords(company_name: str) -> List[str]:
    """Extrait la liste des mots-clés du nom d'une entreprise."""
    return extract_meaningful_tokens(company_name)
