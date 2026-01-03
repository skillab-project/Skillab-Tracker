from datetime import datetime, timedelta
from typing import List, Union
from typing import Iterator, Iterable, List
import logging
import time
import re

from bs4 import BeautifulSoup
import requests

from api.models import Job, Organization, JobOccupation, JobSkill, OrganizationSkill
from api.tasks._helpers import (
    get_skills_from_iterable,
    get_occupations_from_iterable,
    translate_texts_fast,
    filter_unskilled_jobs,
)


logger = logging.getLogger(__name__)

BASE_URLS = [
    "https://kariera.gr",
    # "https://kariera.fr",
    # "https://jobs.de",
    "https://lesjeudis.com",
]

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
    soup = BeautifulSoup(requests.get(url, timeout=30).text, "html.parser")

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


def insert_jobs():
    for base_url in BASE_URLS:
        logger.info(f"Inserting jobs and organizations from {base_url}.")

        source = base_url.split("//")[-1]
        site_url = requests.get(f"{base_url}/en/jobs?page=0&limit=100", timeout=30)
        soup = BeautifulSoup(site_url.text, "html.parser")

        # Select the last pagination item directly using the :last-child CSS pseudo-class
        max_page = int(soup.select(".ant-pagination-item")[-1].get_text())
        logger.info(f"Kariera: max_page for {base_url} is {max_page}")

        # Fetch all jobs of a page
        for page in range(max_page):
            logger.info(f"Kariera: processing page {page + 1}/{max_page} for {base_url}")
            site_url = requests.get(f"{base_url}/en/jobs?page={page}&limit=100", timeout=30)
            soup = BeautifulSoup(site_url.text, "html.parser")
            job_urls = [
                f"{base_url}{a['href']}"
                for a in soup.select(".BaseJobCard_jobTitle__ehsas")
            ]

            jobs: List[Job] = []
            organizations: List[Union[Organization, None]] = []

            for job_url in job_urls:
                try:
                    soup = BeautifulSoup(requests.get(job_url, timeout=30).text, "html.parser")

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

                    job = Job(
                        title=soup.select_one(".JobTitle_title__irhyN").get_text(),
                        description=soup.select_one(
                            ".HtmlRenderer_renderer__mr82C"
                        ).get_text(),
                        experience_level=minimum_level,
                        type=job_type,
                        location=f"{location}, {COUNTRY_MAP[base_url]}",
                        location_code=COUNTRY_CODE_MAP[base_url],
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
