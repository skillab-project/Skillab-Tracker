import logging
import shutil
import os

from api.tasks._helpers import download_file, decompress_file
from api.tasks._cordis import (
    insert_cordis_projects,
    insert_cordis_organizations,
    insert_cordis_project_org_relationships,
    insert_cordis_publications,
)


SOURCE = "cordis-h2020"
logger = logging.getLogger(__name__)


def _download_h2020_resources():
    """
    This function downloads the horizon2020 projects, organizations and publications from the CORDIS website.
    """

    decompress_file(
        download_file("https://cordis.europa.eu/data/cordis-h2020projects-csv.zip"),
        exclude=[
            "csv/topics.csv",
            "csv/webItem.csv",
            "csv/legalBasis.csv",
            "csv/euroSciVoc.csv",
        ],
    )

    decompress_file(
        download_file(
            "https://cordis.europa.eu/data/cordis-h2020projectPublications-csv.zip"
        )
    )


def _remove_h2020_resources():
    """
    This function removes the horizon2020 resources that were downloaded and the generated files.
    """

    os.remove("project_organization.csv")
    shutil.rmtree("cordis-h2020projects-csv")
    os.remove(f"{SOURCE}_publications.csv")
    shutil.rmtree("cordis-h2020projectPublications-csv")


def get_h2020_data():
    """
    Downloads and inserts H2020 projects (approximately 35,000), along with their associated organizations and publications, from the CORDIS website into the database.
    In addition, the function extracts relevant skills from these projects and stores them in the database.
    It processes only projects that are not already present in the database to avoid waste of resources.

    Execution time may vary depending on the system (with an empty database):
    - On a standard PC, the process takes roughly 40 minutes.
    - On lower-end hardware, it may take up to 2 hours.
    - With CUDA acceleration (Nvidia RTX 3060Ti), the process completes in approximately 5 minutes.
    """

    logger.info("Starting the download and insertion of H2020 resources from CORDIS.")
    # _download_h2020_resources()
    insert_cordis_projects(SOURCE)
    insert_cordis_organizations(SOURCE)
    insert_cordis_project_org_relationships(SOURCE)
    insert_cordis_publications(SOURCE)
    _remove_h2020_resources()
