from typing import List
import logging
import time
import re
import json

from api.models import Job, JobOccupation, JobSkill

from bs4 import BeautifulSoup
import requests

from api.tasks._helpers import (
    get_skills_from_iterable,
    get_occupations_from_iterable,
    translate_texts_fast,
    filter_unskilled_jobs_without_orgs,
)
from api.tasks._nuts_mapper import map_nuts_labels

logger = logging.getLogger(__name__)

BASE_URL = "https://jobbland.se"
SOURCE = "jobbland.se"


def _clean_location_value(raw_value: str) -> str | None:
    if not raw_value:
        return None
    cleaned = re.sub(r"\s+", " ", raw_value).strip(" ,")
    return cleaned or None


def _extract_location(soup: BeautifulSoup) -> str:
    selector_candidates = [
        ".header__fact--location",
        ".header__location",
        ".job-location",
        "[data-testid='job-location']",
    ]

    for selector in selector_candidates:
        element = soup.select_one(selector)
        if element:
            location = _clean_location_value(element.get_text(" ", strip=True))
            if location:
                break
    else:
        location = None

    if not location:
        for ld_json in soup.find_all("script", type="application/ld+json"):
            try:
                payload = json.loads(ld_json.string or "{}")
            except json.JSONDecodeError:
                continue

            objects = payload if isinstance(payload, list) else [payload]
            for obj in objects:
                if not isinstance(obj, dict):
                    continue

                job_location = obj.get("jobLocation")
                if isinstance(job_location, list):
                    job_location = job_location[0] if job_location else {}
                if not isinstance(job_location, dict):
                    continue

                address = job_location.get("address", {})
                if not isinstance(address, dict):
                    continue

                locality = _clean_location_value(address.get("addressLocality") or "")
                region = _clean_location_value(address.get("addressRegion") or "")
                country = _clean_location_value(address.get("addressCountry") or "")

                parts = [part for part in [locality, region, country] if part]
                if parts:
                    location = ", ".join(parts)
                    break

            if location:
                break

    if not location:
        return "Sweden"

    normalized = location.lower()
    if "sweden" not in normalized and "sverige" not in normalized:
        location = f"{location}, Sweden"

    return location


def insert_jobs():
    logger.info(f"Inserting jobs from {BASE_URL}.")
    site_url = requests.get(f"{BASE_URL}/lediga-jobb?order_by=date_posted")
    soup = BeautifulSoup(site_url.text, "html.parser")

    pagination_links = soup.select(
        "a.ds-pagination__link:not(.ds-pagination__link--next)"
    )
    if pagination_links:
        max_page_href = pagination_links[-1].get("href")
        max_page = int(max_page_href.split("=")[-1])
    else:
        logger.warning(
            "Could not find pagination links for Jobbland; defaulting to first page only."
        )
        max_page = 1

    for page in range(1, max_page + 1):

        soup = BeautifulSoup(
            (
                requests.get(
                    f"https://jobbland.se/lediga-jobb?order_by=date_posted&page={page}"
                )
            ).text,
            "html.parser",
        )
        job_urls_container = soup.select_one(".search-results-box")
        if job_urls_container is None:
            logger.warning(f"No search results found on page {page}; skipping.")
            continue
        job_urls = [
            f"{BASE_URL}{a['href']}"
            for a in job_urls_container.select(
                ".search-results-box .job-card:not(:has(.basic-tag--light-orange))"
            )
        ]
        jobs: List[Job] = []

        for job_url in job_urls:
            try:
                soup = BeautifulSoup(requests.get(job_url).text, "html.parser")

                title_el = soup.select_one(".header__title")
                desc_el = soup.select_one(".description--jobentry")

                # Fall back to Open Graph / structured data if primary selectors are missing
                if not title_el:
                    og_title = soup.find("meta", property="og:title")
                    if og_title and og_title.get("content"):
                        title_el = og_title
                if not desc_el:
                    og_desc = soup.find("meta", property="og:description")
                    if og_desc and og_desc.get("content"):
                        desc_el = og_desc
                if not desc_el:
                    ld_json = soup.find("script", type="application/ld+json")
                    if ld_json:
                        try:
                            data = json.loads(ld_json.string)
                            if isinstance(data, dict):
                                ld_desc = data.get("description")
                                if ld_desc:
                                    desc_el = BeautifulSoup(ld_desc, "html.parser")
                        except json.JSONDecodeError:
                            pass

                def extract_text(element):
                    if not element:
                        return ""
                    if getattr(element, "name", "").lower() == "meta":
                        return (element.get("content") or "").strip()
                    return element.get_text(strip=True)

                title = extract_text(title_el)
                description = extract_text(desc_el)

                if not title or not description:
                    logger.warning(f"Skipping job with missing fields at {job_url}")
                    continue
                match = re.search(r"\d{4}-\d{2}-\d{2}", soup.get_text())
                location = _extract_location(soup)
                nuts1, nuts2, nuts3 = map_nuts_labels(location, "SE")

                jobs.append(
                    Job(
                        title=title,
                        description=description,
                        experience_level=None,
                        type=None,
                        location=location,
                        location_code="SE",
                        nuts1=nuts1,
                        nuts2=nuts2,
                        nuts3=nuts3,
                        upload_date=match.group(0) if match else None,
                        source=SOURCE,
                        source_id=int(job_url.split("-")[-1]),
                    )
                )

            except Exception as e:
                logger.error(f"Exception occurred while fetching jobs from {BASE_URL}.")
                logger.error(e, exc_info=True)
                # Wait 2 minutes before retrying in case of network error
                time.sleep(60 * 2)

        # Translate texts in batch
        raw_texts = [text for job in jobs for text in [job.title, job.description]]
        try:
            texts = translate_texts_fast(raw_texts)
        except Exception as e:
            logger.warning(
                "Jobbland: translation failed, using original texts. Error: %s", e
            )
            texts = raw_texts

        for i, (title, description) in enumerate(list(zip(texts[::2], texts[1::2]))):
            jobs[i].title = title
            jobs[i].description = description

        # Extract Skills and Occupations from the jobs of the page
        skills_all = get_skills_from_iterable(jobs, ["title", "description"])
        filtered_jobs, filtered_skills = filter_unskilled_jobs_without_orgs(
            jobs, skills_all
        )
        if filtered_jobs:
            logger.info(
                f"Jobbland: keeping {len(filtered_jobs)} of {len(jobs)} jobs after skill filter"
            )
            jobs, skills = filtered_jobs, filtered_skills
        else:
            # If everything was filtered out, keep the originals so we still persist data
            logger.info(
                f"Jobbland: skill filter removed all {len(jobs)} jobs; keeping originals"
            )
            jobs, skills = jobs, skills_all

        occupations = get_occupations_from_iterable(jobs, ["title", "description"])

        # Insert Jobs and their Skills and Occupations from the page
        count_before_insert = Job._base_manager.filter(source=SOURCE).count()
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

        job_skills: List[JobSkill] = []
        job_occupations: List[JobOccupation] = []

        # Fetch persisted jobs (both newly created and updated) to ensure IDs are present
        source_id_to_job = {
            j.source_id: j
            for j in Job.objects.filter(
                source=SOURCE, source_id__in=[job.source_id for job in jobs]
            )
        }

        for i, job in enumerate(jobs):
            persisted = source_id_to_job.get(job.source_id)
            if not persisted:
                continue

            job_skills += [
                JobSkill(job_id=persisted.id, skill_id=skill_id)
                for skill_id in skills[i]
            ]
            job_occupations += [
                JobOccupation(job_id=persisted.id, occupation_id=occupation_id)
                for occupation_id in occupations[i]
            ]

        JobSkill.objects.bulk_create(job_skills, ignore_conflicts=True)
        JobOccupation.objects.bulk_create(job_occupations, ignore_conflicts=True)

        logger.info(f"Inserted page {page} from {SOURCE}")
