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


def get_organization(relative_org_url: str, base_url: str, source: str) -> Organization:
    url = f"{base_url}{relative_org_url}"
    soup = BeautifulSoup(requests.get(url, headers=REQUEST_HEADERS, timeout=30).text, "html.parser")

    site = soup.select_one("[data-testid='company-website-visit-link']")
    name_element = soup.select_one(".JobCompanyName_name__V9AaS")

    desc = BeautifulSoup(
        soup.select_one("meta[property='og:description']")["content"],
        "html.parser",
    )
    site = site.get("href") if site is not None else url

    # jobs.de and lesjeudis.com the desc and name are the same
    if (
        desc is not None
        and name_element is not None
        and desc.get_text() != name_element.get_text()
    ):
        desc = desc.get_text()
    else:
        desc = ""

    # Keep the slug part of the URL as source_id (may be non-numeric)
    org_source_id = url.rstrip("/").split("/")[-1].split("?")[0]

    return Organization(
        name="" if name_element is None else name_element.get_text(),
        description=desc,
        url=site,
        country=COUNTRY_MAP[base_url],
        city=None,
        postcode=None,
        street=None,
        source=source,
        source_id=org_source_id,
    )


def _get_max_page(base_url: str) -> Union[int, None]:
    """Return the number of listing pages, or None when the site cannot be scraped.

    Since 2026 kariera.gr serves a Cloudflare JavaScript challenge (HTTP 403,
    header ``cf-mitigated: challenge``) to non-browser clients. Previously this
    function's caller crashed with ``IndexError`` on the empty pagination list,
    which also prevented every later source in BASE_URLS from running.
    """
    try:
        response = requests.get(
            f"{base_url}/en/jobs?page=0&limit=100",
            headers=REQUEST_HEADERS,
            timeout=30,
        )
    except requests.RequestException as e:
        logger.error(f"Kariera: request to {base_url} failed: {e}")
        return None

    if response.status_code != 200:
        logger.error(
            f"Kariera: {base_url} returned HTTP {response.status_code} "
            f"(cf-mitigated={response.headers.get('cf-mitigated')}); "
            "the site is blocking non-browser requests, skipping this source."
        )
        return None

    soup = BeautifulSoup(response.text, "html.parser")
    pagination_items = soup.select(".ant-pagination-item")
    if not pagination_items:
        logger.error(
            f"Kariera: no pagination found on {base_url}; the page layout has "
            "changed or the listing is empty. Skipping this source."
        )
        return None

    try:
        return int(pagination_items[-1].get_text())
    except ValueError:
        logger.error(f"Kariera: could not read the page count on {base_url}.")
        return None


def insert_jobs():
    for base_url in BASE_URLS:
        logger.info(f"Inserting jobs and organizations from {base_url}.")

        source = base_url.split("//")[-1]
        max_page = _get_max_page(base_url)
        if max_page is None:
            continue
        logger.info(f"Kariera: max_page for {base_url} is {max_page}")

        # Fetch all jobs of a page
        for page in range(max_page):
            logger.info(f"Kariera: processing page {page + 1}/{max_page} for {base_url}")
            site_url = requests.get(f"{base_url}/en/jobs?page={page}&limit=100", headers=REQUEST_HEADERS, timeout=30)
            soup = BeautifulSoup(site_url.text, "html.parser")
            job_urls = [
                f"{base_url}{a['href']}"
                for a in soup.select(".BaseJobCard_jobTitle__ehsas")
            ]

            jobs: List[Job] = []
            organizations: List[Union[Organization, None]] = []

            for job_url in job_urls:
                try:
                    soup = BeautifulSoup(requests.get(job_url, headers=REQUEST_HEADERS, timeout=30).text, "html.parser")

                    relative_org_url = soup.select_one(
                        ".JobCompanyName_name__V9AaS"
                    ).get("href")
                    organization = (
                        get_organization(relative_org_url, base_url, source)
                        if relative_org_url is not None
                        else None
                    )
                    organizations.append(organization)

                    job_details = [
                        tag.get_text(strip=True)
                        for tag in soup.select(".JobDetail_value__1yhn_")
                        if tag.get_text(strip=True)  # ensures we capture non-empty text
                    ]

                    location, upload_date, minimum_level, job_type = job_details[:4]

                    job_location = f"{location}, {COUNTRY_MAP[base_url]}"
                    nuts1, nuts2, nuts3 = get_nuts_labels_for_kariera_job(
                        location=job_location,
                        location_code=COUNTRY_CODE_MAP[base_url],
                        source=source,
                    )

                    job = Job(
                        title=soup.select_one(".JobTitle_title__irhyN").get_text(),
                        description=soup.select_one(
                            ".HtmlRenderer_renderer__mr82C"
                        ).get_text(),
                        experience_level=minimum_level,
                        type=job_type,
                        location=job_location,
                        location_code=COUNTRY_CODE_MAP[base_url],
                        nuts1=nuts1,
                        nuts2=nuts2,
                        nuts3=nuts3,
                        upload_date=parse_upload_date(upload_date),
                        source=source,
                        source_id=int(job_url.rstrip("/").split("/")[-1].split("?")[0]),
                    )

                    # Store the organization_source_id because it will be mapped later
                    job.organization_source_id = (
                        organization.source_id if organization is not None else None
                    )
                    jobs.append(job)

                except Exception as e:
                    logger.error(
                        f"Exception occurred while fetching jobs from {base_url}."
                    )
                    logger.error(e, exc_info=True)
                    # Wait 2 minutes before retrying in case of network error
                    time.sleep(60 * 2)

            # Translate texts in batch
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

            logger.info(f"Kariera: finished page {page + 1}/{max_page} for {base_url}")

            # Extract Skills and Occupations from the jobs and organizations
            job_skills = get_skills_from_iterable(jobs, ["title", "description"])
            jobs, organizations, job_skills = filter_unskilled_jobs(
                jobs, organizations, job_skills
            )

            job_occupations = get_occupations_from_iterable(
                jobs, ["title", "description"]
            )

            organization_skills = get_skills_from_iterable(
                organizations, ["name", "description"]
            )

            # Insert organizations and their skills
            # Create a map, because alignment will be lost after insertion because None(s) are filtered out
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
                    else None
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

            logger.info(f"Inserted page {page} from {base_url}")

    # lesjeudis.com has its own importer since its 2026 redesign (see BASE_URLS).
    # It is called from here so the existing "Kariera using scraper" schedule
    # (api.tasks.kariera.insert_jobs) keeps covering it without a schedule change.
    try:
        from api.tasks import lesjeudis

        lesjeudis.insert_jobs()
    except Exception as e:
        logger.error("LesJeudis import failed.")
        logger.error(e, exc_info=True)