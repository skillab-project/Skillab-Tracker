import pandas as pd

from helpers import download_file, decompress_file


def get_fp7_projects():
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
        usecols=["id", "title", "startDate", "endDate", "totalCost", "objective"],
    )

    projects["source"] = "FP7"

    projects = projects.merge(
        pd.read_csv(
            "./cordis-fp7projects-csv/csv/webLink.csv",
            sep=";",
            usecols=["projectID", "physUrl"],
        ),
        how="left",
        left_on="id",
        right_on="projectID",
    ).drop(columns=["projectID"])

    organizations = pd.read_csv(
        "./cordis-fp7projects-csv/csv/organization.csv",
        sep=";",
        usecols=[
            "projectID",
            "role",
            "name",
            "organizationURL",
            "street",
            "postCode",
            "city",
            "country",
        ],
    )


def get_fp7_publications():
    # download_file("https://cordis.europa.eu/data/FP7PC_DM_PROJ_PUBLICATIONS.csv")

    # PROJECT_ID could be used to be matched with the projects
    # Pity it has no publish date information
    publications = pd.read_csv(
        "FP7PC_DM_PROJ_PUBLICATIONS.csv",
        sep=";",
        usecols=[
            "PROJECT_ID",
            "TITLE",
            "AUTHOR",
            "REPOSITORY_URL",
            "JOURNAL_TITLE",
            "PUBLISHER",
            "QA_PROCESSED_DOI",
        ],
    )

    publications["source"] = "FP7"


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
        usecols=["id", "title", "startDate", "endDate", "totalCost", "objective"],
    )

    projects = projects.merge(
        pd.read_csv(
            "./cordis-h2020projects-csv/csv/webLink.csv",
            sep=";",
            usecols=["projectID", "physUrl"],
        ),
        how="left",
        left_on="id",
        right_on="projectID",
    ).drop(columns=["projectID"])

    projects["source"] = "H2020"

    organizations = pd.read_csv(
        "./cordis-h2020projects-csv/csv/organization.csv",
        sep=";",
        usecols=[
            "projectID",
            "role",
            "name",
            "organizationURL",
            "street",
            "postCode",
            "city",
            "country",
        ],
    )


def get_horizon2020_publications():
    decompress_file(
        download_file(
            "https://cordis.europa.eu/data/cordis-h2020projectPublications-csv.zip"
        )
    )

    publications = pd.read_csv(
        "./cordis-h2020projectPublications-csv/csv\\projectPublications.csv",
        sep=";",
        usecols=[
            "title",
            "isPublishedAs",
            "publishedYear",
            "authors",
            "journalTitle",
            "doi",
        ],
    )

    publications["source"] = "H2020"

    print(publications.columns)


if __name__ == "__main__":
    pass
