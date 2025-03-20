from typing import List
import logging
import time

from api.models import Job, JobOccupation, JobSkill

from bs4 import BeautifulSoup
import requests

from api.tasks._helpers import (
    get_skills_from_iterable,
    get_occupations_from_iterable,
    translate_texts_fast,
    filter_unskilled_jobs_without_orgs,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://jobbland.se"
SOURCE = "jobbland.se"


def insert_jobs():
    logger.info(f"Inserting jobs from {BASE_URL}.")
    site_url = requests.get(f"{BASE_URL}/lediga-jobb?order_by=date_posted")
    soup = BeautifulSoup(site_url.text, "html.parser")

    pagination_links = soup.find_all("a", class_="ds-pagination__link")
    max_page = int((pagination_links[-2].get("aria-label", "")).split()[-1])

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

                title = soup.select_one(".header__title").get_text()

                description = soup.select_one(".description--jobentry").get_text()

                location = (
                    soup.find_all("p", class_="header__info")[0].find("a").text.strip()
                )

                upload_date = (
                    soup.find_all("p", class_="header__info")[1]
                    .find("span")
                    .text.split()[-1]
                )

                jobs.append(
                    Job(
                        title=soup.select_one(".header__title").get_text(),
                        description=soup.select_one(
                            ".description--jobentry"
                        ).get_text(),
                        experience_level=None,
                        type=None,
                        location=f"{location}, Sweden",
                        upload_date=soup.find_all("p", class_="header__info")[1]
                        .find("span")
                        .text.split()[-1],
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
        texts = translate_texts_fast(
            [text for job in jobs for text in [job.title, job.description]]
        )

        for i, (title, description) in enumerate(list(zip(texts[::2], texts[1::2]))):
            jobs[i].title = title
            jobs[i].description = description

        # Extract Skills and Occupations from the jobs of the page
        skills = get_skills_from_iterable(jobs, ["title", "description"])
        jobs, skills = filter_unskilled_jobs_without_orgs(jobs, skills)
        occupations = get_occupations_from_iterable(jobs, ["title", "description"])

        # Insert Jobs and their Skills and Occupations from the page
        count_before_insert = Job.objects.filter(source=SOURCE).count()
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

        logger.info(f"Inserted page {page} from {SOURCE}")

        if count_before_insert == Job.objects.filter(source=SOURCE).count():
            logger.info(
                f"Exiting {SOURCE} at page {page} early because the page was full of existing jobs."
            )
            break
