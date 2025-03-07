import logging

import pandas as pd

from api.management.commands.initdb import BATCH_SIZE as GENERAL_BATCH_SIZE
from api.models import (
    Project,
    Organization,
    ProjectOrganization,
    Article,
    ProjectSkill,
)
from api.tasks._helpers import (
    get_skills_from_dataframe,
    source_id_to_db_id,
    DatabaseDict,
)


logger = logging.getLogger(__name__)
BATCH_SIZE = DatabaseDict().get("CORDIS_BATCH_SIZE", GENERAL_BATCH_SIZE)


FILE_MAPS = {
    "project": {
        "cordis-fp7": "./cordis-fp7projects-csv/project.csv",
        "cordis-h2020": "./cordis-h2020projects-csv/project.csv",
    },
    "url": {
        "cordis-fp7": "./cordis-fp7projects-csv/webLink.csv",
        "cordis-h2020": "./cordis-h2020projects-csv/webLink.csv",
    },
    "organization": {
        "cordis-fp7": "./cordis-fp7projects-csv/organization.csv",
        "cordis-h2020": "./cordis-h2020projects-csv/organization.csv",
    },
    "publication": {
        "cordis-fp7": "./FP7PC_DM_PROJ_PUBLICATIONS.csv",
        "cordis-h2020": "./cordis-h2020projectPublications-csv/projectPublications.csv",
    },
}

PUBLICATION_COLUMNS = {
    "cordis-fp7": [
        "RECORD_ID",
        "PROJECT_ID",
        "TITLE",
        "AUTHOR",
        "REPOSITORY_URL",
        "JOURNAL_TITLE",
        "QA_PROCESSED_DOI",
    ],
    "cordis-h2020": [
        "id",
        "projectID",
        "title",
        "publishedYear",
        "authors",
        "journalTitle",
        "doi",
    ],
}

PUBLICATION_COLUMN_MAPPER = {
    "cordis-fp7": {
        "PROJECT_ID": "project_id",
        "RECORD_ID": "source_id",
        "TITLE": "title",
        "AUTHOR": "authors",
        "REPOSITORY_URL": "url",
        "JOURNAL_TITLE": "journal",
        "QA_PROCESSED_DOI": "doi",
    },
    "cordis-h2020": {
        "id": "source_id",
        "projectID": "project_id",
        "title": "title",
        "journalTitle": "journal",
    },
}


def insert_cordis_projects(source: str):
    existing_projects_source_ids = Project.objects.filter(source=source).values_list(
        "source_id", flat=True
    )

    projects = pd.read_csv(
        FILE_MAPS["project"][source],
        sep=";",
        usecols=["id", "title", "startDate", "endDate", "totalCost", "objective"],
        dtype=str,
    )

    projects = projects[~projects["id"].isin(existing_projects_source_ids)]
    projects["title"] = projects["title"].fillna("")
    projects["objective"] = projects["objective"].fillna("")

    # Convert the total cost to a numeric value
    projects["totalCost"] = pd.to_numeric(
        projects["totalCost"].str.replace(",", "."), errors="coerce"
    )

    # Some dates are not in date format (e.g YYYY-MM-DD), we will replace them with None
    projects["startDate"] = pd.to_datetime(
        projects["startDate"], errors="coerce"
    ).dt.strftime("%Y-%m-%d")
    projects["endDate"] = pd.to_datetime(
        projects["endDate"], errors="coerce"
    ).dt.strftime("%Y-%m-%d")

    # Load their URLs as well
    projects = projects.merge(
        pd.read_csv(
            FILE_MAPS["url"][source],
            sep=";",
            usecols=["projectID", "physUrl"],
            dtype=str,
        ),
        how="left",
        left_on="id",
        right_on="projectID",
    ).drop(columns=["projectID"])

    # There are multiple URLs for each project, we will only keep the first one
    projects.drop_duplicates(subset=["id"], inplace=True)
    projects.where(projects.notna(), None, inplace=True)  # Replace NaN with None

    logger.info(
        f"Found {len(projects)} new projects from {source}. Inserting them into batches."
    )

    for i in range(0, len(projects), BATCH_SIZE):
        project_batch = projects.iloc[i : i + BATCH_SIZE]

        project_ids = [
            p.id
            for p in Project.objects.bulk_create(
                [
                    Project(
                        title=row["title"],
                        start_date=row["startDate"],
                        end_date=row["endDate"],
                        total_cost=row["totalCost"],
                        objective=row["objective"],
                        url=row["physUrl"],
                        source=source,
                        source_id=row["id"],
                    )
                    for _, row in project_batch.iterrows()
                ]
            )
        ]

        skills = get_skills_from_dataframe(project_batch, ["title", "objective"])

        ProjectSkill.objects.bulk_create(
            [
                ProjectSkill(project_id=project_id, skill_id=skill_id)
                for i, project_id in enumerate(project_ids)
                for skill_id in skills[i]
            ]
        )

        logger.info(
            f"Inserted {i + BATCH_SIZE} projects and their skills from {source} so far."
        )


def insert_cordis_organizations(source: str):
    # Organizations are shared between FP7 and H2020, so we check for both cordis-fp7 and cordis-h2020
    existing_org_source_ids = Organization.objects.filter(
        source__contains="cordis"
    ).values_list("source_id", flat=True)

    organizations = pd.read_csv(
        FILE_MAPS["organization"][source],
        sep=";",
        usecols=[
            "organisationID",
            "name",
            "organizationURL",
            "street",
            "postCode",
            "city",
            "country",
        ],
        dtype=str,
    )

    # Drop duplicate organizations (some organizations have many projects)
    # Drop rows that have no organization id (about 300 and don't know what they are)
    # Drop rows that have already been inserted
    organizations.drop_duplicates(subset=["organisationID"], inplace=True)
    organizations = organizations[
        ~organizations["organisationID"].isin(existing_org_source_ids)
    ]
    organizations.dropna(subset=["organisationID"], inplace=True)

    # Replace NaN with None
    organizations.where(organizations.notna(), None, inplace=True)

    Organization.objects.bulk_create(
        [
            Organization(
                name=row["name"],
                url=row["organizationURL"],
                country=row["country"],
                city=row["city"],
                postcode=row["postCode"],
                street=row["street"],
                source=source,
                source_id=row["organisationID"],
            )
            for _, row in organizations.iterrows()
        ]
    )

    logger.info(f"Inserted new {len(organizations)} from {source} organizations.")


def insert_cordis_project_org_relationships(source: str):
    project_organization = pd.read_csv(
        FILE_MAPS["organization"][source],
        sep=";",
        usecols=[
            "projectID",
            "organisationID",
            "role",
        ],
        dtype=str,
    )

    # Rename the columns to match the database
    project_organization.rename(
        columns={"projectID": "project_id", "organisationID": "organization_id"},
        inplace=True,
    )

    # Replace the source IDs with the actual IDs
    project_organization["organization_id"] = source_id_to_db_id(
        project_organization["organization_id"], Organization, source
    )

    project_organization["project_id"] = source_id_to_db_id(
        project_organization["project_id"], Project, source
    )

    # Drop rows that are not in the database to avoid foreign key constraint errors
    project_organization.dropna(subset=["project_id", "organization_id"], inplace=True)

    # Delete the existing relationships
    ProjectOrganization.objects.filter(
        project_id__in=project_organization["project_id"],
        organization_id__in=project_organization["organization_id"],
    ).delete()

    # Because of large number of records, the dataframe will be stored into filesystem amd then loaded into database via postgres-copy
    project_organization.to_csv("project_organization.csv", index=False)
    ProjectOrganization.objects.from_csv("project_organization.csv")

    logger.info(
        f"Inserted {len(project_organization)} {source} project-organization relationships."
    )


def insert_cordis_publications(source: str):
    existing_publications_source_ids = Article.objects.filter(
        source=source
    ).values_list("source_id", flat=True)

    publications = pd.read_csv(
        FILE_MAPS["publication"][source],
        sep=";",
        usecols=PUBLICATION_COLUMNS[source],
        dtype=str,
    )

    # Rename the columns to match the database
    publications.rename(columns=PUBLICATION_COLUMN_MAPPER[source], inplace=True)

    # Drop articles without title
    publications.dropna(subset=["title"], inplace=True)

    # Drop articles that are already in the database
    publications = publications[
        ~publications["source_id"].isin(existing_publications_source_ids)
    ]

    # Some whitespaces mess with the csv format, we will replace them.
    publications.replace({r"\s+": " "}, inplace=True, regex=True)

    # Get database project_id, instead of source_id
    publications["project_id"] = source_id_to_db_id(
        publications["project_id"], Project, source
    )

    publications["source"] = source

    # Make publication year a publication date in case of cordis-h2020
    if source == "cordis-h2020":
        publications["publication_date"] = (
            publications["publishedYear"]
            .fillna("")
            .apply(lambda x: f"{x}-01-01" if len(x) == 4 and x.isdigit() else None)
        )
        publications.drop(columns=["publishedYear"], inplace=True)

    # Because of large number of records, the dataframe will be stored into filesystem amd then loaded into database via postgres-copy
    publications.to_csv(f"{source}_publications.csv", index=False, sep=";")
    Article.objects.from_csv(f"{source}_publications.csv", delimiter=";")

    logger.info(f"Inserted {len(publications)} new {source} publications.")
