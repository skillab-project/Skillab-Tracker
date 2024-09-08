from typing import Tuple, Callable, Dict, List
import datetime
import logging
import random
import time

from linkedin_api import Linkedin
from django.conf import settings
from langdetect import detect

from api.models import Job, Organization


SOURCE = "linkedin"
logger = logging.getLogger("debug")


def _create_client() -> Tuple[Callable, Callable, Callable]:
    """
    This function creates a LinkedIn client and returns three functions.

    Raises:
        ValueError: If the LinkedIn credentials are not set in the environmental variables or are incorrect.

    Returns:
        Tuple[Callable, Callable, Callable]: A tuple containing three functions:
            - search_jobs: A function that searches for job listings on LinkedIn.
            - get_job: A function that fetches a job listing from LinkedIn.
            - get_organization: A function that fetches an organization from LinkedIn.
    """

    SLEEP_MIN = 0.5
    SLEEP_MAX = 1.5
    sleep = lambda: time.sleep(random.uniform(SLEEP_MIN, SLEEP_MAX))

    try:
        api = Linkedin(
            settings.CONFIG["LINKEDIN_EMAIL"], settings.CONFIG["LINKEDIN_PASSWORD"]
        )
    except Exception as e:
        raise ValueError("Check environmental variables for LinkedIn")

    def get_job(job_listing):
        sleep()
        return api.get_job(job_listing["trackingUrn"].replace("urn:li:jobPosting:", ""))

    def get_organization(organization_id):
        sleep()
        return api.get_company(organization_id)

    return api.search_jobs, get_job, get_organization


def _get_organization_id(job: Dict) -> str:
    """
    This function extracts the organization ID from a job listing.

    Args:
        job (Dict): A job listing.

    Returns:
        str: The organization ID.
    """

    return job["companyDetails"][
        "com.linkedin.voyager.deco.jobs.web.shared.WebCompactJobPostingCompany"
    ]["company"].replace("urn:li:fs_normalized_company:", "")


def _organization_api_to_db(org: Dict) -> Organization:
    """
    This function converts an organization fetched from the LinkedIn API to a database model.

    Args:
        org (Dict): The organization fetched from the LinkedIn API.

    Returns:
        Organization: The organization as a database model.
    """

    location = (
        {
            "country": org["headquarter"].get("country", None),
            "city": org["headquarter"].get("city", None),
            "postcode": org["headquarter"].get("postalCode", None),
            "street": org["headquarter"].get("line1", None),
        }
        if "headquarter" in org
        else {}
    )

    return Organization(
        name=org["name"],
        description=org["description"],
        url=org["url"],
        **location,
        source=SOURCE,
        source_id=org["entityUrn"].replace("urn:li:fs_normalized_company:", ""),
    )


def _job_api_to_db(job: Dict, organization_id_map: Dict[str, str]) -> Job:
    """
    This function converts a job listing fetched from the LinkedIn API to a database model.

    Args:
        job (Dict): The job listing fetched from the LinkedIn API.
        organization_id_map (Dict[str, str]): A dictionary mapping organization source IDs to database IDs.

    Returns:
        Job: The job listing as a database model.
    """

    return Job(
        organization_id=organization_id_map[_get_organization_id(job)],
        title=job["title"],
        description=job["description"]["text"],
        location=job["formattedLocation"],
        upload_date=datetime.datetime.fromtimestamp(
            job["listedAt"] / 1000  # ms to s
        ).strftime("%Y-%m-%d"),
        source=SOURCE,
        source_id=str(job["jobPostingId"]),
    )


def _create_new_organizations(get_organization: Callable, organization_ids: List[str]):
    """
    This function fetches new organizations from LinkedIn and stores them in the database.

    Args:
        get_organization (Callable): A function that fetches an organization from LinkedIn.
        organization_ids (List[str]): A list of organization IDs.
    """

    existing_organization_ids = Organization.objects.filter(source=SOURCE).values_list(
        "source_id", flat=True
    )

    # Using set to avoid duplicates (also saves calls)
    new_organizations = [
        get_organization(org_id)
        for org_id in set(organization_ids)
        if org_id not in existing_organization_ids
    ]

    Organization.objects.bulk_create(
        [_organization_api_to_db(org) for org in new_organizations]
    )


def _get_organization_id_map(organization_source_ids: List[str]) -> Dict[str, str]:
    """
    This function returns a dictionary mapping organization source IDs to database IDs.

    Args:
        organization_source_ids (List[str]): The organization source IDs.

    Returns:
        Dict[str, str]: The dictionary mapping organization source IDs to database IDs.
    """
    return {
        org["source_id"]: org["id"]
        for org in Organization.objects.filter(
            source=SOURCE, source_id__in=organization_source_ids
        ).values("id", "source_id")
    }


def get_profiles():
    """
    This function fetches at most 250 job postings created within last 6 hours from LinkedIn and filters them by language.
    After that they're stored in the database.

    We wouldn't want to fetch a lot more than that because a "you're visiting too many pages" challenge might occur.
    This routine is really slow because of the sleep function, but it's necessary to avoid the challenge.
    Could take up to an hour to fetch the 250 job postings.
    """

    search_jobs, get_job, get_organization = _create_client()

    job_listings = [
        job_listing
        for job_listing in search_jobs(
            location_name="European Union", listed_at=21600, limit=250
        )
        if detect(job_listing["title"]) == "en"
    ]

    logger.debug("Fetched %d job listings", len(job_listings))

    jobs = [get_job(job_listing) for job_listing in job_listings]
    jobs = [job for job in jobs if detect(job["description"]["text"]) == "en"]

    logger.debug("Fetched %d jobs", len(jobs))

    organization_source_ids = [_get_organization_id(job) for job in jobs]
    _create_new_organizations(get_organization, organization_source_ids)
    organization_id_map = _get_organization_id_map(organization_source_ids)

    Job.objects.bulk_create(
        [_job_api_to_db(job, organization_id_map) for job in jobs],
        ignore_conflicts=True,
    )

    logger.debug("Inserted %d jobs", len(jobs))
