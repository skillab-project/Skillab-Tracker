import logging

from django.conf import settings
import pandas as pd

from api.models import EscoSkill, IscoOccupation, JobSkill, JobOccupation, Job
from api.tasks._nuts_mapper import map_nuts_labels
from django.db.models import Count

# Setup logging and initialize variables
logger = logging.getLogger(__name__)
oja_files = list((settings.BASE_DIR / "api/tasks/data/oja_data").rglob("*.csv"))


# Create mappings for skills and occupations
unique_labels = (
    EscoSkill.objects.values("label")
    .annotate(label_count=Count("label"))
    .filter(label_count=1)
    .values_list("label", flat=True)
)

skill_mapping = dict(
    EscoSkill.objects.filter(label__in=unique_labels).values_list("label", "id")
)

esco_occupations = IscoOccupation.objects.values_list("id", flat=True)

occupation_mapping = dict(
    [
        (occupation_id.split("/")[-1], occupation_id)
        for occupation_id in esco_occupations
    ]
)


# Start processing files
for i, file in enumerate(oja_files):
    df = pd.read_csv(file, dtype=str)

    # Only keep interesting columns
    df = df[
        [
            "oja_id",
            "first_active_date",
            "occupation4d_id",
            "skill",
            "city",
            "country",
            "country_id",
            "contract",
            "working_time",
            "experience",
        ]
    ]

    # Find location and drop old columns
    df["location"] = df["city"].fillna("") + ", " + df["country"]
    df["location"] = df["location"].str.replace("^, ", "", regex=True).str.strip()
    df.drop(columns=["city", "country"], inplace=True)
    df.rename(columns={"country_id": "location_code"}, inplace=True)
    df["location_code"] = df["location_code"].str.upper()

    # Find type and drop old columns
    df["type"] = df["contract"] + ", " + df["working_time"]
    df.drop(columns=["contract", "working_time"], inplace=True)

    # Set source, and rename id to source_id
    df["source"] = "OJA"
    df.rename(columns={"oja_id": "source_id"}, inplace=True)

    # Map skills and occupations
    df["skill_id"] = df["skill"].map(skill_mapping)
    df["occupation_id"] = df["occupation4d_id"].str[1:].map(occupation_mapping)
    df.drop(columns=["skill", "occupation4d_id"], inplace=True)

    # Filter out rows with NaNs in skill_id or occupation_id
    df = df.dropna(subset=["skill_id", "occupation_id"])

    # Rename columns
    df.rename(
        columns={
            "first_active_date": "upload_date",
            "experience": "experience_level",
        },
        inplace=True,
    )

    # Groupby source_id and make skill_id and occupation_id lists
    df = df.groupby("source_id").agg(
        {
            "location": "first",
            "location_code": "first",
            "type": "first",
            "upload_date": "first",
            "experience_level": "first",
            "source_id": "first",
            "source": "first",
            "skill_id": lambda x: list(set(x)),
            "occupation_id": lambda x: list(set(x)),
        }
    )

    df[["nuts1", "nuts2", "nuts3"]] = df.apply(
        lambda row: pd.Series(map_nuts_labels(row["location"], row["location_code"])),
        axis=1,
    )

    # Insert Jobs in bulk
    jobs = Job.objects.bulk_create(
        [
            Job(
                location=row["location"],
                location_code=row["location_code"],
                nuts1=row["nuts1"],
                nuts2=row["nuts2"],
                nuts3=row["nuts3"],
                type=row["type"],
                upload_date=row["upload_date"],
                experience_level=row["experience_level"],
                source_id=row["source_id"],
                source=row["source"],
            )
            for _, row in df.iterrows()
        ],
        update_conflicts=True,
        unique_fields=["source_id", "source"],
        update_fields=[
            "location",
            "location_code",
            "nuts1",
            "nuts2",
            "nuts3",
            "type",
            "upload_date",
            "experience_level",
        ],
    )

    # Insert JobSkills and JobOccupations in bulk
    job_skills = []
    job_occupations = []
    for job, (_, row) in zip(jobs, df.iterrows()):
        for skill_id in row["skill_id"]:
            job_skills.append(JobSkill(job_id=job.id, skill_id=skill_id))

        for occupation_id in row["occupation_id"]:
            job_occupations.append(
                JobOccupation(job_id=job.id, occupation_id=occupation_id)
            )

    JobSkill.objects.bulk_create(
        job_skills, ignore_conflicts=True, unique_fields=["job_id", "skill_id"]
    )
    JobOccupation.objects.bulk_create(
        job_occupations,
        ignore_conflicts=True,
        unique_fields=["job_id", "occupation_id"],
    )

    # Log progress
    logger.info(f"Inserted {len(jobs)}, file {i + 1}/{len(oja_files)}")
