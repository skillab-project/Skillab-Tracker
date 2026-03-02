from typing import Iterator
import logging

from django.conf import settings
import pandas as pd
import re

from api.tasks._helpers import get_skills_from_dataframe, get_occupations_from_dataframe
from api.tasks._nuts_mapper import map_nuts_labels
from api.management.commands.initdb import BATCH_SIZE
from api.models import Job, JobSkill, JobOccupation


logger = logging.getLogger(__name__)


COUNTRY_MAP = {
    "kariera.gr": "Greece",
    "kariera.fr": "France",
    "lesjeudis.com": "France",
    "jobbguru.se": "Sweden",
    "jobbland.se": "Sweden",
    "jobs.de": "Germany",
    "jobmedic.co.uk": "UK",
}

COUNTRY_CODE_MAP = {
    "kariera.gr": "EL",
    "kariera.fr": "FR",
    "lesjeudis.com": "FR",
    "jobbguru.se": "SE",
    "jobbland.se": "SE",
    "jobs.de": "DE",
    "jobmedic.co.uk": "UK",
}


def insert_jobs():
    file = settings.BASE_DIR / "api/tasks/data/kariera_kickstart.csv"
    if not file.exists():
        print(f"{file} not found")
        return

    logger.info(f"Inserting jobs from {file}.")

    reader: Iterator[pd.DataFrame] = pd.read_csv(
        file,
        chunksize=BATCH_SIZE,
        usecols=[
            "listing_id",
            "job_title",
            "location",
            "description",
            "domain",
            "posted_date",
            "minimum_level",
            "job_type",
        ],
        dtype="str",
    )

    for i, df in enumerate(reader):
        try:
            df: pd.DataFrame

            df.rename(
                columns={
                    "listing_id": "source_id",
                    "job_title": "title",
                    "domain": "source",
                    "posted_date": "upload_date",
                },
                inplace=True,
            )

            # Drop jobs without title or description
            df.dropna(subset=["title", "description"], inplace=True)

            # Regex-like to take only the + domain part from https://
            df["source"] = (
                df["source"]
                .str.replace("https://", "", regex=False)
                .str.replace("www.", "", regex=False)
            )

            # Make column country
            df["country"] = df["source"].map(COUNTRY_MAP)
            df["location_code"] = df["source"].map(COUNTRY_CODE_MAP)

            # Drop where country is None
            df.dropna(subset=["country"], inplace=True)

            # create location location + country
            df["location"] = df["location"].fillna("").str.strip()
            df["location"] = (df["location"] + ", " + df["country"]).str.strip()
            df["location"] = df["location"].str.replace(r"^,\s*", "", regex=True)

            df[["nuts1", "nuts2", "nuts3"]] = df.apply(
                lambda row: pd.Series(
                    map_nuts_labels(row["location"], row["location_code"])
                ),
                axis=1,
            )

            # Drop the 'country' column
            df.drop(columns=["country"], inplace=True)

            # Make "nan" values None
            df = df.astype(object).where(pd.notna(df), None)

            # Change to the correct date format
            df["upload_date"] = pd.to_datetime(df["upload_date"])

            # Filter out the Greek posts
            unwanted_chars = ["α", "ε", "ο","ι","η" ,"υ"]
            pattern = "|".join(map(re.escape, unwanted_chars))
            df = df[~df["description"].str.contains(pattern, na=False, regex=True)]

            job_ids = [
                job.id
                for job in Job.objects.bulk_create(
                    [
                        Job(
                            title=row["title"],
                            description=row["description"],
                            location=row["location"],
                            location_code=row["location_code"],
                            nuts1=row["nuts1"],
                            nuts2=row["nuts2"],
                            nuts3=row["nuts3"],
                            upload_date=row["upload_date"],
                            experience_level=row["minimum_level"],
                            type=row["job_type"],
                            source=row["source"],
                            source_id=row["source_id"],
                        )
                        for _, row in df.iterrows()
                    ],
                    update_conflicts=True,
                    unique_fields=["source", "source_id"],
                    update_fields=[
                        "title",
                        "description",
                        "location",
                        "location_code",
                        "nuts1",
                        "nuts2",
                        "nuts3",
                        "upload_date",
                        "experience_level",
                        "type",
                    ],
                )
            ]

            skills = get_skills_from_dataframe(df, ["title", "description"])
            occupations = get_occupations_from_dataframe(df, ["title", "description"])

            JobSkill.objects.bulk_create(
                [
                    JobSkill(job_id=job_id, skill_id=skill_id)
                    for i, job_id in enumerate(job_ids)
                    for skill_id in skills[i]
                ],
                ignore_conflicts=True,
            )

            JobOccupation.objects.bulk_create(
                [
                    JobOccupation(job_id=job_id, occupation_id=occupation_id)
                    for i, job_id in enumerate(job_ids)
                    for occupation_id in occupations[i]
                ],
                ignore_conflicts=True,
            )

            if i % 10 == 0:
                logger.info(f"Inserted batch {i}.")
        except Exception as e:
            logger.error(
                f"Error inserting batch {i}: {e}. Skipping batch.", exc_info=True
            )
