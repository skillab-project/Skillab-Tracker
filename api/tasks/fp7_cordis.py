import logging
import shutil
import os

from api.tasks._helpers import (
    download_file,
    decompress_file,
)
from api.tasks._cordis import (
    insert_cordis_projects,
    insert_cordis_organizations,
    insert_cordis_project_org_relationships,
    insert_cordis_publications,
)


SOURCE = "cordis-fp7"
logger = logging.getLogger(__name__)


def _download_fp7_resources():
    """
    This function downloads the FP7 projects, organizations and publications from the CORDIS website.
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

    download_file("https://cordis.europa.eu/data/FP7PC_DM_PROJ_PUBLICATIONS.csv")


def _remove_fp7_resources():
    """
    This function removes the FP7 resources that were downloaded and the generated files.
    """

    os.remove("project_organization.csv")
    shutil.rmtree("cordis-fp7projects-csv")
    os.remove(f"{SOURCE}_publications.csv")
    os.remove("FP7PC_DM_PROJ_PUBLICATIONS.csv")


def get_fp7_data():
    """
    Downloads and inserts FP7 projects (approximately 20,000), along with their associated organizations and publications, from the CORDIS website into the database.
    In addition, the function extracts relevant skills from these projects and stores them in the database.
    It processes only projects that are not already present in the database to avoid waste of resources.

    Execution time may vary depending on the system (with an empty database):
    - On a standard PC, the process takes roughly 20 minutes.
    - On lower-end hardware, it may take up to an hour.
    - With CUDA acceleration (Nvidia RTX 3060Ti), the process completes in approximately 3 minutes.
    """

    logger.info("Starting FP7 data extraction and insertion process.")
    _download_fp7_resources()
    insert_cordis_projects(SOURCE)
    insert_cordis_organizations(SOURCE)
    insert_cordis_project_org_relationships(SOURCE)
    insert_cordis_publications(SOURCE)
    _remove_fp7_resources()
