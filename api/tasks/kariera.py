# from datetime import datetime, timedelta
# from typing import Dict, Iterable, Iterator, List, Tuple, Union
# import csv
# import logging
# import re
# import time
# import unicodedata
# from difflib import SequenceMatcher
# from functools import lru_cache
# from pathlib import Path

# from bs4 import BeautifulSoup
# import requests

# from api.models import Job, Organization, JobOccupation, JobSkill, OrganizationSkill
# from api.tasks._helpers import (
#     get_skills_from_iterable,
#     get_occupations_from_iterable,
#     translate_texts_fast,
#     filter_unskilled_jobs,
# )
# from api.tasks._nuts_mapper import map_nuts_labels


# logger = logging.getLogger(__name__)

# BASE_URLS = [
#     "https://kariera.gr",
#     # "https://kariera.fr",
#     # "https://jobs.de",
#     "https://lesjeudis.com",
# ]

# COUNTRY_MAP = {
#     "https://kariera.gr": "Greece",
#     "https://kariera.fr": "France",
#     "https://jobs.de": "Germany",
#     "https://lesjeudis.com": "France",
# }

# COUNTRY_CODE_MAP = {
#     "https://kariera.gr": "EL",
#     "https://kariera.fr": "FR",
#     "https://jobs.de": "DE",
#     "https://lesjeudis.com": "FR",
# }

# NUTS_EL_FILE = Path(__file__).resolve().parent / "data" / "nuts_official_2024_el.csv"

# # Common English aliases from kariera.gr location strings to NUTS-3 codes.
# EL_LOCATION_ALIAS_TO_NUTS3 = {
#     "athens": "EL303",
#     "athina": "EL303",
#     "thessaloniki": "EL522",
#     "piraeus": "EL307",
#     "peiraias": "EL307",
#     "patras": "EL632",
#     "larissa": "EL612",
#     "heraklion": "EL431",
#     "iraklio": "EL431",
#     "chania": "EL434",
#     "ioannina": "EL543",
#     "volos": "EL613",
#     "kavala": "EL515",
#     "serres": "EL526",
#     "drama": "EL514",
#     "kozani": "EL531",
#     "xanthi": "EL512",
#     "rhodes": "EL421",
#     "rodos": "EL421",
#     "lesvos": "EL411",
#     "lesbos": "EL411",
#     "samos": "EL412",
#     "corfu": "EL622",
# }

# GREEK_TO_LATIN_MAP = str.maketrans(
#     {
#         "α": "a",
#         "β": "v",
#         "γ": "g",
#         "δ": "d",
#         "ε": "e",
#         "ζ": "z",
#         "η": "i",
#         "θ": "th",
#         "ι": "i",
#         "κ": "k",
#         "λ": "l",
#         "μ": "m",
#         "ν": "n",
#         "ξ": "x",
#         "ο": "o",
#         "π": "p",
#         "ρ": "r",
#         "σ": "s",
#         "ς": "s",
#         "τ": "t",
#         "υ": "y",
#         "φ": "f",
#         "χ": "ch",
#         "ψ": "ps",
#         "ω": "o",
#         "Α": "A",
#         "Β": "V",
#         "Γ": "G",
#         "Δ": "D",
#         "Ε": "E",
#         "Ζ": "Z",
#         "Η": "I",
#         "Θ": "Th",
#         "Ι": "I",
#         "Κ": "K",
#         "Λ": "L",
#         "Μ": "M",
#         "Ν": "N",
#         "Ξ": "X",
#         "Ο": "O",
#         "Π": "P",
#         "Ρ": "R",
#         "Σ": "S",
#         "Τ": "T",
#         "Υ": "Y",
#         "Φ": "F",
#         "Χ": "Ch",
#         "Ψ": "Ps",
#         "Ω": "O",
#     }
# )


# def _strip_accents(value: str) -> str:
#     normalized = unicodedata.normalize("NFKD", value or "")
#     return "".join(ch for ch in normalized if not unicodedata.combining(ch))


# def _to_latin(value: str) -> str:
#     return _strip_accents(value).translate(GREEK_TO_LATIN_MAP)


# def _normalize_text(value: str) -> str:
#     value = _strip_accents((value or "").strip().lower())
#     value = re.sub(r"[^0-9a-zA-Z\u0370-\u03FF]+", " ", value)
#     return re.sub(r"\s+", " ", value).strip()


# def _label_variants(label: str) -> List[str]:
#     parts = [label] + [p for p in re.split(r"[,/()–—-]+", label) if p.strip()]
#     variants = set()
#     for item in parts:
#         normalized = _normalize_text(item)
#         latin_normalized = _normalize_text(_to_latin(item))
#         if normalized:
#             variants.add(normalized)
#         if latin_normalized:
#             variants.add(latin_normalized)
#     return [v for v in variants if len(v) >= 3]


# @lru_cache(maxsize=1)
# def _load_el_nuts() -> Tuple[Dict[int, Dict[str, str]], Dict[int, List[Tuple[str, str]]]]:
#     labels_by_level: Dict[int, Dict[str, str]] = {1: {}, 2: {}, 3: {}}
#     search_by_level: Dict[int, List[Tuple[str, str]]] = {1: [], 2: [], 3: []}

#     if not NUTS_EL_FILE.exists():
#         return labels_by_level, search_by_level

#     with NUTS_EL_FILE.open(encoding="utf-8", newline="") as file:
#         for row in csv.DictReader(file):
#             try:
#                 level = int(row["nuts_level"])
#             except (TypeError, ValueError):
#                 continue
#             if level not in {1, 2, 3}:
#                 continue

#             code = (row.get("nuts_code") or "").strip()
#             label = (row.get("nuts_label") or "").strip()
#             if not code or not label:
#                 continue

#             labels_by_level[level][code] = label
#             search_by_level[level].extend((variant, code) for variant in _label_variants(label))

#     return labels_by_level, search_by_level


# def _location_candidates(location: str, country: str) -> List[str]:
#     if not location:
#         return []

#     country_normalized = _normalize_text(country)
#     parts = [part.strip() for part in location.split(",") if part.strip()]
#     parts = [part for part in parts if _normalize_text(part) != country_normalized]
#     if not parts:
#         parts = [location]

#     candidates = {}
#     for text in [" ".join(parts)] + parts:
#         normalized = _normalize_text(text)
#         latin_normalized = _normalize_text(_to_latin(text))
#         if normalized and normalized not in {"greece", "ellada", "remote"}:
#             candidates[normalized] = None
#         if latin_normalized and latin_normalized not in {"greece", "ellada", "remote"}:
#             candidates[latin_normalized] = None

#     return sorted(candidates.keys(), key=len, reverse=True)


# def _find_best_nuts_code(
#     candidates: List[str], search_rows: List[Tuple[str, str]]
# ) -> Union[str, None]:
#     best_code = None
#     best_score = -1.0

#     for candidate in candidates:
#         for variant, code in search_rows:
#             if candidate == variant:
#                 score = 1000 + len(variant)
#             elif candidate in variant or variant in candidate:
#                 score = 800 + min(len(candidate), len(variant))
#             else:
#                 ratio = SequenceMatcher(None, candidate, variant).ratio()
#                 if ratio < 0.88:
#                     continue
#                 score = ratio * 100

#             if score > best_score:
#                 best_score = score
#                 best_code = code

#     return best_code


# def get_nuts_labels_for_kariera_job(
#     location: str, location_code: str, source: str
# ) -> Tuple[Union[str, None], Union[str, None], Union[str, None]]:
#     _ = source  # kept for compatibility with existing call site
#     return map_nuts_labels(location, location_code)


# def batched(iterable: Iterable, batch_size: int) -> Iterator[List]:
#     # Yield successive n-sized chunks from the iterable.
#     batch: List = []
#     for item in iterable:
#         batch.append(item)
#         if len(batch) == batch_size:
#             yield batch
#             batch = []

#     # Yield any remaining items in the batch that didn't fill up
#     if batch:
#         yield batch


# def parse_upload_date(upload_date: str) -> datetime.date:
#     upload_date = upload_date.lower()

#     if any(
#         unit in upload_date
#         for unit in ["minute", "minutes", "second", "seconds", "hour", "hours"]
#     ):
#         return datetime.today().date()

#     if "a day" in upload_date:
#         return (datetime.today() - timedelta(days=1)).date()

#     if "day" in upload_date:
#         days = int(re.search(r"(\d+)", upload_date).group(1))
#         return (datetime.today() - timedelta(days=days)).date()

#     if "a month" in upload_date:
#         return (datetime.today() - timedelta(days=30)).date()

#     if "month" in upload_date:
#         months = int(re.search(r"(\d+)", upload_date).group(1))
#         return (datetime.today() - timedelta(days=months * 30)).date()

#     return None


# def get_organization(relative_org_url: str, base_url: str, source: str) -> Organization:
#     url = f"{base_url}{relative_org_url}"
#     soup = BeautifulSoup(requests.get(url, timeout=30).text, "html.parser")

#     site = soup.select_one("[data-testid='company-website-visit-link']")
#     name_element = soup.select_one(".JobCompanyName_name__V9AaS")

#     desc = BeautifulSoup(
#         soup.select_one("meta[property='og:description']")["content"],
#         "html.parser",
#     )
#     site = site.get("href") if site is not None else url

#     # jobs.de and lesjeudis.com the desc and name are the same
#     if (
#         desc is not None
#         and name_element is not None
#         and desc.get_text() != name_element.get_text()
#     ):
#         desc = desc.get_text()
#     else:
#         desc = ""

#     # Keep the slug part of the URL as source_id (may be non-numeric)
#     org_source_id = url.rstrip("/").split("/")[-1].split("?")[0]

#     return Organization(
#         name="" if name_element is None else name_element.get_text(),
#         description=desc,
#         url=site,
#         country=COUNTRY_MAP[base_url],
#         city=None,
#         postcode=None,
#         street=None,
#         source=source,
#         source_id=org_source_id,
#     )


# def insert_jobs():
#     for base_url in BASE_URLS:
#         logger.info(f"Inserting jobs and organizations from {base_url}.")

#         source = base_url.split("//")[-1]
#         site_url = requests.get(f"{base_url}/en/jobs?page=0&limit=100", timeout=30)
#         soup = BeautifulSoup(site_url.text, "html.parser")

#         # Select the last pagination item directly using the :last-child CSS pseudo-class
#         max_page = int(soup.select(".ant-pagination-item")[-1].get_text())
#         logger.info(f"Kariera: max_page for {base_url} is {max_page}")

#         # Fetch all jobs of a page
#         for page in range(max_page):
#             logger.info(f"Kariera: processing page {page + 1}/{max_page} for {base_url}")
#             site_url = requests.get(f"{base_url}/en/jobs?page={page}&limit=100", timeout=30)
#             soup = BeautifulSoup(site_url.text, "html.parser")
#             job_urls = [
#                 f"{base_url}{a['href']}"
#                 for a in soup.select(".BaseJobCard_jobTitle__ehsas")
#             ]

#             jobs: List[Job] = []
#             organizations: List[Union[Organization, None]] = []

#             for job_url in job_urls:
#                 try:
#                     soup = BeautifulSoup(requests.get(job_url, timeout=30).text, "html.parser")

#                     relative_org_url = soup.select_one(
#                         ".JobCompanyName_name__V9AaS"
#                     ).get("href")
#                     organization = (
#                         get_organization(relative_org_url, base_url, source)
#                         if relative_org_url is not None
#                         else None
#                     )
#                     organizations.append(organization)

#                     job_details = [
#                         tag.get_text(strip=True)
#                         for tag in soup.select(".JobDetail_value__1yhn_")
#                         if tag.get_text(strip=True)  # ensures we capture non-empty text
#                     ]

#                     location, upload_date, minimum_level, job_type = job_details[:4]

#                     job_location = f"{location}, {COUNTRY_MAP[base_url]}"
#                     nuts1, nuts2, nuts3 = get_nuts_labels_for_kariera_job(
#                         location=job_location,
#                         location_code=COUNTRY_CODE_MAP[base_url],
#                         source=source,
#                     )

#                     job = Job(
#                         title=soup.select_one(".JobTitle_title__irhyN").get_text(),
#                         description=soup.select_one(
#                             ".HtmlRenderer_renderer__mr82C"
#                         ).get_text(),
#                         experience_level=minimum_level,
#                         type=job_type,
#                         location=job_location,
#                         location_code=COUNTRY_CODE_MAP[base_url],
#                         nuts1=nuts1,
#                         nuts2=nuts2,
#                         nuts3=nuts3,
#                         upload_date=parse_upload_date(upload_date),
#                         source=source,
#                         source_id=int(job_url.rstrip("/").split("/")[-1].split("?")[0]),
#                     )

#                     # Store the organization_source_id because it will be mapped later
#                     job.organization_source_id = (
#                         organization.source_id if organization is not None else None
#                     )
#                     jobs.append(job)

#                 except Exception as e:
#                     logger.error(
#                         f"Exception occurred while fetching jobs from {base_url}."
#                     )
#                     logger.error(e, exc_info=True)
#                     # Wait 2 minutes before retrying in case of network error
#                     time.sleep(60 * 2)

#             # Translate texts in batch
#             raw_texts = [
#                 text
#                 for i in range(len(jobs))
#                 for text in [
#                     jobs[i].title,
#                     jobs[i].description,
#                     *(
#                         (organizations[i].name, organizations[i].description)
#                         if organizations[i] is not None
#                         else ("", "")
#                     ),
#                 ]
#             ]

#             try:
#                 texts = translate_texts_fast(raw_texts)
#             except Exception as e:
#                 logger.warning(
#                     "Kariera: translation failed, using original texts. Error: %s", e
#                 )
#                 texts = raw_texts

#             for i, (
#                 job_title,
#                 job_description,
#                 organization_title,
#                 organization_description,
#             ) in enumerate(batched(texts, 4)):
#                 jobs[i].title = job_title
#                 jobs[i].description = job_description
#                 if organizations[i] is not None:
#                     organizations[i].name = organization_title
#                     organizations[i].description = organization_description

#             logger.info(f"Kariera: finished page {page + 1}/{max_page} for {base_url}")

#             # Extract Skills and Occupations from the jobs and organizations
#             job_skills = get_skills_from_iterable(jobs, ["title", "description"])
#             jobs, organizations, job_skills = filter_unskilled_jobs(
#                 jobs, organizations, job_skills
#             )

#             job_occupations = get_occupations_from_iterable(
#                 jobs, ["title", "description"]
#             )

#             organization_skills = get_skills_from_iterable(
#                 organizations, ["name", "description"]
#             )

#             # Insert organizations and their skills
#             # Create a map, because alignment will be lost after insertion because None(s) are filtered out
#             organization_skills_map = {
#                 org.source_id: organization_skills[i]
#                 for i, org in enumerate(organizations)
#                 if org is not None
#             }

#             inserted_organizations = Organization.objects.bulk_create(
#                 {
#                     org.source_id: org for org in organizations if org is not None
#                 }.values(),
#                 update_conflicts=True,
#                 update_fields=["name", "description", "url", "country"],
#                 unique_fields=["source", "source_id"],
#             )

#             organization_id_map = {
#                 org.source_id: org.id for org in inserted_organizations
#             }

#             OrganizationSkill.objects.bulk_create(
#                 [
#                     OrganizationSkill(
#                         organization_id=organization_id_map[org_source_id],
#                         skill_id=skill_id,
#                     )
#                     for org_source_id, org_skills in organization_skills_map.items()
#                     for skill_id in org_skills
#                 ],
#                 ignore_conflicts=True,
#             )

#             # Make jobs pointing to the correct related organizations
#             for job in jobs:
#                 job.organization_id = (
#                     organization_id_map[job.organization_source_id]
#                     if job.organization_source_id is not None
#                     else None
#                 )

#             # Insert Jobs and their Skills and Occupations from the page
#             count_before_insert = Job._base_manager.filter(source=source).count()
#             created_jobs = Job.objects.bulk_create(
#                 jobs,
#                 update_conflicts=True,
#                 update_fields=[
#                     "title",
#                     "description",
#                     "experience_level",
#                     "type",
#                     "location",
#                     "location_code",
#                     "nuts1",
#                     "nuts2",
#                     "nuts3",
#                     "upload_date",
#                 ],
#                 unique_fields=["source", "source_id"],
#             )

#             # Fetch persisted jobs (created or updated) to ensure we have IDs
#             source_id_to_job = {
#                 j.source_id: j
#                 for j in Job.objects.filter(
#                     source=source, source_id__in=[job.source_id for job in jobs]
#                 )
#             }

#             job_skill_objects: List[JobSkill] = []
#             job_occupation_objects: List[JobOccupation] = []

#             for i, job in enumerate(jobs):
#                 persisted = source_id_to_job.get(job.source_id)
#                 if not persisted:
#                     continue

#                 job_skill_objects += [
#                     JobSkill(job_id=persisted.id, skill_id=skill_id)
#                     for skill_id in job_skills[i]
#                 ]
#                 job_occupation_objects += [
#                     JobOccupation(job_id=persisted.id, occupation_id=occupation_id)
#                     for occupation_id in job_occupations[i]
#                 ]

#             JobSkill.objects.bulk_create(job_skill_objects, ignore_conflicts=True)
#             JobOccupation.objects.bulk_create(
#                 job_occupation_objects, ignore_conflicts=True
#             )

#             logger.info(f"Inserted page {page} from {base_url}")

from datetime import datetime, timedelta
from typing import Dict, Iterable, Iterator, List, Tuple, Union
import csv
import logging
import re
import time
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from bs4 import BeautifulSoup
import requests
import json
from urllib.parse import urljoin, urlsplit
from curl_cffi import requests as kariera_http
from django.db import transaction

from api.models import Job, Organization, JobOccupation, JobSkill, OrganizationSkill
from api.tasks._helpers import (
    get_skills_from_iterable,
    get_occupations_from_iterable,
    translate_texts_fast,
    filter_unskilled_jobs,
)
from api.tasks._nuts_mapper import map_nuts_labels


logger = logging.getLogger(__name__)

BASE_URLS = [
    "https://kariera.gr",
    # "https://kariera.fr",
    # "https://jobs.de",
    # "https://lesjeudis.com" was rebuilt as a JavaScript app in 2026 and no longer
    # shares kariera.gr's HTML structure. It is now imported by api.tasks.lesjeudis,
    # which insert_jobs() below calls so the existing weekly schedule covers both.
]

REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SkillabTracker/1.0; +https://skillab-tracker.csd.auth.gr)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9,el;q=0.8",
}

COUNTRY_MAP = {
    "https://kariera.gr": "Greece",
    "https://kariera.fr": "France",
    "https://jobs.de": "Germany",
    "https://lesjeudis.com": "France",
}

COUNTRY_CODE_MAP = {
    "https://kariera.gr": "EL",
    "https://kariera.fr": "FR",
    "https://jobs.de": "DE",
    "https://lesjeudis.com": "FR",
}

NUTS_EL_FILE = Path(__file__).resolve().parent / "data" / "nuts_official_2024_el.csv"

# Common English aliases from kariera.gr location strings to NUTS-3 codes.
EL_LOCATION_ALIAS_TO_NUTS3 = {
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
    value = re.sub(r"[^0-9a-zA-Z\u0370-\u03FF]+", " ", value)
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
def _load_el_nuts() -> Tuple[Dict[int, Dict[str, str]], Dict[int, List[Tuple[str, str]]]]:
    labels_by_level: Dict[int, Dict[str, str]] = {1: {}, 2: {}, 3: {}}
    search_by_level: Dict[int, List[Tuple[str, str]]] = {1: [], 2: [], 3: []}

    if not NUTS_EL_FILE.exists():
        return labels_by_level, search_by_level

    with NUTS_EL_FILE.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            try:
                level = int(row["nuts_level"])
            except (TypeError, ValueError):
                continue
            if level not in {1, 2, 3}:
                continue

            code = (row.get("nuts_code") or "").strip()
            label = (row.get("nuts_label") or "").strip()
            if not code or not label:
                continue

            labels_by_level[level][code] = label
            search_by_level[level].extend((variant, code) for variant in _label_variants(label))

    return labels_by_level, search_by_level


def _location_candidates(location: str, country: str) -> List[str]:
    if not location:
        return []

    country_normalized = _normalize_text(country)
    parts = [part.strip() for part in location.split(",") if part.strip()]
    parts = [part for part in parts if _normalize_text(part) != country_normalized]
    if not parts:
        parts = [location]

    candidates = {}
    for text in [" ".join(parts)] + parts:
        normalized = _normalize_text(text)
        latin_normalized = _normalize_text(_to_latin(text))
        if normalized and normalized not in {"greece", "ellada", "remote"}:
            candidates[normalized] = None
        if latin_normalized and latin_normalized not in {"greece", "ellada", "remote"}:
            candidates[latin_normalized] = None

    return sorted(candidates.keys(), key=len, reverse=True)


def _find_best_nuts_code(
    candidates: List[str], search_rows: List[Tuple[str, str]]
) -> Union[str, None]:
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


def get_nuts_labels_for_kariera_job(
    location: str, location_code: str, source: str
) -> Tuple[Union[str, None], Union[str, None], Union[str, None]]:
    _ = source  # kept for compatibility with existing call site
    return map_nuts_labels(location, location_code)


def batched(iterable: Iterable, batch_size: int) -> Iterator[List]:
    # Yield successive n-sized chunks from the iterable.
    batch: List = []
    for item in iterable:
        batch.append(item)
        if len(batch) == batch_size:
            yield batch
            batch = []

    # Yield any remaining items in the batch that didn't fill up
    if batch:
        yield batch


def parse_upload_date(upload_date: str) -> datetime.date:
    upload_date = upload_date.lower()

    if any(
        unit in upload_date
        for unit in ["minute", "minutes", "second", "seconds", "hour", "hours"]
    ):
        return datetime.today().date()

    if "a day" in upload_date:
        return (datetime.today() - timedelta(days=1)).date()

    if "day" in upload_date:
        days = int(re.search(r"(\d+)", upload_date).group(1))
        return (datetime.today() - timedelta(days=days)).date()

    if "a month" in upload_date:
        return (datetime.today() - timedelta(days=30)).date()

    if "month" in upload_date:
        months = int(re.search(r"(\d+)", upload_date).group(1))
        return (datetime.today() - timedelta(days=months * 30)).date()

    return None


class KarieraReadError(RuntimeError):
    """The source did not provide a valid page or record."""


SOURCE = "kariera.gr"
START_URL = "https://www.kariera.gr/en/jobs?limit=100"
REQUEST_TIMEOUT = 30
EMPLOYMENT_TYPES = {
    "FULL_TIME": "Full-time",
    "PART_TIME": "Part-time",
    "FULL_TIME_PART_TIME": "Full-time / Part-time",
    "SEASONAL": "Seasonal",
    "CONTRACTOR": "Contract / Freelance / Self-employed",
    "CONTRACT": "Contract / Freelance / Self-employed",
    "INTERN": "Internship / Apprenticeship",
    "VOLUNTEER": "Volunteer",
}


def _source_url(value, base=START_URL):
    url = urljoin(base, value)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"kariera.gr", "www.kariera.gr"}:
        raise KarieraReadError("Unexpected source URL")
    return url


def _new_session():
    return kariera_http.Session()


def _get_page(session, url):
    url = _source_url(url)
    try:
        response = session.get(
            url, headers=REQUEST_HEADERS, impersonate="chrome",
            timeout=REQUEST_TIMEOUT, allow_redirects=True,
        )
    except Exception as exc:
        raise KarieraReadError("Kariera request failed: " + type(exc).__name__) from exc
    _source_url(response.url)
    if response.status_code != 200 or response.headers.get("cf-mitigated") == "challenge":
        raise KarieraReadError("Kariera returned HTTP " + str(response.status_code))
    soup = BeautifulSoup(response.content, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if "Cloudflare" in title or title == "Just a moment...":
        raise KarieraReadError("Kariera returned a challenge page")
    return soup, response.url


def _structured_objects(soup):
    def walk(value):
        if isinstance(value, list):
            for child in value:
                yield from walk(child)
        elif isinstance(value, dict):
            yield value
            if "@graph" in value:
                yield from walk(value["@graph"])
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            yield from walk(json.loads(tag.get_text()))
        except (ValueError, TypeError):
            continue


def _has_type(value, wanted):
    kind = value.get("@type")
    return kind == wanted or isinstance(kind, list) and wanted in kind


def _listing(soup, url):
    links = []
    for tag in soup.select("a.job-title-link[href]"):
        link = _source_url(tag["href"], url)
        if re.search(r"/[0-9]+$", urlsplit(link).path) and link not in links:
            links.append(link)
    if not links:
        empty = any(_has_type(obj, "ItemList") and obj.get("numberOfItems") == 0 for obj in _structured_objects(soup))
        if not empty:
            raise KarieraReadError("Listing contains no recognizable job links")
        return [], None
    next_tag = soup.select_one('a[aria-label="Go to next page"][href], a[rel="next"][href]')
    next_url = None
    if next_tag is not None and next_tag.get("aria-disabled") != "true":
        next_url = _source_url(next_tag["href"], url)
    return links, next_url


def _plain_text(value):
    if not isinstance(value, str):
        return ""
    return BeautifulSoup(value, "html.parser").get_text(" ", strip=True)


def _job_source_id(url):
    value = urlsplit(url).path.rstrip("/").split("/")[-1]
    if not value.isdigit():
        raise KarieraReadError("Job URL has no numeric source ID")
    return value


def _parse_job(soup, url):
    source_id = _job_source_id(url)
    posting = None
    for obj in _structured_objects(soup):
        if not _has_type(obj, "JobPosting"):
            continue
        identifier = obj.get("identifier") or {}
        identifier = identifier.get("value") if isinstance(identifier, dict) else identifier
        if str(identifier) == source_id:
            posting = obj
            break
    if posting is None:
        raise KarieraReadError("No matching JobPosting identifier")
    title = _plain_text(posting.get("title"))
    description = _plain_text(posting.get("description"))
    if not title or len(title) > Job._meta.get_field("title").max_length or not description:
        raise KarieraReadError("Missing or invalid job text")
    try:
        upload_date = datetime.fromisoformat(posting["datePosted"].replace("Z", "+00:00")).date()
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise KarieraReadError("Missing or invalid publication date") from exc
    job_location = posting.get("jobLocation") or {}
    if isinstance(job_location, list):
        job_location = next((x for x in job_location if isinstance(x, dict)), {})
    address = job_location.get("address") or {} if isinstance(job_location, dict) else {}
    if not isinstance(address, dict):
        address = {}
    locality = address.get("addressLocality") or address.get("addressRegion") or ""
    if not isinstance(locality, str):
        locality = ""
    location = ", ".join(p for p in [locality.strip(), "Greece"] if p)
    nuts1, nuts2, nuts3 = map_nuts_labels(location, "EL")
    employment = posting.get("employmentType")
    if isinstance(employment, list):
        employment = " / ".join(EMPLOYMENT_TYPES.get(x, x) for x in employment if isinstance(x, str))
    else:
        employment = EMPLOYMENT_TYPES.get(employment, employment) if isinstance(employment, str) else None
    experience = posting.get("experienceRequirements")
    experience = _plain_text(experience) if isinstance(experience, str) else None
    job = Job(
        title=title, description=description, experience_level=experience,
        type=employment, location=location, location_code="EL",
        nuts1=nuts1, nuts2=nuts2, nuts3=nuts3, upload_date=upload_date,
        source=SOURCE, source_id=source_id,
    )
    organization = posting.get("hiringOrganization") or {}
    name = organization.get("name") or "" if isinstance(organization, dict) else ""
    normalize = lambda text: re.sub(r"\W+", "", _strip_accents(text).casefold())
    company_url = None
    for tag in soup.select("a[href]"):
        if "/companies/" not in tag["href"]:
            continue
        if name and normalize(tag.get_text(" ", strip=True)) == normalize(name):
            company_url = _source_url(tag["href"], url)
            break
    return job, company_url


def get_organization(relative_org_url, base_url, source, session=None):
    if source != SOURCE:
        raise KarieraReadError("Organization source changed")
    if session is None:
        with _new_session() as owned:
            return get_organization(relative_org_url, base_url, source, owned)
    soup, url = _get_page(session, _source_url(relative_org_url, base_url))
    heading = soup.select_one("h1")
    name = heading.get_text(" ", strip=True) if heading else ""
    if not name:
        raise KarieraReadError("Organization has no name")
    website = soup.select_one("[data-testid='company-website-visit-link'][href]")
    description = soup.select_one("[data-testid='company-description']")
    return Organization(
        name=name, description=description.get_text(" ", strip=True) if description else "",
        url=website["href"] if website else url, country="Greece",
        city=None, postcode=None, street=None, source=SOURCE,
        source_id=urlsplit(url).path.rstrip("/").split("/")[-1],
    )


def _validate_result_rows(rows, expected, label):
    if not isinstance(rows, list) or len(rows) != expected:
        raise KarieraReadError(label + " result count mismatch")
    if any(not isinstance(row, list) or any(not isinstance(value, str) for value in row) for row in rows):
        raise KarieraReadError(label + " returned invalid identifiers")


def _prepare_existing_values(jobs, organizations):
    existing_jobs = {obj.source_id: obj for obj in Job.objects.filter(source=SOURCE, source_id__in=[j.source_id for j in jobs])}
    existing_orgs = {obj.source_id: obj for obj in Organization.objects.filter(source=SOURCE, source_id__in=[o.source_id for o in organizations if o])}
    for job in jobs:
        old = existing_jobs.get(job.source_id)
        if old is not None:
            for field in ["experience_level", "type", "nuts1", "nuts2", "nuts3"]:
                if getattr(job, field) in (None, ""):
                    setattr(job, field, getattr(old, field))
            job._existing_organization_id = old.organization_id
    for org in organizations:
        if org is None:
            continue
        old = existing_orgs.get(org.source_id)
        if old is not None:
            if not org.description:
                org.description = old.description
            if not org.url or urlsplit(org.url).hostname in {"kariera.gr", "www.kariera.gr"}:
                org.url = old.url or org.url


def _persist_batch(jobs, organizations, source=SOURCE):
    if len(jobs) != len(organizations):
        raise KarieraReadError("Job/organization alignment mismatch")
    if source != SOURCE or any(j.source != SOURCE or not isinstance(j.source_id, str) for j in jobs):
        raise KarieraReadError("Job identity contract changed")
    if any(o is not None and o.source != SOURCE for o in organizations):
        raise KarieraReadError("Organization identity contract changed")
    if not jobs:
        return 0
    _prepare_existing_values(jobs, organizations)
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

    try:
        texts = translate_texts_fast(raw_texts)
    except Exception as e:
        logger.warning(
            "Kariera: translation failed, using original texts. Error: %s", e
        )
        texts = raw_texts

    if not isinstance(texts, list) or len(texts) != len(raw_texts) or any(not isinstance(v, str) for v in texts):
        raise KarieraReadError("Translation result count mismatch")

    for i, (
        job_title,
        job_description,
        organization_title,
        organization_description,
    ) in enumerate(batched(texts, 4)):
        jobs[i].title = job_title
        jobs[i].description = job_description
        if organizations[i] is not None:
            organizations[i].name = organization_title
            organizations[i].description = organization_description



    # Extract Skills and Occupations from the jobs and organizations
    job_skills = get_skills_from_iterable(jobs, ["title", "description"])
    _validate_result_rows(job_skills, len(jobs), "skills")
    jobs, organizations, job_skills = filter_unskilled_jobs(
        jobs, organizations, job_skills
    )

    job_occupations = get_occupations_from_iterable(
        jobs, ["title", "description"]
    )
    _validate_result_rows(job_occupations, len(jobs), "occupations")

    organization_skills = get_skills_from_iterable(
        organizations, ["name", "description"]
    )

    _validate_result_rows(organization_skills, len(organizations), "organization skills")

    # Insert organizations and their skills
    # Create a map, because alignment will be lost after insertion because None(s) are filtered out
    with transaction.atomic():
        organization_skills_map = {
            org.source_id: organization_skills[i]
            for i, org in enumerate(organizations)
            if org is not None
        }

        inserted_organizations = Organization.objects.bulk_create(
            {
                org.source_id: org for org in organizations if org is not None
            }.values(),
            update_conflicts=True,
            update_fields=["name", "description", "url", "country"],
            unique_fields=["source", "source_id"],
        )

        organization_id_map = {
            org.source_id: org.id for org in inserted_organizations
        }

        OrganizationSkill.objects.bulk_create(
            [
                OrganizationSkill(
                    organization_id=organization_id_map[org_source_id],
                    skill_id=skill_id,
                )
                for org_source_id, org_skills in organization_skills_map.items()
                for skill_id in org_skills
            ],
            ignore_conflicts=True,
        )

        # Make jobs pointing to the correct related organizations
        for job in jobs:
            job.organization_id = (
                organization_id_map[job.organization_source_id]
                if job.organization_source_id is not None
                else getattr(job, "_existing_organization_id", None)
            )

        # Insert Jobs and their Skills and Occupations from the page
        count_before_insert = Job._base_manager.filter(source=source).count()
        created_jobs = Job.objects.bulk_create(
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

        # Fetch persisted jobs (created or updated) to ensure we have IDs
        source_id_to_job = {
            j.source_id: j
            for j in Job.objects.filter(
                source=source, source_id__in=[job.source_id for job in jobs]
            )
        }

        job_skill_objects: List[JobSkill] = []
        job_occupation_objects: List[JobOccupation] = []

        for i, job in enumerate(jobs):
            persisted = source_id_to_job.get(job.source_id)
            if not persisted:
                continue

            job_skill_objects += [
                JobSkill(job_id=persisted.id, skill_id=skill_id)
                for skill_id in job_skills[i]
            ]
            job_occupation_objects += [
                JobOccupation(job_id=persisted.id, occupation_id=occupation_id)
                for occupation_id in job_occupations[i]
            ]

        JobSkill.objects.bulk_create(job_skill_objects, ignore_conflicts=True)
        JobOccupation.objects.bulk_create(
            job_occupation_objects, ignore_conflicts=True
        )

    return len(jobs)



def _import_kariera_jobs(limit=None, max_pages=None):
    if limit is not None and limit < 0 or max_pages is not None and max_pages < 0:
        raise ValueError("Negative import limit")
    if limit == 0 or max_pages == 0:
        return {"processed": 0, "persisted": 0, "skipped": 0}
    seen_pages, seen_jobs, companies = set(), set(), {}
    processed = persisted = skipped = pages = 0
    next_url = START_URL
    with _new_session() as session:
        while next_url:
            if max_pages is not None and pages >= max_pages:
                break
            if next_url in seen_pages:
                raise KarieraReadError("Pagination cycle detected")
            seen_pages.add(next_url)
            soup, current_url = _get_page(session, next_url)
            job_urls, following_url = _listing(soup, current_url)
            if following_url and all(_job_source_id(url) in seen_jobs for url in job_urls):
                raise KarieraReadError("Pagination returned no new jobs")
            jobs, organizations = [], []
            for job_url in job_urls:
                source_id = _job_source_id(job_url)
                if source_id in seen_jobs:
                    continue
                if limit is not None and processed >= limit:
                    break
                seen_jobs.add(source_id)
                job_soup, canonical_url = _get_page(session, job_url)
                processed += 1
                try:
                    job, company_url = _parse_job(job_soup, canonical_url)
                except KarieraReadError:
                    skipped += 1
                    logger.warning("Kariera: skipping invalid record %s", source_id)
                    continue
                organization = None
                if company_url:
                    if company_url not in companies:
                        companies[company_url] = get_organization(company_url, START_URL, SOURCE, session)
                    organization = companies[company_url]
                job.organization_source_id = organization.source_id if organization is not None else None
                jobs.append(job)
                organizations.append(organization)
            persisted += _persist_batch(jobs, organizations)
            pages += 1
            logger.info("Kariera: page %s, processed=%s, persisted=%s, skipped=%s", pages, processed, persisted, skipped)
            if limit is not None and processed >= limit:
                break
            next_url = following_url
    return {"processed": processed, "persisted": persisted, "skipped": skipped}


def insert_jobs():
    try:
        _import_kariera_jobs()
    except Exception:
        logger.exception("Kariera: import failed")
    finally:
        try:
            from api.tasks import lesjeudis
            lesjeudis.insert_jobs()
        except Exception:
            logger.exception("LesJeudis import failed")
