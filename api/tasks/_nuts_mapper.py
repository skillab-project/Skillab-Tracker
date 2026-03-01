from __future__ import annotations

import csv
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Tuple


NUTS_FILE = Path(__file__).resolve().parent / "data" / "nuts_official_2024.csv"

# Only countries present in the official 2024 NUTS dataset.
COUNTRY_CODE_TO_NAMES: Dict[str, List[str]] = {
    "AT": ["austria", "osterreich"],
    "BE": ["belgium", "belgique", "belgie"],
    "BG": ["bulgaria", "balgariya"],
    "CY": ["cyprus", "kypros"],
    "CZ": ["czech republic", "czechia", "cesko"],
    "DE": ["germany", "deutschland"],
    "DK": ["denmark", "danmark"],
    "EE": ["estonia", "eesti"],
    "EL": ["greece", "ellada", "hellas", "ελλαδα", "ελλάδα"],
    "ES": ["spain", "espana", "españa"],
    "FI": ["finland", "suomi"],
    "FR": ["france"],
    "HR": ["croatia", "hrvatska"],
    "HU": ["hungary", "magyarorszag"],
    "IE": ["ireland", "eire", "éire"],
    "IT": ["italy", "italia"],
    "LT": ["lithuania", "lietuva"],
    "LU": ["luxembourg", "letzebuerg"],
    "LV": ["latvia", "latvija"],
    "MT": ["malta"],
    "NL": ["netherlands", "nederland"],
    "PL": ["poland", "polska"],
    "PT": ["portugal"],
    "RO": ["romania", "românia", "romania"],
    "SE": ["sweden", "sverige"],
    "SI": ["slovenia", "slovenija"],
    "SK": ["slovakia", "slovensko"],
}

COUNTRY_NAME_TO_CODE: Dict[str, str] = {
    name: code for code, names in COUNTRY_CODE_TO_NAMES.items() for name in names
}

# Keep existing kariera aliases so non-kariera EL jobs can also map.
COUNTRY_ALIAS_TO_NUTS3: Dict[str, Dict[str, str]] = {
    "EL": {
        "athens": "EL303",
        "athina": "EL303",
        "thessaloniki": "EL522",
        "piraeus": "EL307",
        "peiraias": "EL307",
        "patras": "EL632",
        "larissa": "EL612",
        "heraklion": "EL431",
        "iraklio": "EL431",
        "chania": "EL434",
        "ioannina": "EL543",
        "volos": "EL613",
        "kavala": "EL515",
        "serres": "EL526",
        "drama": "EL514",
        "kozani": "EL531",
        "xanthi": "EL512",
        "rhodes": "EL421",
        "rodos": "EL421",
        "lesvos": "EL411",
        "lesbos": "EL411",
        "samos": "EL412",
        "corfu": "EL622",
    }
}

STOPWORDS = {
    "remote",
    "hybrid",
    "onsite",
    "on site",
    "emea",
    "europe",
    "worldwide",
}

GREEK_TO_LATIN_MAP = str.maketrans(
    {
        "α": "a",
        "β": "v",
        "γ": "g",
        "δ": "d",
        "ε": "e",
        "ζ": "z",
        "η": "i",
        "θ": "th",
        "ι": "i",
        "κ": "k",
        "λ": "l",
        "μ": "m",
        "ν": "n",
        "ξ": "x",
        "ο": "o",
        "π": "p",
        "ρ": "r",
        "σ": "s",
        "ς": "s",
        "τ": "t",
        "υ": "y",
        "φ": "f",
        "χ": "ch",
        "ψ": "ps",
        "ω": "o",
        "Α": "A",
        "Β": "V",
        "Γ": "G",
        "Δ": "D",
        "Ε": "E",
        "Ζ": "Z",
        "Η": "I",
        "Θ": "Th",
        "Ι": "I",
        "Κ": "K",
        "Λ": "L",
        "Μ": "M",
        "Ν": "N",
        "Ξ": "X",
        "Ο": "O",
        "Π": "P",
        "Ρ": "R",
        "Σ": "S",
        "Τ": "T",
        "Υ": "Y",
        "Φ": "F",
        "Χ": "Ch",
        "Ψ": "Ps",
        "Ω": "O",
    }
)


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _to_latin(value: str) -> str:
    return _strip_accents(value).translate(GREEK_TO_LATIN_MAP)


def _normalize_text(value: str) -> str:
    value = _strip_accents((value or "").strip().lower())
    value = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in value)
    return re.sub(r"\s+", " ", value).strip()


def _label_variants(label: str) -> List[str]:
    parts = [label] + [p for p in re.split(r"[,/()–—-]+", label) if p.strip()]
    variants = set()
    for item in parts:
        normalized = _normalize_text(item)
        latin_normalized = _normalize_text(_to_latin(item))
        if normalized:
            variants.add(normalized)
        if latin_normalized:
            variants.add(latin_normalized)
    return [v for v in variants if len(v) >= 3]


@lru_cache(maxsize=1)
def _load_nuts() -> Tuple[
    Dict[str, Dict[int, Dict[str, str]]], Dict[str, Dict[int, List[Tuple[str, str]]]]
]:
    labels_by_country_level: Dict[str, Dict[int, Dict[str, str]]] = {}
    search_by_country_level: Dict[str, Dict[int, List[Tuple[str, str]]]] = {}

    if not NUTS_FILE.exists():
        return labels_by_country_level, search_by_country_level

    with NUTS_FILE.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            country_code = (row.get("country_code") or "").strip().upper()
            nuts_code = (row.get("nuts_code") or "").strip()
            nuts_label = (row.get("nuts_label") or "").strip()

            try:
                nuts_level = int((row.get("nuts_level") or "").strip())
            except ValueError:
                continue

            if (
                not country_code
                or not nuts_code
                or not nuts_label
                or nuts_level not in {1, 2, 3}
            ):
                continue

            labels_by_country_level.setdefault(country_code, {1: {}, 2: {}, 3: {}})
            search_by_country_level.setdefault(country_code, {1: [], 2: [], 3: []})

            labels_by_country_level[country_code][nuts_level][nuts_code] = nuts_label
            search_by_country_level[country_code][nuts_level].extend(
                (variant, nuts_code) for variant in _label_variants(nuts_label)
            )

    return labels_by_country_level, search_by_country_level


def _location_candidates(location: str, location_code: str) -> List[str]:
    if not location:
        return []

    parts = [part.strip() for part in location.split(",") if part.strip()]
    country_names = {
        _normalize_text(name) for name in COUNTRY_CODE_TO_NAMES.get(location_code, [])
    }

    if parts:
        parts = [
            part
            for part in parts
            if _normalize_text(part) not in country_names
            and _normalize_text(part) not in STOPWORDS
        ]

    if not parts:
        parts = [location]

    candidates = {}
    for text in [" ".join(parts)] + parts:
        normalized = _normalize_text(text)
        latin_normalized = _normalize_text(_to_latin(text))
        if normalized and normalized not in STOPWORDS:
            candidates[normalized] = None
        if latin_normalized and latin_normalized not in STOPWORDS:
            candidates[latin_normalized] = None

    return sorted(candidates.keys(), key=len, reverse=True)


def _find_best_nuts_code(
    candidates: List[str], search_rows: List[Tuple[str, str]]
) -> str | None:
    best_code = None
    best_score = -1.0

    for candidate in candidates:
        for variant, code in search_rows:
            if candidate == variant:
                score = 1000 + len(variant)
            elif candidate in variant or variant in candidate:
                score = 800 + min(len(candidate), len(variant))
            else:
                ratio = SequenceMatcher(None, candidate, variant).ratio()
                if ratio < 0.88:
                    continue
                score = ratio * 100

            if score > best_score:
                best_score = score
                best_code = code

    return best_code


def infer_country_code_from_location(location: str | None) -> str | None:
    if not location:
        return None

    clean = location.strip()
    if not clean:
        return None

    direct_code_match = re.search(r"(?:,|\s)([A-Z]{2})$", clean)
    if direct_code_match:
        direct_code = direct_code_match.group(1)
        if direct_code in COUNTRY_CODE_TO_NAMES:
            return direct_code

    normalized = _normalize_text(clean)
    parts = [_normalize_text(part) for part in clean.split(",") if part.strip()]

    for token in [normalized] + parts[::-1]:
        if token in COUNTRY_NAME_TO_CODE:
            return COUNTRY_NAME_TO_CODE[token]

    return None


def map_nuts_labels(
    location: str | None, location_code: str | None
) -> Tuple[str | None, str | None, str | None]:
    code = (location_code or "").strip().upper()
    if not location or not code:
        return None, None, None

    labels_by_country_level, search_by_country_level = _load_nuts()
    labels_by_level = labels_by_country_level.get(code)
    search_by_level = search_by_country_level.get(code)
    if not labels_by_level or not search_by_level:
        return None, None, None

    candidates = _location_candidates(location, code)
    if not candidates:
        return None, None, None

    alias_code = None
    aliases = COUNTRY_ALIAS_TO_NUTS3.get(code, {})
    for candidate in candidates:
        alias_code = aliases.get(candidate)
        if alias_code:
            break

    if alias_code:
        return (
            labels_by_level[1].get(alias_code[:3]),
            labels_by_level[2].get(alias_code[:4]),
            labels_by_level[3].get(alias_code),
        )

    nuts3_code = _find_best_nuts_code(candidates, search_by_level[3])
    if nuts3_code:
        return (
            labels_by_level[1].get(nuts3_code[:3]),
            labels_by_level[2].get(nuts3_code[:4]),
            labels_by_level[3].get(nuts3_code),
        )

    nuts2_code = _find_best_nuts_code(candidates, search_by_level[2])
    if nuts2_code:
        return (
            labels_by_level[1].get(nuts2_code[:3]),
            labels_by_level[2].get(nuts2_code),
            None,
        )

    nuts1_code = _find_best_nuts_code(candidates, search_by_level[1])
    if nuts1_code:
        return labels_by_level[1].get(nuts1_code), None, None

    return None, None, None
