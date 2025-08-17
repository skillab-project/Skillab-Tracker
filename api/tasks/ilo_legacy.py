"""
From now on, ILO is protected by CloudFlare, this mean we can't scrape their website anymore easily.
So this script is marked as 'legacy'.
Tried to pass bot detection via selenium, it still won't work.
"""

from typing import Tuple, Dict, List
from datetime import datetime, date
import logging
import re

from bs4 import BeautifulSoup, NavigableString
import requests

from api.models import LawPublication, LawPublicationSkill
from api.tasks._helpers import DatabaseDict, get_skills_from_iterable


SOURCE = "ILO"
ARBITRARY_OLD = "01/01/1500"
logger = logging.getLogger(__name__)


def _get_region_code_map() -> Dict[str, str]:
    """
    This function returns a dictionary mapping region names to region codes.

    Returns:
        Dict[str, str]: A dictionary mapping region names to region codes.
    """

    res = requests.get("https://www.ilo.org/search?search_api_fulltext=skill")
    soup = BeautifulSoup(res.text, "html.parser")
    return {
        re.sub(r"\(\d+\)|\s+", "", region.text): region.get(
            "data-drupal-facet-item-value"
        )
        for region in soup.select("ul[data-drupal-facet-id='ilo_regions_countries'] a")
    }


def _get_publication_links(
    keyword: str, min_date: str, region_code: str, page: int = 1
) -> Tuple[bool, List[str]]:
    """
    This function returns a list of publication links from the ILO website.

    Args:
        keyword (str): The keyword to search for.
        min_date (str): The minimum date to search for.
        region_code (str): The region code to search for.
        page (int, optional): The page to fetch. Defaults to 1.

    Returns:
        Tuple[bool, List[str]]: A tuple containing a boolean indicating if there are more pages and a list of publication links.
    """

    res = requests.get(
        "".join(
            [
                f"https://www.ilo.org/search?",
                f"search_api_fulltext={keyword}",
                f"&sort_by=ilo_date",
                f"&f[0]=ilo_content_and_document_type:Publication",
                f"&f[1]=language:en",
                f"&f[2]=regions_countries:{region_code}",
                f"&f[3]=ilo_date_facets:(min:{datetime.strptime(min_date, '%d/%m/%Y').timestamp()},max:)",
                f"&page={page-1}",  # ILO uses 0-based indexing
            ]
        )
    )

    soup = BeautifulSoup(res.text, "html.parser")

    pagination_element = soup.find("p", class_="ilo--pagination--page")
    if pagination_element is None:
        current_page = 1
        max_page = 1
    else:
        current_page, max_page = [
            int(v) for v in re.findall(r"\d+", pagination_element.text)
        ]

    return current_page < max_page, [
        f"https://www.ilo.org{a.get('href')}"
        for a in soup.find_all("a", class_="ilo--card--link")
    ]


def _get_publication(url: str) -> Dict[str, str]:
    """
    This function returns a dictionary containing the publication details.

    Args:
        url (str): The URL of the publication.

    Returns:
        Dict[str]: A dictionary containing the publication details.
    """

    res = requests.get(url)
    soup = BeautifulSoup(res.text, "html.parser")

    return {
        # For some reason the title contains the social media
        "title": re.sub(
            r"\s+",
            " ",
            soup.find("h1", class_="ilo--hero-card--title")
            .text.replace("Facebook", "")
            .replace("Twitter", "")
            .replace("Linkedin", ""),
        ),
        "authors": (
            ", ".join([t.text for t in tags]).replace("\n", "").replace("\t", "")
            if (
                tags := soup.find_all(
                    "li",
                    id=lambda v: v and v.startswith("author"),
                )
            )
            else None
        ),
        "publication_date": datetime.strptime(
            soup.find("p", class_="ilo--card__type__data--content-copy").text,
            "%d %B %Y",
        ).strftime("%Y-%m-%d"),
        # Combine intro and content into one
        "summary": (
            t.text if (t := soup.find("p", class_="ilo--hero-card--intro")) else ""
        )
        + (t.text if (t := soup.find("div", class_="ilo--richtext")) else ""),
        "url": url,
        "isbn": (
            re.findall(r"\d+", t.text)[0]
            if (
                t := soup.find(
                    "li",
                    id=lambda v: v and v.startswith("reference"),
                    text=lambda v: "ISBN"
                    in (v if isinstance(v, NavigableString) else v.text),
                )
            )
            else None
        ),
        "source": SOURCE,
        "source_id": url.replace("https://www.ilo.org/publications/", ""),
    }


def get_publications():
    """
    This function finds all the publications regarding "skill" in EU that became available
    since the last time the function was called (initially all publications) and inserts them into the database.

    Takes around 10m to fetch all publications regarding "skill" in EU (around 250 - some duplicates among regions), depends on the server's mood.
    """

    logger.info("Fetching new publications from ILO.")

    code_map = _get_region_code_map()
    with open("api/tasks/data/ilo_regions.json") as f:
        region_codes = [code_map[region] for region in eval(f.read())]

    database_dict = DatabaseDict()
    last_time_called = database_dict.get("ILO_LAST_TIME", ARBITRARY_OLD)

    publications = []
    existing_publication_urls = set(
        LawPublication.objects.filter(source=SOURCE).values_list("url", flat=True)
    )

    for region_code in region_codes:
        has_next = True
        page = 1

        while has_next:
            has_next, links = _get_publication_links(
                "skill", last_time_called, region_code, page=page
            )

            new_publications = [
                _get_publication(link)
                for link in links
                if link not in existing_publication_urls
            ]

            publications += new_publications
            existing_publication_urls.update([p["url"] for p in new_publications])
            page += 1

    skills = get_skills_from_iterable(publications, ["title", "summary"])

    new_publication_ids = [
        p.id
        for p in LawPublication.objects.bulk_create(
            [LawPublication(**publication) for publication in publications],
        )
    ]

    LawPublicationSkill.objects.bulk_create(
        [
            LawPublicationSkill(
                law_publication_id=law_publication_id, skill_id=skill_id
            )
            for i, law_publication_id in enumerate(new_publication_ids)
            for skill_id in skills[i]
        ]
    )

    logger.info(f"Inserted {len(publications)} new publications and their skills.")

    database_dict["ILO_LAST_TIME"] = date.today().strftime("%d/%m/%Y")
