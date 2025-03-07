from typing import Tuple, List, Dict, Union
from datetime import date
import logging
import time

from django.conf import settings
import bs4 as bs
import requests

from api.management.commands.initdb import BATCH_SIZE as GENERAL_BATCH_SIZE
from api.models import LawPolicy, LawPolicySkill
from api.tasks._helpers import DatabaseDict, get_skills_from_iterable, url_to_text


SOURCE = "eur_lex"
ARBITRARY_OLD = "01/01/1500"

with open("api/tasks/data/eur_lex_envelope.xml", "r") as f:
    QUERY_EUR_LEX_BODY = f.read()

logger = logging.getLogger(__name__)


def query_eur_lex(
    keyword: str = "skill",
    page: int = 1,
    language: str = "en",
    from_date: str = ARBITRARY_OLD,
) -> Tuple[bool, List[Dict]]:
    """
    Query the EUR-LEX API for a specific keyword and return the results.

    Args:
        keyword (str, optional): The keyword to filter for. Defaults to "skill".
        page (int, optional): The page to get. Defaults to 1.
        language (str, optional): The language of the document. Defaults to "en".
        from_date (str, optional): The minimum date of the document. Defaults to ARBITRARY_OLD.

    Raises:
        ValueError: If the EUR_LEX_USERNAME and EUR_LEX_PASSWORD are not set in the configuration file.

    Returns:
        Tuple[bool, List[Dict]]: If there are more pages and the results.
    """

    def safe_select_first(res: bs.element.Tag, q: str) -> Union[str, None]:
        f = res.select(q)
        return f[0].text if f and f[0] and f[0].text else None

    def int_or_none(s: Union[str, None]) -> Union[int, None]:
        return int(s) if s else None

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

    for result in soup.find_all("result"):
        urls = result.find_all("document_link", {"type": ["pdf", "html"]})
        url = urls[0].text if urls else None
        summary = url_to_text(url)

        results.append(
            {
                "title": result.find("EXPRESSION_TITLE").text,
                "summary": summary,
                "url": url,
                "type": safe_select_first(
                    result, "NOTICE > WORK > WORK_HAS_RESOURCE-TYPE > PREFLABEL"
                ),
                "publication_date": safe_select_first(
                    result, "NOTICE > WORK > WORK_DATE_DOCUMENT > VALUE"
                ),
                "authors": ", ".join(
                    [
                        author.text
                        for author in result.select(
                            "NOTICE > WORK > WORK_CREATED_BY_AGENT > PREFLABEL"
                        )
                    ]
                ),
                "page_count": (
                    int_or_none(
                        safe_select_first(
                            result,
                            "NOTICE > MANIFESTATION > MANIFESTATION_OFFICIAL-JOURNAL_PART_PAGES_TOTAL > VALUE",
                        )
                    )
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
    """
    ## API limitations
    The endpoint this function uses has a 10k requests limit per day.
    Although that's still enough to get us all the data we want in a day.
    We want all policies regarding "skill", that's around 30k results in total.
    We get 100 results per page, so we need to make 3000 requests.

    ## Performance notes
    It takes around 3m to insert 100 results. So it would take around 15h to insert all the data.
    Most time is I/O bound currently.
    """

    logger.info("Starting to get law policies from EUR-LEX.")

    database_dict = DatabaseDict()
    last_time_called = database_dict.get("EUR_LEX_LAST_TIME", ARBITRARY_OLD)

    BATCH_SIZE = database_dict.get("EUR_LEX_BATCH_SIZE", GENERAL_BATCH_SIZE)
    has_next = True
    page = 1
    batch = []
    existing_ids = list(
        LawPolicy.objects.filter(source=SOURCE).values_list("source_id", flat=True)
    )

    while has_next:
        try:
            has_next, results = query_eur_lex(page=page, from_date=last_time_called)
            batch.extend(
                [
                    LawPolicy(**law)
                    for law in results
                    if law["source_id"] not in existing_ids
                ]
            )

            page += 1

            if not has_next or len(batch) >= BATCH_SIZE:
                skills = get_skills_from_iterable(batch, ["title", "summary"])

                inserted_policy_ids = [
                    p.id for p in LawPolicy.objects.bulk_create(batch)
                ]
                LawPolicySkill.objects.bulk_create(
                    [
                        LawPolicySkill(law_policy_id=policy_id, skill_id=skill_id)
                        for i, policy_id in enumerate(inserted_policy_ids)
                        for skill_id in skills[i]
                    ]
                )

                logger.info(
                    f"Inserted batch {page} of new publications containing {len(batch)} results."
                )

                existing_ids.extend([law.source_id for law in batch])
                batch = []

        except Exception as e:
            logger.error(
                f"Error while getting EUR-LEX data: {e}. Continuing with next batch.",
                exc_info=True,
            )
            # Reset the batch incase it was the cause of the error
            batch = []
            # Wait 5 minutes before retrying in case of network error
            time.sleep(5 * 60)

    database_dict["EUR_LEX_LAST_TIME"] = date.today().strftime("%d/%m/%Y")
