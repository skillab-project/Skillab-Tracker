import shutil
import os

import pandas as pd
import numpy as np

from api.models import Project, Organization, ProjectOrganization, Article
from .helpers import download_file, decompress_file, treat_na_dates


SOURCE = "cordis"


def get_fp7_projects():
    """
    This function downloads the FP7 projects from the CORDIS website and inserts them into the database.
    It also inserts the organizations that are part of the projects and the relationships between them.
    """

    decompress_file(
        download_file("https://cordis.europa.eu/data/cordis-fp7projects-csv.zip"),
        exclude=[
            "csv/topics.csv",
            "csv/webItem.csv",
            "csv/legalBasis.csv",
            "csv/euroSciVoc.csv",
        ],
    )

    projects = pd.read_csv(
        "./cordis-fp7projects-csv/csv/project.csv",
        sep=";",
        thousands=",",
        usecols=["id", "title", "startDate", "endDate", "totalCost", "objective"],
        dtype={
            "id": str,
            "title": str,
            "startDate": str,
            "endDate": str,
            "totalCost": float,
            "objective": str,
        },
    )

    projects["source"] = SOURCE

    projects = projects.merge(
        pd.read_csv(
            "./cordis-fp7projects-csv/csv/webLink.csv",
            sep=";",
            usecols=["projectID", "physUrl"],
            dtype={"projectID": str, "physUrl": str},
        ),
        how="left",
        left_on="id",
        right_on="projectID",
    ).drop(columns=["projectID"])
    # There are multiple URLS for each project, we will only keep the first one
    projects.drop_duplicates(subset=["id"], inplace=True)
    projects.where(projects.notna(), None, inplace=True)  # Replace NaN with None

    projects.rename(
        columns={
            "id": "source_id",
            "startDate": "start_date",
            "endDate": "end_date",
            "totalCost": "total_cost",
            "physUrl": "url",
        },
        inplace=True,
    )

    Project.objects.bulk_create(
        [Project(**row) for row in projects.to_dict(orient="records")]
    )

    organizations = pd.read_csv(
        "./cordis-fp7projects-csv/csv/organization.csv",
        sep=";",
        usecols=[
            "projectID",
            "organisationID",
            "role",
            "name",
            "organizationURL",
            "street",
            "postCode",
            "city",
            "country",
        ],
        dtype={
            "projectID": str,
            "organisationID": str,
            "role": str,
            "name": str,
            "organizationURL": str,
            "street": str,
            "postCode": str,
            "city": str,
            "country": str,
        },
    )

    # Drop rows that have no organization id (about 300 and don't know what they are)
    organizations.dropna(subset=["organisationID"], inplace=True)

    organizations.where(
        organizations.notna(), None, inplace=True
    )  # Replace NaN with None

    project_organization = organizations[["projectID", "organisationID", "role"]].copy()

    organizations.drop(columns=["projectID", "role"], inplace=True)
    organizations.drop_duplicates(subset=["organisationID"], inplace=True)
    organizations["source"] = SOURCE

    organizations.rename(
        columns={
            "organisationID": "source_id",
            "organizationURL": "url",
            "postCode": "postcode",
        },
        inplace=True,
    )

    Organization.objects.bulk_create(
        Organization(**row) for row in organizations.to_dict(orient="records")
    )

    # Find ids of inserted projects and organizations
    project_organization = (
        project_organization.merge(
            pd.DataFrame(
                Project.objects.filter(
                    source=SOURCE, source_id__in=project_organization["projectID"]
                ).values("id", "source_id")
            ),
            how="left",
            left_on="projectID",
            right_on="source_id",
        )
        .drop(columns=["projectID", "source_id"])
        .rename(columns={"id": "project_id"})
    )

    project_organization = (
        project_organization.merge(
            pd.DataFrame(
                Organization.objects.filter(
                    source=SOURCE, source_id__in=project_organization["organisationID"]
                ).values("id", "source_id")
            ),
            how="left",
            left_on="organisationID",
            right_on="source_id",
        )
        .drop(columns=["organisationID", "source_id"])
        .rename(columns={"id": "organization_id"})
    )

    # Because of large number of records, the dataframe will be stored into filesystem amd then loaded into database via postgres-copy
    project_organization.to_csv("project_organization.csv", index=False)
    ProjectOrganization.objects.from_csv("project_organization.csv")

    # Clean up
    os.remove("project_organization.csv")
    shutil.rmtree("cordis-fp7projects-csv")


def get_horizon2020_projects():
    decompress_file(
        download_file("https://cordis.europa.eu/data/cordis-h2020projects-csv.zip"),
        exclude=[
            "csv/topics.csv",
            "csv/webItem.csv",
            "csv/legalBasis.csv",
            "csv/euroSciVoc.csv",
        ],
    )

    projects = pd.read_csv(
        "./cordis-h2020projects-csv/csv/project.csv",
        sep=";",
        thousands=",",
        usecols=["id", "title", "startDate", "endDate", "totalCost", "objective"],
        dtype={
            "id": str,
            "title": str,
            "startDate": str,
            "endDate": str,
            "totalCost": float,
            "objective": str,
        },
    )

    projects = projects.merge(
        pd.read_csv(
            "./cordis-h2020projects-csv/csv/webLink.csv",
            sep=";",
            usecols=["projectID", "physUrl"],
            dtype={"projectID": str, "physUrl": str},
        ),
        how="left",
        left_on="id",
        right_on="projectID",
    ).drop(columns=["projectID"])
    # There are multiple URLS for each project, we will only keep the first one
    projects.drop_duplicates(subset=["id"], inplace=True)

    projects["source"] = SOURCE
    projects.where(projects.notna(), None, inplace=True)  # Replace NaN with None

    projects.rename(
        columns={
            "id": "source_id",
            "startDate": "start_date",
            "endDate": "end_date",
            "totalCost": "total_cost",
            "physUrl": "url",
        },
        inplace=True,
    )

    Project.objects.bulk_create(
        [Project(**row) for row in projects.to_dict(orient="records")]
    )

    organizations = pd.read_csv(
        "./cordis-h2020projects-csv/csv/organization.csv",
        sep=";",
        usecols=[
            "projectID",
            "organisationID",
            "role",
            "name",
            "organizationURL",
            "street",
            "postCode",
            "city",
            "country",
        ],
        dtype={
            "projectID": str,
            "organisationID": str,
            "role": str,
            "name": str,
            "organizationURL": str,
            "street": str,
            "postCode": str,
            "city": str,
            "country": str,
        },
    )

    organizations.where(
        organizations.notna(), None, inplace=True
    )  # Replace NaN with None

    project_organization = organizations[["projectID", "organisationID", "role"]].copy()

    # Before inserting organizations, we need to drop the ones that are already in the
    # database based on source_id and source. FP7 and H2020 have share organizations.
    organizations.drop(columns=["projectID", "role"], inplace=True)
    organizations.drop_duplicates(subset=["organisationID"], inplace=True)
    organizations = organizations[
        ~organizations["organisationID"].isin(
            Organization.objects.filter(source=SOURCE).values_list(
                "source_id", flat=True
            )
        )
    ]
    organizations["source"] = SOURCE

    organizations.rename(
        columns={
            "organisationID": "source_id",
            "organizationURL": "url",
            "postCode": "postcode",
        },
        inplace=True,
    )

    Organization.objects.bulk_create(
        Organization(**row) for row in organizations.to_dict(orient="records")
    )

    project_organization = (
        project_organization.merge(
            pd.DataFrame(
                Project.objects.filter(
                    source=SOURCE, source_id__in=project_organization["projectID"]
                ).values("id", "source_id")
            ),
            how="left",
            left_on="projectID",
            right_on="source_id",
        )
        .drop(columns=["projectID", "source_id"])
        .rename(columns={"id": "project_id"})
    )

    project_organization = (
        project_organization.merge(
            pd.DataFrame(
                Organization.objects.filter(
                    source=SOURCE, source_id__in=project_organization["organisationID"]
                ).values("id", "source_id")
            ),
            how="left",
            left_on="organisationID",
            right_on="source_id",
        )
        .drop(columns=["organisationID", "source_id"])
        .rename(columns={"id": "organization_id"})
    )

    # Because of large number of records, the dataframe will be stored into filesystem amd then loaded into database via postgres-copy
    project_organization.to_csv("project_organization.csv", index=False)
    ProjectOrganization.objects.from_csv("project_organization.csv")

    # Clean up
    os.remove("project_organization.csv")
    shutil.rmtree("cordis-h2020projects-csv")


def get_fp7_publications():
    download_file("https://cordis.europa.eu/data/FP7PC_DM_PROJ_PUBLICATIONS.csv")

    # Pity it has no publish date information nor summary/text
    publications = pd.read_csv(
        "FP7PC_DM_PROJ_PUBLICATIONS.csv",
        sep=";",
        usecols=[
            "RECORD_ID",
            "PROJECT_ID",
            "TITLE",
            "AUTHOR",
            "REPOSITORY_URL",
            "JOURNAL_TITLE",
            "QA_PROCESSED_DOI",
        ],
        dtype={
            "RECORD_ID": str,
            "PROJECT_ID": str,
            "TITLE": str,
            "AUTHOR": str,
            "REPOSITORY_URL": str,
            "JOURNAL_TITLE": str,
            "QA_PROCESSED_DOI": str,
        },
    )

    publications["source"] = SOURCE

    # Drop articles without title
    publications.dropna(subset=["TITLE"], inplace=True)

    # Some whitespaces mess with the csv format, we will replace them.
    publications.replace({r"\s+": " "}, inplace=True, regex=True)

    # Get real project id (not one of source)
    publications = publications.merge(
        pd.DataFrame(
            Project.objects.filter(
                source=SOURCE, source_id__in=publications["PROJECT_ID"]
            ).values("id", "source_id")
        ),
        how="left",
        left_on="PROJECT_ID",
        right_on="source_id",
    )

    publications.drop(columns=["PROJECT_ID", "source_id"], inplace=True)
    publications["id"] = publications["id"].astype("Int64")

    publications.rename(
        columns={
            "id": "project_id",
            "RECORD_ID": "source_id",
            "TITLE": "title",
            "AUTHOR": "authors",
            "REPOSITORY_URL": "url",
            "JOURNAL_TITLE": "journal",
            "QA_PROCESSED_DOI": "doi",
        },
        inplace=True,
    )

    # Because of large number of records, the dataframe will be stored into filesystem amd then loaded into database via postgres-copy
    publications.to_csv("fp7_publications.csv", index=False, sep=";")
    Article.objects.from_csv("fp7_publications.csv", delimiter=";")

    # Clean up
    os.remove("fp7_publications.csv")
    os.remove("FP7PC_DM_PROJ_PUBLICATIONS.csv")


def get_horizon2020_publications():
    decompress_file(
        download_file(
            "https://cordis.europa.eu/data/cordis-h2020projectPublications-csv.zip"
        )
    )

    # Pity it has no summary/text nor exact date (only year)
    publications = pd.read_csv(
        "./cordis-h2020projectPublications-csv/csv\\projectPublications.csv",
        sep=";",
        usecols=[
            "id",
            "projectID",
            "title",
            "publishedYear",
            "authors",
            "journalTitle",
            "doi",
        ],
        dtype={
            "id": str,
            "projectID": str,
            "title": str,
            "publishedYear": str,
            "authors": str,
            "journalTitle": str,
            "doi": str,
        },
    )

    publications["source"] = SOURCE

    # Drop articles without title
    publications.dropna(subset=["title"], inplace=True)

    # Some whitespaces mess with the csv format, we will replace them.
    publications.replace({r"\s+": " "}, inplace=True, regex=True)

    # Get real project id (not one of source)
    publications = publications.merge(
        pd.DataFrame(
            Project.objects.filter(
                source=SOURCE, source_id__in=publications["projectID"]
            ).values("id", "source_id")
        ),
        how="left",
        left_on="projectID",
        right_on="source_id",
        suffixes=("", "_project"),
    )
    publications.drop(columns=["projectID", "source_id"], inplace=True)

    # Make published year a date
    publications["publication_date"] = publications["publishedYear"].map(
        lambda y: f"{y}-01-01" if not pd.isna(y) else None
    )
    publications.drop(columns=["publishedYear"], inplace=True)

    publications.rename(
        columns={
            "id": "source_id",
            "id_project": "project_id",
            "title": "title",
            "authors": "authors",
            "journalTitle": "journal",
        },
        inplace=True,
    )

    # Because of large number of records, the dataframe will be stored into filesystem amd then loaded into database via postgres-copy
    publications.to_csv("h2020_publications.csv", index=False, sep=";")
    Article.objects.from_csv("h2020_publications.csv", delimiter=";")

    # Clean up
    os.remove("h2020_publications.csv")
    shutil.rmtree("cordis-h2020projectPublications-csv")


def get_cordis():
    Project.objects.filter(source=SOURCE).delete()
    Organization.objects.filter(source=SOURCE).delete()
    Article.objects.filter(source=SOURCE).delete()
    get_fp7_projects()
    get_horizon2020_projects()
    get_fp7_publications()
    get_horizon2020_publications()
