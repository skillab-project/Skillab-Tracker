from typing import Tuple, Callable, Dict, List
import datetime
import logging

from linkedin_api import Linkedin
from django.conf import settings
from langdetect import detect

from api.tasks._helpers import (
    DatabaseDict,
    get_skills_from_iterable,
    get_occupations_from_iterable,
)
from api.tasks._nuts_mapper import (
    infer_country_code_from_location,
    map_nuts_labels,
)
from api.models import Job, Organization, OrganizationSkill, JobSkill, JobOccupation


SOURCE = "linkedin"

logger = logging.getLogger(__name__)


def _create_client() -> (
    Tuple[
        Callable[..., List[Dict]], Callable[[Dict], Job], Callable[[str], Organization]
    ]
):
    """
    This function creates a LinkedIn client and returns three functions.

    Raises:
        ValueError: If the LinkedIn credentials are not set in the environmental variables or are incorrect.

    Returns:
        Tuple[Callable[..., List[Dict]], Callable[[Dict], Dict], Callable[[str], Dict]]: A tuple containing three functions:
            - search_jobs: A function that searches for job listings on LinkedIn.
            - get_job: A function that fetches a job listing from LinkedIn.
            - get_organization: A function that fetches an organization from LinkedIn.
    """

    # Extra sleep time is not needed, linkedin-api already has a sleep function

    try:
        api = Linkedin(
            settings.CONFIG["LINKEDIN_EMAIL"], settings.CONFIG["LINKEDIN_PASSWORD"]
        )
    except Exception as e:
        raise ValueError("Check environmental variables for LinkedIn")

    def get_job(job_listing: Dict) -> Job:
        job_dict = api.get_job(
            job_listing["trackingUrn"].replace("urn:li:jobPosting:", "")
        )

        # Some job listings don't have a linked company/organization
        job_company_key = (
            "com.linkedin.voyager.deco.jobs.web.shared.WebCompactJobPostingCompany"
        )

        if (
            "companyDetails" in job_dict
            and job_company_key in job_dict["companyDetails"]
        ):
            organization_id = job_dict["companyDetails"][job_company_key][
                "company"
            ].replace("urn:li:fs_normalized_company:", "")
        else:
            organization_id = None

        location = job_dict.get("formattedLocation", "")
        location_code = infer_country_code_from_location(location)
        nuts1, nuts2, nuts3 = map_nuts_labels(location, location_code)

        return Job(
            organization_id=organization_id,
            title=job_dict["title"],
            description=job_dict["description"]["text"],
            location=location,
            location_code=location_code,
            nuts1=nuts1,
            nuts2=nuts2,
            nuts3=nuts3,
            upload_date=datetime.datetime.fromtimestamp(
                job_dict["listedAt"] / 1000  # ms to s
            ).strftime("%Y-%m-%d"),
            source=SOURCE,
            source_id=str(job_dict["jobPostingId"]),
        )

    def get_organization(organization_id: str) -> Organization:
        dict_org = api.get_company(organization_id)

        location = (
            {
                "country": dict_org["headquarter"].get("country", None),
                "city": dict_org["headquarter"].get("city", None),
                "postcode": dict_org["headquarter"].get("postalCode", None),
                "street": dict_org["headquarter"].get("line1", None),
            }
            if "headquarter" in dict_org
            else {}
        )

        return Organization(
            name=dict_org["name"],
            description=dict_org["description"] if "description" in dict_org else "",
            url=dict_org["url"],
            **location,
            source=SOURCE,
            source_id=dict_org["entityUrn"].replace(
                "urn:li:fs_normalized_company:", ""
            ),
        )

    return api.search_jobs, get_job, get_organization


def get_jobs():
    """
    This function fetches at most 150 job postings created within last hour from LinkedIn and filters them by language.
    After that they're stored in the database.

    We wouldn't want to fetch a lot more than that because a "you're visiting too many pages" challenge might occur.

    This routine is really slow because of the sleep function, but it's necessary to avoid the challenge.
    Could take up to 20 minutes to fetch the 150 job postings.

    We can kinda tweak the following parameters:
        * number of job postings fetched
        * time period for job postings
    """

    logger.info("Fetching job listings from LinkedIn.")

    Organization.objects.filter(source=SOURCE).delete()
    Job.objects.filter(source=SOURCE).delete()

    database_dict = DatabaseDict()
    LISTED_LAST_SECONDS = database_dict.get("LINKEDIN_LISTED_LAST_SECONDS", 3600)
    LIMIT = database_dict.get("LINKEDIN_LIMIT", 150)

    # Get the existing job and organization IDs to avoid duplicates
    existing_job_ids = set(
        Job.objects.filter(source=SOURCE).values_list("source_id", flat=True)
    )
    existing_organization_ids = set(
        Organization.objects.filter(source=SOURCE).values_list("source_id", flat=True)
    )

    search_jobs, get_job, get_organization = _create_client()

    # Fetch job listings from LinkedIn
    job_listings = [
        job_listing
        for job_listing in search_jobs(
            location_name="EMEA", listed_at=LISTED_LAST_SECONDS, limit=LIMIT
        )
        if detect(job_listing["title"]) == "en"
        and job_listing["trackingUrn"].replace("urn:li:jobPosting:", "")
        not in existing_job_ids
    ]

    # Get the jobs and filter out the ones with english title but not english description
    jobs = [get_job(job_listing) for job_listing in job_listings]
    jobs = [job for job in jobs if detect(job.description) == "en"]

    # Insert organizations to the database
    organization_ids = [
        job.organization_id for job in jobs if job.organization_id is not None
    ]
    new_organization_ids = set(organization_ids) - existing_organization_ids
    organizations = Organization.objects.bulk_create(
        [get_organization(org_id) for org_id in new_organization_ids]
    )

    # Insert skills of organizations to the database
    skills = get_skills_from_iterable(organizations, ["name", "description"])
    OrganizationSkill.objects.bulk_create(
        [
            OrganizationSkill(organization_id=org.id, skill_id=skill_id)
            for i, org in enumerate(organizations)
            for skill_id in skills[i]
        ]
    )

    logger.info(
        f"Successfully inserted {len(organizations)} new organizations and their skills into the database."
    )

    # Update the organization_id of the jobs to the real database ids
    db_organization_ids_map = dict(
        Organization.objects.filter(source_id__in=organization_ids).values_list(
            "source_id", "id"
        )
    )

    for i in range(len(jobs)):
        jobs[i].organization_id = db_organization_ids_map.get(
            jobs[i].organization_id, None
        )

    # Insert jobs to the database
    job_ids = [job.id for job in Job.objects.bulk_create(jobs)]

    # Insert skills of jobs to the database
    skills = get_skills_from_iterable(jobs, ["title", "description"])

    JobSkill.objects.bulk_create(
        [
            JobSkill(job_id=job_id, skill_id=skill_id)
            for i, job_id in enumerate(job_ids)
            for skill_id in skills[i]
        ]
    )

    # Insert occupation of jobs to the database
    occupations = get_occupations_from_iterable(jobs, ["title", "description"])

    JobOccupation.objects.bulk_create(
        [
            JobOccupation(job_id=job_id, occupation_id=occupation_id)
            for i, job_id in enumerate(job_ids)
            for occupation_id in occupations[i]
        ]
    )

    logger.info(
        f"Successfully inserted {len(jobs)} new job listings and their skills into the database."
    )
