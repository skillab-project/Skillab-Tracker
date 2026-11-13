# """LesJeudis (https://lesjeudis.com) job importer.

# Why this module exists
# ----------------------
# lesjeudis.com used to be a clone of kariera.gr and was scraped by ``kariera.py``.
# In 2026 the site was rebuilt as a JavaScript application:

# * ``/en/jobs`` no longer exists (HTTP 404); listings live at ``/offers?page=N``.
# * Listing and offer pages are rendered client-side. The HTML returned to a plain
#   HTTP client contains only loading placeholders, so CSS selectors cannot work.

# What still works without JavaScript:

# * ``https://lesjeudis.com/sitemap/offre.xml`` lists every live offer URL with a
#   ``<lastmod>`` timestamp (discovered via ``/sitemap.xml``).
# * Every offer page embeds a schema.org ``JobPosting`` JSON-LD block (title,
#   short description, company, region, country, dates) and a ``<meta
#   name="description">`` of the form ``"<title> chez <company> · <region> · <contract>"``.

# So the importer is: sitemap -> offer URLs -> JSON-LD per offer -> Job/Organization
# upsert, reusing the same helpers and persistence pattern as ``kariera.py``.

# Known limitation: the JSON-LD description is a teaser, not the full posting text.
# Skill extraction therefore sees less text per job than it did with the old site.
# If the site's internal JSON API is identified later, ``_parse_offer`` is the only
# function that needs to change.
# """

# from datetime import datetime
# from typing import Dict, Iterable, Iterator, List, Optional, Tuple, Union
# import json
# import logging
# import re
# import time
# import unicodedata
# import xml.etree.ElementTree as ET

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

# BASE_URL = "https://lesjeudis.com"
# SITEMAP_URL = f"{BASE_URL}/sitemap/offre.xml"
# SOURCE = "lesjeudis.com"  # unchanged from the old scraper so existing rows stay linked
# COUNTRY = "France"
# COUNTRY_CODE = "FR"

# REQUEST_TIMEOUT = 30
# # Pause between offer page requests (seconds). ~12k offers/week at this pace is
# # roughly one hour, which is fine for a weekly schedule and polite to the site.
# REQUEST_DELAY = 0.25
# BATCH_SIZE = 100

# HEADERS = {
#     "User-Agent": "Mozilla/5.0 (compatible; SkillabTracker/1.0; +https://skillab-tracker.csd.auth.gr)",
#     "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
#     "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
# }


# # --------------------------------------------------------------------------- #
# # HTTP                                                                         #
# # --------------------------------------------------------------------------- #


# def _get(url: str) -> Optional[requests.Response]:
#     """GET a URL; return None (and log) on network errors or non-200 responses."""
#     try:
#         response = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
#     except requests.RequestException as e:
#         logger.warning("LesJeudis: request failed for %s: %s", url, e)
#         return None

#     if response.status_code != 200:
#         logger.warning(
#             "LesJeudis: %s returned HTTP %s (cf-mitigated=%s)",
#             url,
#             response.status_code,
#             response.headers.get("cf-mitigated"),
#         )
#         return None

#     return response


# # --------------------------------------------------------------------------- #
# # Discovery: sitemap                                                           #
# # --------------------------------------------------------------------------- #


# def _iter_sitemap_entries(xml_text: str) -> Iterator[Tuple[str, Optional[str]]]:
#     """Yield (loc, lastmod) pairs from a <urlset> or <sitemapindex> document."""
#     try:
#         root = ET.fromstring(xml_text)
#     except ET.ParseError as e:
#         logger.error("LesJeudis: could not parse sitemap XML: %s", e)
#         return

#     for element in root:
#         tag = element.tag.rsplit("}", 1)[-1]  # strip namespace
#         if tag not in {"url", "sitemap"}:
#             continue
#         loc = lastmod = None
#         for child in element:
#             child_tag = child.tag.rsplit("}", 1)[-1]
#             if child_tag == "loc":
#                 loc = (child.text or "").strip()
#             elif child_tag == "lastmod":
#                 lastmod = (child.text or "").strip()
#         if loc:
#             yield loc, lastmod


# def get_offer_urls(sitemap_url: str = SITEMAP_URL) -> List[Tuple[str, Optional[str]]]:
#     """Return [(offer_url, lastmod), ...] from the offers sitemap.

#     Handles both a flat <urlset> and a <sitemapindex> that points to sub-sitemaps.
#     """
#     response = _get(sitemap_url)
#     if response is None:
#         return []

#     offers: List[Tuple[str, Optional[str]]] = []
#     for loc, lastmod in _iter_sitemap_entries(response.text):
#         if loc.endswith(".xml"):
#             # Nested sitemap: recurse one level.
#             offers.extend(get_offer_urls(loc))
#         elif "/offers/" in loc:
#             offers.append((loc, lastmod))

#     return offers


# # --------------------------------------------------------------------------- #
# # Parsing one offer page                                                       #
# # --------------------------------------------------------------------------- #


# def _offer_source_id(url: str) -> str:
#     """'https://lesjeudis.com/offers/lead-developer-4beb3023' -> '4beb3023'."""
#     slug = url.rstrip("/").split("/")[-1].split("?")[0]
#     return slug.rsplit("-", 1)[-1] if "-" in slug else slug


# def _slugify(value: str) -> str:
#     value = unicodedata.normalize("NFKD", value or "")
#     value = "".join(ch for ch in value if not unicodedata.combining(ch)).lower()
#     value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
#     return value[:255]


# def _parse_iso_date(value: Optional[str]) -> Optional[datetime.date]:
#     if not value:
#         return None
#     try:
#         return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
#     except ValueError:
#         return None


# def _clean_description(text: str) -> str:
#     """Strip light markdown ('### Heading', '**bold**', '- item') from the teaser."""
#     text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text or "", flags=re.MULTILINE)
#     text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
#     text = re.sub(r"^\s*[-*]\s+", "", text, flags=re.MULTILINE)
#     return re.sub(r"\n{3,}", "\n\n", text).strip()


# def _find_job_posting(soup: BeautifulSoup) -> Optional[dict]:
#     for script in soup.select("script[type='application/ld+json']"):
#         try:
#             data = json.loads(script.get_text())
#         except (TypeError, ValueError):
#             continue
#         candidates = data if isinstance(data, list) else [data]
#         for item in candidates:
#             if isinstance(item, dict) and item.get("@type") == "JobPosting":
#                 return item
#     return None


# def _parse_offer(html: str, url: str) -> Optional[Dict[str, Optional[str]]]:
#     """Extract the fields we store from an offer page. Returns None if unusable."""
#     soup = BeautifulSoup(html, "html.parser")
#     posting = _find_job_posting(soup)
#     if posting is None:
#         return None

#     title = (posting.get("title") or "").strip()
#     if not title:
#         return None

#     org = posting.get("hiringOrganization") or {}
#     if not isinstance(org, dict):
#         org = {}
#     address = (posting.get("jobLocation") or {}).get("address") or {}
#     if not isinstance(address, dict):
#         address = {}

#     # "<title> chez <company> · <region> · <contract>. Postulez en ligne sur LesJeudis."
#     contract_type = None
#     meta = soup.select_one("meta[name='description']")
#     if meta is not None and meta.get("content"):
#         parts = [p.strip() for p in meta["content"].split("·")]
#         if len(parts) >= 3:
#             contract_type = parts[-1].split(".")[0].strip() or None

#     return {
#         "title": title,
#         "description": _clean_description(posting.get("description") or ""),
#         "company_name": (org.get("name") or "").strip(),
#         "company_url": (org.get("sameAs") or "").strip() or None,
#         "locality": (address.get("addressLocality") or "").strip(),
#         "country_code": (address.get("addressCountry") or COUNTRY_CODE).strip(),
#         "date_posted": posting.get("datePosted"),
#         "contract_type": contract_type,
#         "url": url,
#     }


# def _build_objects(
#     parsed: Dict[str, Optional[str]]
# ) -> Tuple[Job, Optional[Organization]]:
#     location = (
#         f"{parsed['locality']}, {COUNTRY}" if parsed["locality"] else COUNTRY
#     )
#     nuts1, nuts2, nuts3 = map_nuts_labels(location, COUNTRY_CODE)

#     organization = None
#     if parsed["company_name"]:
#         organization = Organization(
#             name=parsed["company_name"],
#             description="",
#             url=parsed["company_url"],
#             country=COUNTRY,
#             city=None,
#             postcode=None,
#             street=None,
#             source=SOURCE,
#             source_id=_slugify(parsed["company_name"]),
#         )

#     job = Job(
#         title=parsed["title"],
#         description=parsed["description"],
#         experience_level=None,
#         type=parsed["contract_type"],
#         location=location,
#         location_code=COUNTRY_CODE,
#         nuts1=nuts1,
#         nuts2=nuts2,
#         nuts3=nuts3,
#         upload_date=_parse_iso_date(parsed["date_posted"]),
#         source=SOURCE,
#         source_id=_offer_source_id(parsed["url"]),
#     )
#     job.organization_source_id = organization.source_id if organization else None
#     return job, organization


# # --------------------------------------------------------------------------- #
# # Persistence (same pattern as kariera.py)                                     #
# # --------------------------------------------------------------------------- #


# def _batched(iterable: Iterable, batch_size: int) -> Iterator[List]:
#     batch: List = []
#     for item in iterable:
#         batch.append(item)
#         if len(batch) == batch_size:
#             yield batch
#             batch = []
#     if batch:
#         yield batch


# def _persist_batch(jobs: List[Job], organizations: List[Optional[Organization]]) -> int:
#     """Translate, extract skills/occupations, upsert organizations and jobs."""
#     if not jobs:
#         return 0

#     raw_texts = [
#         text
#         for i in range(len(jobs))
#         for text in [
#             jobs[i].title,
#             jobs[i].description,
#             *(
#                 (organizations[i].name, organizations[i].description)
#                 if organizations[i] is not None
#                 else ("", "")
#             ),
#         ]
#     ]
#     try:
#         texts = translate_texts_fast(raw_texts)
#     except Exception as e:  # translator is optional in production
#         logger.warning("LesJeudis: translation failed, using original texts: %s", e)
#         texts = raw_texts

#     for i, (job_title, job_description, org_name, org_description) in enumerate(
#         _batched(texts, 4)
#     ):
#         jobs[i].title = job_title
#         jobs[i].description = job_description
#         if organizations[i] is not None:
#             organizations[i].name = org_name
#             organizations[i].description = org_description

#     job_skills = get_skills_from_iterable(jobs, ["title", "description"])
#     jobs, organizations, job_skills = filter_unskilled_jobs(jobs, organizations, job_skills)
#     if not jobs:
#         return 0

#     job_occupations = get_occupations_from_iterable(jobs, ["title", "description"])
#     organization_skills = get_skills_from_iterable(organizations, ["name", "description"])

#     organization_skills_map = {
#         org.source_id: organization_skills[i]
#         for i, org in enumerate(organizations)
#         if org is not None
#     }

#     inserted_organizations = Organization.objects.bulk_create(
#         {org.source_id: org for org in organizations if org is not None}.values(),
#         update_conflicts=True,
#         update_fields=["name", "description", "url", "country"],
#         unique_fields=["source", "source_id"],
#     )
#     organization_id_map = {org.source_id: org.id for org in inserted_organizations}

#     OrganizationSkill.objects.bulk_create(
#         [
#             OrganizationSkill(organization_id=organization_id_map[org_source_id], skill_id=skill_id)
#             for org_source_id, skills in organization_skills_map.items()
#             if org_source_id in organization_id_map
#             for skill_id in skills
#         ],
#         ignore_conflicts=True,
#     )

#     for job in jobs:
#         job.organization_id = (
#             organization_id_map.get(job.organization_source_id)
#             if job.organization_source_id is not None
#             else None
#         )

#     Job.objects.bulk_create(
#         jobs,
#         update_conflicts=True,
#         update_fields=[
#             "title",
#             "description",
#             "experience_level",
#             "type",
#             "location",
#             "location_code",
#             "nuts1",
#             "nuts2",
#             "nuts3",
#             "upload_date",
#             "organization",
#         ],
#         unique_fields=["source", "source_id"],
#     )

#     source_id_to_job = {
#         j.source_id: j
#         for j in Job.objects.filter(source=SOURCE, source_id__in=[job.source_id for job in jobs])
#     }

#     job_skill_objects: List[JobSkill] = []
#     job_occupation_objects: List[JobOccupation] = []
#     for i, job in enumerate(jobs):
#         persisted = source_id_to_job.get(job.source_id)
#         if not persisted:
#             continue
#         job_skill_objects += [
#             JobSkill(job_id=persisted.id, skill_id=skill_id) for skill_id in job_skills[i]
#         ]
#         job_occupation_objects += [
#             JobOccupation(job_id=persisted.id, occupation_id=occupation_id)
#             for occupation_id in job_occupations[i]
#         ]

#     JobSkill.objects.bulk_create(job_skill_objects, ignore_conflicts=True)
#     JobOccupation.objects.bulk_create(job_occupation_objects, ignore_conflicts=True)
#     return len(jobs)


# # --------------------------------------------------------------------------- #
# # Entry point                                                                  #
# # --------------------------------------------------------------------------- #


# def insert_jobs(limit: Optional[int] = None) -> None:
#     """Import all offers listed in the LesJeudis sitemap.

#     ``limit`` caps the number of offers processed. It is meant for manual smoke
#     tests; it is NOT a dry run — whatever is processed is written to the database.
#     """
#     logger.info("Inserting jobs and organizations from %s.", BASE_URL)

#     offers = get_offer_urls()
#     if not offers:
#         logger.error("LesJeudis: no offer URLs found in %s; nothing imported.", SITEMAP_URL)
#         return
#     if limit is not None:
#         offers = offers[:limit]
#     logger.info("LesJeudis: %s offers listed in sitemap.", len(offers))

#     processed = inserted = failed = 0
#     for batch_number, batch in enumerate(_batched(offers, BATCH_SIZE), start=1):
#         jobs: List[Job] = []
#         organizations: List[Optional[Organization]] = []

#         for url, _lastmod in batch:
#             processed += 1
#             response = _get(url)
#             time.sleep(REQUEST_DELAY)
#             if response is None:
#                 failed += 1
#                 continue
#             try:
#                 parsed = _parse_offer(response.text, url)
#                 if parsed is None:
#                     logger.warning("LesJeudis: no JobPosting data on %s; skipped.", url)
#                     failed += 1
#                     continue
#                 job, organization = _build_objects(parsed)
#             except Exception as e:
#                 logger.error("LesJeudis: failed to parse %s", url)
#                 logger.error(e, exc_info=True)
#                 failed += 1
#                 continue
#             jobs.append(job)
#             organizations.append(organization)

#         try:
#             inserted += _persist_batch(jobs, organizations)
#         except Exception as e:
#             logger.error("LesJeudis: failed to persist batch %s", batch_number)
#             logger.error(e, exc_info=True)

#         logger.info(
#             "LesJeudis: batch %s done (%s/%s offers processed, %s inserted/updated, %s failed).",
#             batch_number,
#             processed,
#             len(offers),
#             inserted,
#             failed,
#         )

#     logger.info(
#         "LesJeudis: finished. %s offers processed, %s inserted/updated, %s failed.",
#         processed,
#         inserted,
#         failed,
#     )

"""LesJeudis (https://lesjeudis.com) job importer.

Why this module exists
----------------------
lesjeudis.com used to be a clone of kariera.gr and was scraped by ``kariera.py``.
In 2026 the site was rebuilt as a JavaScript application:

* ``/en/jobs`` no longer exists (HTTP 404); listings live at ``/offers?page=N``.
* Listing and offer pages are rendered client-side. The HTML returned to a plain
  HTTP client contains only loading placeholders, so CSS selectors cannot work.

What still works without JavaScript:

* ``https://lesjeudis.com/sitemap/offre.xml`` lists every live offer URL with a
  ``<lastmod>`` timestamp (discovered via ``/sitemap.xml``).
* Every offer page embeds a schema.org ``JobPosting`` JSON-LD block (title,
  short description, company, region, country, dates) and a ``<meta
  name="description">`` of the form ``"<title> chez <company> · <region> · <contract>"``.

So the importer is: sitemap -> offer URLs -> JSON-LD per offer -> Job/Organization
upsert, reusing the same helpers and persistence pattern as ``kariera.py``.

Known limitation: the JSON-LD description is a teaser, not the full posting text.
Skill extraction therefore sees less text per job than it did with the old site.
If the site's internal JSON API is identified later, ``_parse_offer`` is the only
function that needs to change.
"""

from datetime import datetime
from typing import Dict, Iterable, Iterator, List, Optional, Tuple, Union
import json
import logging
import re
import time
import unicodedata
import xml.etree.ElementTree as ET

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

BASE_URL = "https://lesjeudis.com"
SITEMAP_URL = f"{BASE_URL}/sitemap/offre.xml"
SOURCE = "lesjeudis.com"  # unchanged from the old scraper so existing rows stay linked
COUNTRY = "France"
COUNTRY_CODE = "FR"

REQUEST_TIMEOUT = 30
# Pause between offer page requests (seconds). ~12k offers/week at this pace is
# roughly one hour, which is fine for a weekly schedule and polite to the site.
REQUEST_DELAY = 0.25
BATCH_SIZE = 100

# French contract types as they appear on the site ("CDI", "CDD", "Freelance / Mission",
# "Stage", "Alternance", "Intérim", "Temps partiel"...). Salary segments ("40–50 k€/an")
# never match this.
CONTRACT_TYPE_PATTERN = re.compile(
    r"\b(CDI|CDD|Freelance|Mission|Stage|Alternance|Apprentissage|Int[ée]rim|"
    r"Temps (?:partiel|plein)|Portage|Indépendant|Contrat)\b",
    re.IGNORECASE,
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SkillabTracker/1.0; +https://skillab-tracker.csd.auth.gr)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
}


# --------------------------------------------------------------------------- #
# HTTP                                                                         #
# --------------------------------------------------------------------------- #


def _get(url: str) -> Optional[requests.Response]:
    """GET a URL; return None (and log) on network errors or non-200 responses."""
    try:
        response = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as e:
        logger.warning("LesJeudis: request failed for %s: %s", url, e)
        return None

    if response.status_code != 200:
        logger.warning(
            "LesJeudis: %s returned HTTP %s (cf-mitigated=%s)",
            url,
            response.status_code,
            response.headers.get("cf-mitigated"),
        )
        return None

    return response


# --------------------------------------------------------------------------- #
# Discovery: sitemap                                                           #
# --------------------------------------------------------------------------- #


def _iter_sitemap_entries(xml_text: str) -> Iterator[Tuple[str, Optional[str]]]:
    """Yield (loc, lastmod) pairs from a <urlset> or <sitemapindex> document."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        logger.error("LesJeudis: could not parse sitemap XML: %s", e)
        return

    for element in root:
        tag = element.tag.rsplit("}", 1)[-1]  # strip namespace
        if tag not in {"url", "sitemap"}:
            continue
        loc = lastmod = None
        for child in element:
            child_tag = child.tag.rsplit("}", 1)[-1]
            if child_tag == "loc":
                loc = (child.text or "").strip()
            elif child_tag == "lastmod":
                lastmod = (child.text or "").strip()
        if loc:
            yield loc, lastmod


def get_offer_urls(sitemap_url: str = SITEMAP_URL) -> List[Tuple[str, Optional[str]]]:
    """Return [(offer_url, lastmod), ...] from the offers sitemap.

    Handles both a flat <urlset> and a <sitemapindex> that points to sub-sitemaps.
    """
    response = _get(sitemap_url)
    if response is None:
        return []

    offers: List[Tuple[str, Optional[str]]] = []
    for loc, lastmod in _iter_sitemap_entries(response.text):
        if loc.endswith(".xml"):
            # Nested sitemap: recurse one level.
            offers.extend(get_offer_urls(loc))
        elif "/offers/" in loc:
            offers.append((loc, lastmod))

    return offers


# --------------------------------------------------------------------------- #
# Parsing one offer page                                                       #
# --------------------------------------------------------------------------- #


def _offer_source_id(url: str) -> str:
    """'https://lesjeudis.com/offers/lead-developer-4beb3023' -> '4beb3023'."""
    slug = url.rstrip("/").split("/")[-1].split("?")[0]
    return slug.rsplit("-", 1)[-1] if "-" in slug else slug


def _slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch)).lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value[:255]


def _parse_iso_date(value: Optional[str]) -> Optional[datetime.date]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _clean_description(text: str) -> str:
    """Strip light markdown ('### Heading', '**bold**', '- item') from the teaser."""
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text or "", flags=re.MULTILINE)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"^\s*[-*]\s+", "", text, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _find_job_posting(soup: BeautifulSoup) -> Optional[dict]:
    for script in soup.select("script[type='application/ld+json']"):
        try:
            data = json.loads(script.get_text())
        except (TypeError, ValueError):
            continue
        candidates = data if isinstance(data, list) else [data]
        for item in candidates:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


def _parse_offer(html: str, url: str) -> Optional[Dict[str, Optional[str]]]:
    """Extract the fields we store from an offer page. Returns None if unusable."""
    soup = BeautifulSoup(html, "html.parser")
    posting = _find_job_posting(soup)
    if posting is None:
        return None

    title = (posting.get("title") or "").strip()
    if not title:
        return None

    org = posting.get("hiringOrganization") or {}
    if not isinstance(org, dict):
        org = {}
    address = (posting.get("jobLocation") or {}).get("address") or {}
    if not isinstance(address, dict):
        address = {}

    # "<title> chez <company> · <region> · <contract>[ · <salary>]. Postulez en ligne sur LesJeudis."
    # The segments vary per offer (salary may be present, region may be missing),
    # so pick the segment that looks like a contract type rather than a position.
    contract_type = None
    meta = soup.select_one("meta[name='description']")
    if meta is not None and meta.get("content"):
        text = meta["content"].split(". Postulez")[0]
        for part in [p.strip() for p in text.split("·")[1:]]:
            if CONTRACT_TYPE_PATTERN.search(part):
                contract_type = part
                break

    return {
        "title": title,
        "description": _clean_description(posting.get("description") or ""),
        "company_name": (org.get("name") or "").strip(),
        "company_url": (org.get("sameAs") or "").strip() or None,
        "locality": (address.get("addressLocality") or "").strip(),
        "country_code": (address.get("addressCountry") or COUNTRY_CODE).strip(),
        "date_posted": posting.get("datePosted"),
        "contract_type": contract_type,
        "url": url,
    }


def _build_objects(
    parsed: Dict[str, Optional[str]]
) -> Tuple[Job, Optional[Organization]]:
    location = (
        f"{parsed['locality']}, {COUNTRY}" if parsed["locality"] else COUNTRY
    )
    nuts1, nuts2, nuts3 = map_nuts_labels(location, COUNTRY_CODE)

    organization = None
    if parsed["company_name"]:
        organization = Organization(
            name=parsed["company_name"],
            description="",
            url=parsed["company_url"],
            country=COUNTRY,
            city=None,
            postcode=None,
            street=None,
            source=SOURCE,
            source_id=_slugify(parsed["company_name"]),
        )

    job = Job(
        title=parsed["title"],
        description=parsed["description"],
        experience_level=None,
        type=parsed["contract_type"],
        location=location,
        location_code=COUNTRY_CODE,
        nuts1=nuts1,
        nuts2=nuts2,
        nuts3=nuts3,
        upload_date=_parse_iso_date(parsed["date_posted"]),
        source=SOURCE,
        source_id=_offer_source_id(parsed["url"]),
    )
    job.organization_source_id = organization.source_id if organization else None
    return job, organization


# --------------------------------------------------------------------------- #
# Persistence (same pattern as kariera.py)                                     #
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


def _persist_batch(jobs: List[Job], organizations: List[Optional[Organization]]) -> int:
    """Translate, extract skills/occupations, upsert organizations and jobs."""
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
    try:
        texts = translate_texts_fast(raw_texts)
    except Exception as e:  # translator is optional in production
        logger.warning("LesJeudis: translation failed, using original texts: %s", e)
        texts = raw_texts

    for i, (job_title, job_description, org_name, org_description) in enumerate(
        _batched(texts, 4)
    ):
        jobs[i].title = job_title
        jobs[i].description = job_description
        if organizations[i] is not None:
            organizations[i].name = org_name
            organizations[i].description = org_description

    job_skills = get_skills_from_iterable(jobs, ["title", "description"])
    jobs, organizations, job_skills = filter_unskilled_jobs(jobs, organizations, job_skills)
    if not jobs:
        return 0

    job_occupations = get_occupations_from_iterable(jobs, ["title", "description"])
    organization_skills = get_skills_from_iterable(organizations, ["name", "description"])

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
        job_skill_objects += [
            JobSkill(job_id=persisted.id, skill_id=skill_id) for skill_id in job_skills[i]
        ]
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


def insert_jobs(limit: Optional[int] = None) -> None:
    """Import all offers listed in the LesJeudis sitemap.

    ``limit`` caps the number of offers processed. It is meant for manual smoke
    tests; it is NOT a dry run — whatever is processed is written to the database.
    """
    logger.info("Inserting jobs and organizations from %s.", BASE_URL)

    offers = get_offer_urls()
    if not offers:
        logger.error("LesJeudis: no offer URLs found in %s; nothing imported.", SITEMAP_URL)
        return
    total = len(offers)
    if limit is not None:
        offers = offers[:limit]
    logger.info("LesJeudis: %s offers in sitemap, processing %s.", total, len(offers))

    processed = inserted = failed = 0
    for batch_number, batch in enumerate(_batched(offers, BATCH_SIZE), start=1):
        jobs: List[Job] = []
        organizations: List[Optional[Organization]] = []

        for url, _lastmod in batch:
            processed += 1
            response = _get(url)
            time.sleep(REQUEST_DELAY)
            if response is None:
                failed += 1
                continue
            try:
                parsed = _parse_offer(response.text, url)
                if parsed is None:
                    logger.warning("LesJeudis: no JobPosting data on %s; skipped.", url)
                    failed += 1
                    continue
                job, organization = _build_objects(parsed)
            except Exception as e:
                logger.error("LesJeudis: failed to parse %s", url)
                logger.error(e, exc_info=True)
                failed += 1
                continue
            jobs.append(job)
            organizations.append(organization)

        try:
            inserted += _persist_batch(jobs, organizations)
        except Exception as e:
            logger.error("LesJeudis: failed to persist batch %s", batch_number)
            logger.error(e, exc_info=True)

        logger.info(
            "LesJeudis: batch %s done (%s/%s offers processed, %s inserted/updated, %s failed).",
            batch_number,
            processed,
            len(offers),
            inserted,
            failed,
        )

    logger.info(
        "LesJeudis: finished. %s offers processed, %s inserted/updated, %s failed.",
        processed,
        inserted,
        failed,
    )