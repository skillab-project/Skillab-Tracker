from datetime import datetime, timedelta
from typing import List
import logging
import time
import re

from bs4 import BeautifulSoup
import requests

from api.models import Job, JobOccupation, JobSkill
from api.tasks._helpers import (
    get_skills_from_iterable,
    get_occupations_from_iterable,
    translate_texts_fast,
    filter_unskilled_jobs,
)


logger = logging.getLogger(__name__)

BASE_URLS = [
    "https://kariera.gr",
    "https://kariera.fr",
    "https://jobs.de",
    "https://lesjeudis.com"
]

COUNTRY_MAP = {
    "https://kariera.gr": "Greece",
    "https://kariera.fr": "France",
    "https://jobs.de": "Germany",
    "https://lesjeudis.com": "France",
}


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


def insert_jobs():
    for base_url in BASE_URLS:
        logger.info(f"Inserting jobs from {base_url}.")

        source = base_url.split("//")[-1]
        site_url = requests.get(f"{base_url}/en/jobs?page=0&limit=100")
        soup = BeautifulSoup(site_url.text, "html.parser")

        max_page = int(
            soup.select_one(".ant-pagination li:nth-last-child(3)").get_text()
        )

        # Fetch all jobs of a page
        for page in range(max_page):
            site_url = requests.get(f"{base_url}/en/jobs?page={page}&limit=100")
            soup = BeautifulSoup(site_url.text, "html.parser")
            job_urls = [
                f"{base_url}{a["href"]}" for a in soup.select(".JobCard_text__2DNt5")
            ]
            jobs: List[Job] = []

            for job_url in job_urls:
                try:
                    soup = BeautifulSoup(requests.get(job_url).text, "html.parser")

                    location, upload_date, minimum_level, job_type = (
                        job.text for job in soup.select(".JobDetail_value__1yhn_")[:4]
                    )

                    jobs.append(
                        Job(
                            title=soup.select_one(".JobTitle_title__irhyN").get_text(),
                            description=soup.select_one(
                                ".JobPost_mainBody__HP1vq"
                            ).get_text(),
                            experience_level=minimum_level,
                            type=job_type,
                            location=f"{location}, {COUNTRY_MAP[base_url]}",
                            upload_date=parse_upload_date(upload_date),
                            source=source,
                            source_id=int(job_url.split("/")[-1]),
                        )
                    )

                except Exception as e:
                    logger.error(
                        f"Exception occurred while fetching jobs from {base_url}."
                    )
                    logger.error(e, exc_info=True)
                    # Wait 2 minutes before retrying in case of network error
                    time.sleep(60 * 2)

            # Translate texts in batch
            texts = translate_texts_fast(
                [text for job in jobs for text in [job.title, job.description]]
            )

            for i, (title, description) in enumerate(
                list(zip(texts[::2], texts[1::2]))
            ):
                jobs[i].title = title
                jobs[i].description = description

            # Extract Skills and Occupations from the jobs of the page
            skills = get_skills_from_iterable(jobs, ["title", "description"])
            jobs, skills = filter_unskilled_jobs(jobs, skills)
            occupations = get_occupations_from_iterable(jobs, ["title", "description"])

            # Insert Jobs and their Skills and Occupations from the page
            count_before_insert = Job.objects.filter(source=source).count()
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

            job_skills: List[JobSkill] = []
            job_occupations: List[JobOccupation] = []

            for i, job in enumerate(created_jobs):
                job_skills += [
                    JobSkill(job_id=job.id, skill_id=skill_id) for skill_id in skills[i]
                ]
                job_occupations += [
                    JobOccupation(job_id=job.id, occupation_id=occupation_id)
                    for occupation_id in occupations[i]
                ]

            JobSkill.objects.bulk_create(job_skills, ignore_conflicts=True)
            JobOccupation.objects.bulk_create(job_occupations, ignore_conflicts=True)

            logger.info(f"Inserted page {page} from {base_url}")

            if (
                count_before_insert == Job.objects.filter(source=source).count()
            ):
                logger.info(
                    f"Exiting {base_url} at page {page} early because an existing job was found at the database."
                )
                break
