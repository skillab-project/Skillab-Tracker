from typing import Tuple, List, Dict
from datetime import date
import logging

from django.conf import settings
import bs4 as bs
import requests

from api.models import KeyValue, LawPolicy


SOURCE = "eur_lex"

with open("api/tasks/data/eur_lex_envelope.xml", "r") as f:
    QUERY_EUR_LEX_BODY = f.read()

logger = logging.getLogger("debug")


def query_eur_lex(
    keyword: str = "skill",
    page: int = 1,
    language: str = "en",
    from_date: str = "01/01/1500",
) -> Tuple[bool, List[Dict]]:
    """
    Query the EUR-LEX API for a specific keyword and return the results.

    Args:
        keyword (str, optional): The keyword to filter for. Defaults to "skill".
        page (int, optional): The page to get. Defaults to 1.
        language (str, optional): The language of the document. Defaults to "en".
        from_date (str, optional): The minimum date of the document. Defaults to "01/01/1500".

    Raises:
        ValueError: If the EUR_LEX_USERNAME and EUR_LEX_PASSWORD are not set in the configuration file.

    Returns:
        Tuple[bool, List[Dict]]: If there are more pages and the results.
    """
    
    try:
        username = settings.CONFIG["EUR_LEX_USERNAME"]
        password = settings.CONFIG["EUR_LEX_PASSWORD"]
    except KeyError:
        raise ValueError(
            "EUR_LEX_USERNAME and EUR_LEX_PASSWORD must be set in the configuration file."
        )

    body = QUERY_EUR_LEX_BODY.format(
        username=username,
        password=password,
        keyword=keyword,
        page=page,
        lang=language,
        from_date=from_date,
        page_size=100,
    )

    response = requests.post(
        "https://eur-lex.europa.eu/EURLexWebService",
        headers={
            "Content-Type": "application/soap+xml; charset=utf-8",
            "SOAPAction": "https://eur-lex.europa.eu/EURLexWebService/doQuery",
        },
        data=body,
    )

    soup = bs.BeautifulSoup(response.text, "xml")
    results = []

    # Can also fetch the full-text if needed from url,
    # although would need many requests to get and and many resources to process
    for result in soup.find_all("result"):
        results.append(
            {
                "title": result.find("EXPRESSION_TITLE").text,
                "url": d.text if (d := result.find("document_link")) else None,
                "type": result.select(
                    "NOTICE > WORK > WORK_HAS_RESOURCE-TYPE > PREFLABEL"
                )[0].text,
                "publication_date": result.select(
                    "NOTICE > WORK > WORK_DATE_DOCUMENT > VALUE"
                )[0].text,
                "authors": ", ".join(
                    [
                        author.text
                        for author in result.select(
                            "NOTICE > WORK > WORK_CREATED_BY_AGENT > PREFLABEL"
                        )
                    ]
                ),
                "page_count": (
                    int(r[0].text)
                    if (
                        (
                            r := result.select(
                                "NOTICE > MANIFESTATION > MANIFESTATION_OFFICIAL-JOURNAL_PART_PAGES_TOTAL > VALUE"
                            )
                        )
                        and r[0].text
                    )
                    else None
                ),
                "source": SOURCE,
                "source_id": result.find("reference")
                .text.replace("eng_cellar:", "")
                .replace("_en", ""),
            }
        )

    total_hists = int(soup.find("totalhits").text)
    has_next = (total_hists / 100) > page
    return has_next, results


def get_eur_lex_data():
    last_time_called = KeyValue.objects.get_or_create(
        key="eur_lex_last_time", defaults={"value": "01/01/1500"}
    )[0].value

    has_next = True
    page = 1

    while has_next:
        has_next, results = query_eur_lex(page=page, from_date=last_time_called)
        LawPolicy.objects.bulk_create(
            [LawPolicy(**law) for law in results], ignore_conflicts=True
        )

        logger.debug(f"Inserted {page} containing {len(results)} results.")
        page += 1

        if page == 10:
            break

    KeyValue.objects.update(
        key="eur_lex_last_time", value=date.today().strftime("%d/%m/%Y")
    )
