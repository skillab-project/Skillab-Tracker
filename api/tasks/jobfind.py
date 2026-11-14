"""Jobfind (https://www.jobfind.gr) job importer — Greek job postings.

Why this module exists
----------------------
kariera.gr, the tracker's Greek job source, sits behind a Cloudflare bot wall
since 2026 (see ``kariera.py``). jobfind.gr is a Greek job board that is open to
crawlers (``robots.txt``: ``User-Agent: * / Allow: /``), serves its pages without
JavaScript, and embeds a schema.org ``JobPosting`` JSON-LD block on every ad with
the full description, posting date, employment type, company and city.

How it works
------------
* Listing: ``/JobAds/all/all/GR/Theseis_Ergasias?pageid=N`` (1-based, 35 ads per
  page; the highest ``pageid`` link on page 1 gives the page count, ~270 pages /
  ~9,500 ads in November 2026).
* Ad: ``/JobAd/View/GR/Theseis_Ergasias/<uuid>/`` -> JSON-LD ``JobPosting``.
* Persistence: same pattern as ``lesjeudis.py`` / ``kariera.py`` (translate,
  extract skills and occupations, upsert Organization and Job).

``source`` is ``jobfind.gr`` and ``source_id`` is the ad's UUID from its URL.
"""

from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple
import csv
import json
import logging
import re
import time
import unicodedata

from bs4 import BeautifulSoup
import requests

from api.models import Job, Organization, JobOccupation, JobSkill, OrganizationSkill
from api.tasks._helpers import (
    get_skills_from_iterable,
    get_occupations_from_iterable,
    translate_texts_fast,
    filter_unskilled_jobs,
)
from api.tasks._nuts_mapper import map_nuts_labels


logger = logging.getLogger(__name__)

BASE_URL = "https://www.jobfind.gr"
LISTING_PATH = "/JobAds/all/all/GR/Theseis_Ergasias"
SOURCE = "jobfind.gr"
COUNTRY = "Greece"
COUNTRY_CODE = "EL"

REQUEST_TIMEOUT = 30
REQUEST_DELAY = 0.5  # seconds between requests; ~9.5k ads -> ~1.5 h on a first run
BATCH_SIZE = 50
BATCH_PAUSE = 3  # seconds between batches, to go easy on the translator and extractor
SERVICE_RETRY_PAUSE = 30  # seconds to wait before retrying translation / extraction
MAX_LISTING_PAGES = 1000  # safety cap

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SkillabTracker/1.0; +https://skillab-tracker.csd.auth.gr)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "el-GR,el;q=0.9,en;q=0.8",
}

AD_ID_PATTERN = re.compile(r"/JobAd/View/GR/Theseis_Ergasias/([0-9a-f-]{36})", re.I)

EMPLOYMENT_TYPE_LABELS = {
    "FULL_TIME": "Full-time",
    "PART_TIME": "Part-time",
    "CONTRACTOR": "Contract",
    "TEMPORARY": "Temporary",
    "INTERN": "Internship",
    "VOLUNTEER": "Volunteer",
    "PER_DIEM": "Per diem",
    "OTHER": "Other",
}


# --------------------------------------------------------------------------- #
# HTTP                                                                         #
# --------------------------------------------------------------------------- #


def _get(session: requests.Session, url: str) -> Optional[requests.Response]:
    try:
        response = session.get(url, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as e:
        logger.warning("Jobfind: request failed for %s: %s", url, e)
        return None
    finally:
        time.sleep(REQUEST_DELAY)

    if response.status_code != 200:
        logger.warning(
            "Jobfind: %s returned HTTP %s (cf-mitigated=%s)",
            url,
            response.status_code,
            response.headers.get("cf-mitigated"),
        )
        return None
    return response


# --------------------------------------------------------------------------- #
# Discovery: listing pages                                                     #
# --------------------------------------------------------------------------- #


def _listing_url(page: int) -> str:
    return f"{BASE_URL}{LISTING_PATH}" + (f"?pageid={page}" if page > 1 else "")


def _parse_listing(html: str) -> Tuple[List[str], Optional[int]]:
    """Return (ad_ids on this page, highest pageid linked)."""
    ids: List[str] = []
    for ad_id in AD_ID_PATTERN.findall(html):
        ad_id = ad_id.lower()
        if ad_id not in ids:
            ids.append(ad_id)
    pages = [int(p) for p in re.findall(r"pageid=(\d+)", html)]
    return ids, (max(pages) if pages else None)


def collect_ad_ids(session: requests.Session, max_pages: Optional[int] = None) -> List[str]:
    """Walk the listing and return the ad UUIDs in listing order (newest first)."""
    ad_ids: List[str] = []
    seen = set()
    last_page = None
    page = 1

    while True:
        response = _get(session, _listing_url(page))
        if response is None:
            if page == 1:
                logger.error("Jobfind: could not load the first listing page; nothing imported.")
            break

        ids, max_page = _parse_listing(response.text)
        if page == 1:
            last_page = min(max_page or 1, MAX_LISTING_PAGES)
            if max_pages is not None:
                last_page = min(last_page, max_pages)
            logger.info("Jobfind: %s listing pages.", last_page)

        new = [i for i in ids if i not in seen]
        seen.update(ids)
        ad_ids.extend(new)
        if page == 1 or page % 25 == 0 or page == last_page:
            logger.info("Jobfind: listing page %s/%s -> %s ads (%s total).", page, last_page, len(ids), len(ad_ids))

        if not ids or page >= last_page:
            break
        page += 1

    return ad_ids


def ad_url(ad_id: str) -> str:
    return f"{BASE_URL}/JobAd/View/GR/Theseis_Ergasias/{ad_id}/"


# --------------------------------------------------------------------------- #
# Parsing one ad page                                                          #
# --------------------------------------------------------------------------- #


def _find_job_posting(soup: BeautifulSoup) -> Optional[dict]:
    for script in soup.select("script[type='application/ld+json']"):
        try:
            data = json.loads(script.get_text())
        except (TypeError, ValueError):
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


def _html_to_text(value: str) -> str:
    text = BeautifulSoup(value or "", "html.parser").get_text("\n")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _parse_date(value: Optional[str]) -> Optional[datetime.date]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch)).lower()
    value = re.sub(r"[^a-z0-9Ͱ-Ͽ]+", "-", value).strip("-")
    return value[:255]


def _title_case_greek(value: str) -> str:
    """Listing cities are upper-case ('ΡΕΘΥΜΝΟ'); make them readable ('Ρεθυμνο')."""
    return " ".join(w.capitalize() for w in (value or "").split())


# --------------------------------------------------------------------------- #
# Greek town -> NUTS-3 fallback                                                #
# --------------------------------------------------------------------------- #
#
# ``map_nuts_labels`` matches NUTS *region* names (Θεσσαλονίκη, Ρέθυμνο, Αττική).
# Job ads mostly name towns (Πάτρα, Πικέρμι, Λιμένας Χερσονήσου), which it cannot
# place. This table maps the common ones to their 2024 NUTS-3 code; labels for
# all three levels are then read from ``data/nuts_official_2024_el.csv``.
# Keys are lower-case with accents removed (see ``_norm``).

NUTS_EL_FILE = Path(__file__).resolve().parent / "data" / "nuts_official_2024_el.csv"

EL_TOWN_TO_NUTS3 = {
    # Αττική — Κεντρικός Τομέας Αθηνών (EL303)
    **{k: "EL303" for k in ["αθηνα", "κεντρο αθηνας", "γαλατσι", "ζωγραφου", "καισαριανη", "βυρωνας",
                            "ηλιουπολη", "δαφνη", "υμηττος", "φιλαδελφεια", "νεα φιλαδελφεια", "νεα χαλκηδονα"]},
    # Βόρειος Τομέας Αθηνών (EL301)
    **{k: "EL301" for k in ["μαρουσι", "αμαρουσιο", "κηφισια", "νεα κηφισια", "χαλανδρι", "αγια παρασκευη",
                            "νεα ιωνια", "ηρακλειο αττικης", "μεταμορφωση", "λυκοβρυση", "πευκη", "βριλησσια",
                            "μελισσια", "πεντελη", "νεα πεντελη", "ψυχικο", "νεο ψυχικο", "φιλοθεη", "παπαγου",
                            "χολαργος", "νεα ερυθραια", "εκαλη"]},
    # Δυτικός Τομέας Αθηνών (EL302)
    **{k: "EL302" for k in ["περιστερι", "αιγαλεω", "χαιδαρι", "ιλιον", "πετρουπολη", "αγιοι αναργυροι",
                            "καματερο", "αγια βαρβαρα"]},
    # Νότιος Τομέας Αθηνών (EL304)
    **{k: "EL304" for k in ["γλυφαδα", "βουλα", "βαρη", "βουλιαγμενη", "καλλιθεα", "νεα σμυρνη", "παλαιο φαληρο",
                            "αλιμος", "ελληνικο", "αργυρουπολη", "αγιος δημητριος", "μοσχατο", "ταυρος"]},
    # Ανατολική Αττική (EL305)
    **{k: "EL305" for k in ["παλληνη", "γερακας", "πικερμι", "ραφηνα", "σπατα", "αρτεμιδα", "μαρκοπουλο",
                            "κορωπι", "παιανια", "λαυριο", "κερατεα", "καλυβια", "σαρωνιδα", "αναβυσσος",
                            "νεα μακρη", "μαραθωνας", "ωρωπος", "αχαρνες", "μενιδι", "ανοιξη", "δροσια",
                            "αγιος στεφανος", "ελ. βενιζελος", "ελ βενιζελος", "ελευθεριος βενιζελος",
                            "αεροδρομιο αθηνων"]},
    # Δυτική Αττική (EL306)
    **{k: "EL306" for k in ["ελευσινα", "ασπροπυργος", "μανδρα", "μεγαρα", "ανω λιοσια", "φυλη", "ζεφυρι",
                            "μαγουλα", "νεα περαμος"]},
    # Πειραιάς, Νήσοι (EL307)
    **{k: "EL307" for k in ["πειραιας", "κερατσινι", "δραπετσωνα", "νικαια", "κορυδαλλος", "περαμα",
                            "σαλαμινα", "αιγινα", "υδρα", "πορος", "σπετσες", "κυθηρα", "αγιος ιωαννης ρεντης"]},
    # Θεσσαλονίκη (EL522)
    **{k: "EL522" for k in ["θεσσαλονικη", "καλαμαρια", "πυλαια", "θερμη", "ευοσμος", "σταυρουπολη",
                            "νεαπολη", "συκιες", "ωραιοκαστρο", "θερμαικος", "περαια", "λαγκαδας",
                            "πανοραμα", "αμπελοκηποι", "μενεμενη", "σινδος", "κορδελιο"]},
    # Υπόλοιπη Ελλάδα
    "πατρα": "EL632", "αιγιο": "EL632", "ριο": "EL632",
    "λαρισα": "EL612", "βολος": "EL613", "πηλιο": "EL613", "χορτο πηλιου": "EL613", "σκιαθος": "EL613",
    "σκοπελος": "EL613", "αλμυρος": "EL613",
    "ηρακλειο": "EL431", "ηρακλειο κρητης": "EL431", "χερσονησος": "EL431", "λιμενας χερσονησου": "EL431",
    "μαλια": "EL431", "γουβες": "EL431", "αγιος νικολαος": "EL432", "ιεραπετρα": "EL432", "σητεια": "EL432",
    "ελουντα": "EL432", "ρεθυμνο": "EL433", "πανορμος": "EL433", "μπαλι": "EL433", "χανια": "EL434",
    "πλατανιας": "EL434", "κισσαμος": "EL434",
    "ιωαννινα": "EL543", "μετσοβο": "EL543", "καβαλα": "EL515", "θασος": "EL515", "σερρες": "EL526",
    "δραμα": "EL514", "ξανθη": "EL512", "κομοτηνη": "EL513", "αλεξανδρουπολη": "EL511", "ορεστιαδα": "EL511",
    "κοζανη": "EL531", "πτολεμαιδα": "EL531", "γρεβενα": "EL531", "καστορια": "EL532", "φλωρινα": "EL533",
    "βεροια": "EL521", "ναουσα": "EL521", "αλεξανδρεια": "EL521", "κιλκις": "EL523", "εδεσσα": "EL524",
    "γιαννιτσα": "EL524", "κατερινη": "EL525", "λιτοχωρο": "EL525", "χαλκιδικη": "EL527", "κασσανδρα": "EL527",
    "σιθωνια": "EL527", "νεα μουδανια": "EL527", "πολυγυρος": "EL527", "ουρανουπολη": "EL527",
    "αρτα": "EL541", "πρεβεζα": "EL541", "παργα": "EL541", "ηγουμενιτσα": "EL542", "συβοτα": "EL542",
    "καρδιτσα": "EL611", "τρικαλα": "EL611", "καλαμπακα": "EL611",
    "ζακυνθος": "EL621", "κερκυρα": "EL622", "κεφαλονια": "EL623", "κεφαλληνια": "EL623", "αργοστολι": "EL623",
    "ιθακη": "EL623", "λευκαδα": "EL624", "αγρινιο": "EL631", "μεσολογγι": "EL631", "ναυπακτος": "EL631",
    "πυργος": "EL633", "αμαλιαδα": "EL633", "λιβαδεια": "EL641", "θηβα": "EL641", "χαλκιδα": "EL642",
    "ευβοια": "EL642", "ερετρια": "EL642", "καρυστος": "EL642", "καρπενησι": "EL643", "λαμια": "EL644",
    "αμφισσα": "EL645", "ιτεα": "EL645", "ναυπλιο": "EL651", "αργος": "EL651", "τριπολη": "EL651",
    "κορινθος": "EL652", "λουτρακι": "EL652", "κιατο": "EL652", "σπαρτη": "EL653", "καλαματα": "EL653",
    "πυλος": "EL653", "μεσσηνια": "EL653", "κοστα ναβαρινο": "EL653",
    "ροδος": "EL421", "κως": "EL421", "καλυμνος": "EL421", "καρπαθος": "EL421", "λερος": "EL421",
    "πατμος": "EL421", "μυκονος": "EL422", "σαντορινη": "EL422", "θηρα": "EL422", "ναξος": "EL422",
    "παρος": "EL422", "συρος": "EL422", "ερμουπολη": "EL422", "μηλος": "EL422", "τηνος": "EL422",
    "ανδρος": "EL422", "ιος": "EL422", "κεα": "EL422", "μυτιληνη": "EL411", "λεσβος": "EL411",
    "λημνος": "EL411", "σαμος": "EL412", "ικαρια": "EL412", "χιος": "EL413",
}


def _norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch)).lower()
    value = value.replace("ς", "σ")
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-zͰ-Ͽ.]+", " ", value)).strip()


# Normalise the table keys the same way the text is normalised (accents, final sigma).
EL_TOWN_TO_NUTS3 = {_norm(k): v for k, v in EL_TOWN_TO_NUTS3.items()}


@lru_cache(maxsize=1)
def _nuts_labels_el() -> Dict[str, str]:
    """{'EL3': 'Αττική', 'EL30': 'Αττική', 'EL303': 'Κεντρικός Τομέας Αθηνών', ...}"""
    labels: Dict[str, str] = {}
    if not NUTS_EL_FILE.exists():
        logger.warning("Jobfind: %s not found; town->NUTS fallback disabled.", NUTS_EL_FILE)
        return labels
    with NUTS_EL_FILE.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            code = (row.get("nuts_code") or "").strip()
            label = (row.get("nuts_label") or "").strip()
            if code and label:
                labels[code] = label
    return labels


def _town_to_nuts(locality: str) -> Optional[Tuple[str, str, str]]:
    """Map a town name to (nuts1, nuts2, nuts3) labels, or None if unknown."""
    labels = _nuts_labels_el()
    if not labels or not locality:
        return None

    normalized = _norm(locality)
    # "Αθηνα - Αττικη", "Πάνορμος | Ρέθυμνο", "..., 49100, Κανάλια, Κέρκυρα"
    parts = [p.strip() for p in re.split(r"[-|,/]", locality) if p.strip()]
    candidates = [normalized] + [_norm(p) for p in parts]

    code = None
    for candidate in candidates:
        if candidate in EL_TOWN_TO_NUTS3:
            code = EL_TOWN_TO_NUTS3[candidate]
            break
    if code is None:
        # Longest alias contained in the text (handles "Αεροδρομιο Ελ. Βενιζελος").
        for alias in sorted(EL_TOWN_TO_NUTS3, key=len, reverse=True):
            if len(alias) >= 4 and re.search(rf"(?<![0-9a-zͰ-Ͽ]){re.escape(alias)}(?![0-9a-zͰ-Ͽ])", normalized):
                code = EL_TOWN_TO_NUTS3[alias]
                break
    if code is None:
        return None

    nuts3 = labels.get(code)
    nuts2 = labels.get(code[:4])
    nuts1 = labels.get(code[:3])
    if not nuts3:
        return None
    return nuts1, nuts2, nuts3


def _nuts_for(location: str, locality: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    nuts1, nuts2, nuts3 = map_nuts_labels(location, COUNTRY_CODE)
    if nuts3:
        return nuts1, nuts2, nuts3
    fallback = _town_to_nuts(locality)
    if fallback:
        return fallback
    return nuts1, nuts2, nuts3


def parse_ad(html: str, ad_id: str) -> Optional[Tuple[Job, Optional[Organization]]]:
    """Build (Job, Organization) from an ad page, or None if unusable."""
    soup = BeautifulSoup(html, "html.parser")
    posting = _find_job_posting(soup)
    if posting is None:
        return None

    title = (posting.get("title") or "").strip()
    if not title:
        return None

    org_data = posting.get("hiringOrganization") or {}
    if not isinstance(org_data, dict):
        org_data = {}
    address = (posting.get("jobLocation") or {}).get("address") or {}
    if not isinstance(address, dict):
        address = {}

    locality = _title_case_greek((address.get("addressLocality") or "").strip())
    location = f"{locality}, {COUNTRY}" if locality else COUNTRY
    nuts1, nuts2, nuts3 = _nuts_for(location, locality)

    employment = posting.get("employmentType")
    if isinstance(employment, list):
        employment = ", ".join(EMPLOYMENT_TYPE_LABELS.get(e, e) for e in employment)
    elif employment:
        employment = EMPLOYMENT_TYPE_LABELS.get(employment, employment)

    organization = None
    org_name = (org_data.get("name") or "").strip()
    if org_name:
        organization = Organization(
            name=org_name,
            description="",
            url=(org_data.get("sameAs") or "").strip() or None,
            country=COUNTRY,
            city=None,
            postcode=None,
            street=None,
            source=SOURCE,
            source_id=_slugify(org_name),
        )

    job = Job(
        title=title,
        description=_html_to_text(posting.get("description") or ""),
        experience_level=None,
        type=employment or None,
        location=location,
        location_code=COUNTRY_CODE,
        nuts1=nuts1,
        nuts2=nuts2,
        nuts3=nuts3,
        upload_date=_parse_date(posting.get("datePosted")),
        source=SOURCE,
        source_id=ad_id.lower(),
    )
    job.organization_source_id = organization.source_id if organization else None
    return job, organization


# --------------------------------------------------------------------------- #
# Persistence (same pattern as lesjeudis.py / kariera.py)                      #
# --------------------------------------------------------------------------- #


def _batched(iterable: Iterable, batch_size: int) -> Iterator[List]:
    batch: List = []
    for item in iterable:
        batch.append(item)
        if len(batch) == batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


# --------------------------------------------------------------------------- #
# Defensive wrappers around the shared translation / extraction services       #
# --------------------------------------------------------------------------- #
#
# The first full run (Nov 2026) kept ~85 ads per 100 for the first 16 batches
# and ~10 per 100 afterwards, with nothing in the log: under sustained load the
# translator started handing back untranslated Greek and/or the extractor
# returned empty results, and the shared helpers neither validate nor retry.
# These wrappers check the results, wait and retry once in smaller chunks, and
# say in the log what happened.

GREEK_LETTERS = re.compile(r"[\u0370-\u03ff]")


def _looks_greek(text: str) -> bool:
    letters = re.findall(r"[^\W\d_]", text or "")
    return bool(letters) and len(GREEK_LETTERS.findall(text)) / len(letters) > 0.3


def _translate_chunk(texts: List[str]) -> Optional[List[str]]:
    """Translate; return None if the service errored or left Greek text untranslated."""
    try:
        out = translate_texts_fast(texts)
    except Exception as e:
        logger.warning("Jobfind: translation error: %s: %s", type(e).__name__, e)
        return None
    if len(out) != len(texts):
        logger.warning("Jobfind: translation returned %s texts for %s inputs.", len(out), len(texts))
        return None
    greek_inputs = [i for i, t in enumerate(texts) if _looks_greek(t) and len(t) > 20]
    still_greek = [i for i in greek_inputs if _looks_greek(out[i] or "")]
    if greek_inputs and len(still_greek) / len(greek_inputs) > 0.5:
        logger.warning(
            "Jobfind: translation returned Greek for %s/%s Greek inputs (service throttled?).",
            len(still_greek),
            len(greek_inputs),
        )
        return None
    return [o if o is not None else t for o, t in zip(out, texts)]


def translate_checked(texts: List[str]) -> Tuple[List[str], bool]:
    """Translate all texts; retry once in small chunks after a pause. Returns (texts, ok)."""
    out = _translate_chunk(texts)
    if out is not None:
        return out, True

    logger.info("Jobfind: retrying translation in chunks of 20 after %ss.", SERVICE_RETRY_PAUSE)
    time.sleep(SERVICE_RETRY_PAUSE)
    result: List[str] = []
    ok = True
    for chunk in _batched(texts, 20):
        translated = _translate_chunk(chunk)
        if translated is None:
            ok = False
            translated = chunk
            time.sleep(5)
        result.extend(translated)
    if not ok:
        logger.error("Jobfind: translation still failing; batch kept untranslated (ads will be retried next run).")
    return result, ok


def extract_checked(fn, objects: List, fields: List[str], label: str) -> List[List[str]]:
    """Call an extractor helper; retry once after a pause if it errors or returns nothing."""
    def _call():
        try:
            result = fn(objects, fields)
        except Exception as e:
            logger.warning("Jobfind: %s extraction error: %s: %s", label, type(e).__name__, e)
            return None
        if len(result) != len(objects):
            logger.warning("Jobfind: %s extraction returned %s results for %s objects.", label, len(result), len(objects))
            return None
        return result

    result = _call()
    with_text = sum(1 for o in objects if o is not None and any((getattr(o, f, "") or "").strip() for f in fields))
    if result is not None and with_text >= 5 and not any(result):
        logger.warning("Jobfind: %s extraction returned no results for %s texts (service overloaded?).", label, with_text)
        result = None
    if result is None:
        logger.info("Jobfind: retrying %s extraction after %ss.", label, SERVICE_RETRY_PAUSE)
        time.sleep(SERVICE_RETRY_PAUSE)
        result = _call()
    if result is None:
        logger.error("Jobfind: %s extraction failed twice; batch skipped (ads will be retried next run).", label)
        return [[] for _ in objects]
    return result


def _persist_batch(jobs: List[Job], organizations: List[Optional[Organization]]) -> int:
    if not jobs:
        return 0

    raw_texts = [
        text
        for i in range(len(jobs))
        for text in [
            jobs[i].title,
            jobs[i].description,
            *(
                (organizations[i].name, organizations[i].description)
                if organizations[i] is not None
                else ("", "")
            ),
        ]
    ]
    texts, translated_ok = translate_checked(raw_texts)

    for i, (job_title, job_description, org_name, org_description) in enumerate(_batched(texts, 4)):
        jobs[i].title = job_title
        jobs[i].description = job_description
        if organizations[i] is not None:
            organizations[i].name = org_name
            organizations[i].description = org_description

    job_skills = extract_checked(get_skills_from_iterable, jobs, ["title", "description"], "skill")
    found = sum(1 for s in job_skills if s)
    logger.info(
        "Jobfind: batch translated=%s, skills found for %s/%s ads.", translated_ok, found, len(jobs)
    )
    jobs, organizations, job_skills = filter_unskilled_jobs(jobs, organizations, job_skills)
    if not jobs:
        return 0

    job_occupations = extract_checked(get_occupations_from_iterable, jobs, ["title", "description"], "occupation")
    organization_skills = extract_checked(
        get_skills_from_iterable, organizations, ["name", "description"], "organization skill"
    )

    organization_skills_map = {
        org.source_id: organization_skills[i]
        for i, org in enumerate(organizations)
        if org is not None
    }

    inserted_organizations = Organization.objects.bulk_create(
        {org.source_id: org for org in organizations if org is not None}.values(),
        update_conflicts=True,
        update_fields=["name", "description", "url", "country"],
        unique_fields=["source", "source_id"],
    )
    organization_id_map = {org.source_id: org.id for org in inserted_organizations}

    OrganizationSkill.objects.bulk_create(
        [
            OrganizationSkill(organization_id=organization_id_map[org_source_id], skill_id=skill_id)
            for org_source_id, skills in organization_skills_map.items()
            if org_source_id in organization_id_map
            for skill_id in skills
        ],
        ignore_conflicts=True,
    )

    for job in jobs:
        job.organization_id = (
            organization_id_map.get(job.organization_source_id)
            if job.organization_source_id is not None
            else None
        )

    Job.objects.bulk_create(
        jobs,
        update_conflicts=True,
        update_fields=[
            "title",
            "description",
            "experience_level",
            "type",
            "location",
            "location_code",
            "nuts1",
            "nuts2",
            "nuts3",
            "upload_date",
            "organization",
        ],
        unique_fields=["source", "source_id"],
    )

    source_id_to_job = {
        j.source_id: j
        for j in Job.objects.filter(source=SOURCE, source_id__in=[job.source_id for job in jobs])
    }

    job_skill_objects: List[JobSkill] = []
    job_occupation_objects: List[JobOccupation] = []
    for i, job in enumerate(jobs):
        persisted = source_id_to_job.get(job.source_id)
        if not persisted:
            continue
        job_skill_objects += [JobSkill(job_id=persisted.id, skill_id=skill_id) for skill_id in job_skills[i]]
        job_occupation_objects += [
            JobOccupation(job_id=persisted.id, occupation_id=occupation_id)
            for occupation_id in job_occupations[i]
        ]

    JobSkill.objects.bulk_create(job_skill_objects, ignore_conflicts=True)
    JobOccupation.objects.bulk_create(job_occupation_objects, ignore_conflicts=True)
    return len(jobs)


# --------------------------------------------------------------------------- #
# Entry point                                                                  #
# --------------------------------------------------------------------------- #


def insert_jobs(limit: Optional[int] = None, skip_existing: bool = True) -> None:
    """Import Greek job ads from jobfind.gr.

    ``limit`` caps the number of ad pages fetched (for manual smoke tests; it is
    NOT a dry run — whatever is fetched is written).
    ``skip_existing`` skips ads whose UUID is already stored, so a weekly run only
    fetches new postings. Pass False to refresh everything.
    """
    logger.info("Inserting jobs and organizations from %s.", BASE_URL)

    session = requests.Session()
    session.headers.update(HEADERS)

    ad_ids = collect_ad_ids(session)
    if not ad_ids:
        return
    logger.info("Jobfind: %s ads listed.", len(ad_ids))

    if skip_existing:
        existing = set(
            Job._base_manager.filter(source=SOURCE, source_id__in=ad_ids).values_list("source_id", flat=True)
        )
        ad_ids = [i for i in ad_ids if i not in existing]
        logger.info("Jobfind: %s ads already stored, %s new to fetch.", len(existing), len(ad_ids))

    if limit is not None:
        ad_ids = ad_ids[:limit]

    processed = inserted = failed = 0
    for batch_number, batch in enumerate(_batched(ad_ids, BATCH_SIZE), start=1):
        jobs: List[Job] = []
        organizations: List[Optional[Organization]] = []

        for ad_id in batch:
            processed += 1
            response = _get(session, ad_url(ad_id))
            if response is None:
                failed += 1
                continue
            try:
                parsed = parse_ad(response.text, ad_id)
            except Exception as e:
                logger.error("Jobfind: failed to parse %s", ad_url(ad_id))
                logger.error(e, exc_info=True)
                failed += 1
                continue
            if parsed is None:
                logger.warning("Jobfind: no JobPosting data on %s; skipped.", ad_url(ad_id))
                failed += 1
                continue
            jobs.append(parsed[0])
            organizations.append(parsed[1])

        try:
            inserted += _persist_batch(jobs, organizations)
        except Exception as e:
            logger.error("Jobfind: failed to persist batch %s", batch_number)
            logger.error(e, exc_info=True)

        logger.info(
            "Jobfind: batch %s done (%s/%s ads processed, %s inserted/updated, %s failed).",
            batch_number,
            processed,
            len(ad_ids),
            inserted,
            failed,
        )
        time.sleep(BATCH_PAUSE)

    logger.info(
        "Jobfind: finished. %s ads processed, %s inserted/updated, %s failed.",
        processed,
        inserted,
        failed,
    )
