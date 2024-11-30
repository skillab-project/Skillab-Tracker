import logging

from django.conf import settings
import pandas as pd

from api.tasks._helpers import get_skills_from_dataframe, get_occupations_from_dataframe
from api.management.commands.initdb import BATCH_SIZE
from api.models import Job, JobSkill, JobOccupation


logger = logging.getLogger(__name__)


def insert_jobs():
    file = settings.BASE_DIR / "api/tasks/data/kariera_kickstart.csv"
    if not file.exists():
        print("kariera_kickstart.csv not found")
        return

    logger.info("Inserting jobs from kariera_kickstart.csv")

    reader = pd.read_csv(
        file,
        chunksize=BATCH_SIZE,
        usecols=[
            "title",
            "description",
            "location",
            "upload_date",
            "minimum_level",
            "job_type",
            "source",
            "source_id",
        ],
    )

    for i, df in enumerate(reader):
        try:
            df["source_id"] = df["source_id"].astype(str)
            df["upload_date"] = pd.to_datetime(
                df["upload_date"], format="%Y-%m-%d"
            ).dt.date

            # Treat empty values, so they're not inferred as float and mess up skill extraction
            df["title"] = df["title"].fillna("").astype(str)
            df["description"] = df["description"].fillna("").astype(str)

            job_ids = [
                job.id
                for job in Job.objects.bulk_create(
                    [
                        Job(
                            title=row["title"],
                            description=row["description"],
                            location=row["location"],
                            upload_date=row["upload_date"],
                            experience_level=row["minimum_level"],
                            type=row["job_type"],
                            source=row["source"],
                            source_id=row["source_id"],
                        )
                        for _, row in df.iterrows()
                    ]
                )
            ]

            skills = get_skills_from_dataframe(df, ["title", "description"])
            occupations = get_occupations_from_dataframe(df, ["title", "description"])

            JobSkill.objects.bulk_create(
                [
                    JobSkill(job_id=job_id, skill_id=skill_id)
                    for i, job_id in enumerate(job_ids)
                    for skill_id in skills[i]
                ]
            )

            JobOccupation.objects.bulk_create(
                [
                    JobOccupation(job_id=job_id, occupation_id=occupation_id)
                    for i, job_id in enumerate(job_ids)
                    for occupation_id in occupations[i]
                ]
            )

            if i % 10 == 0:
                logger.info(f"Inserted batch {i} from {190_000//BATCH_SIZE}")
        except Exception as e:
            logger.error(
                f"Error inserting batch {i}: {e}. Skipping batch.", exc_info=True
            )
