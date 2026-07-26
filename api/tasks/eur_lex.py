from typing import Tuple, List, Dict, Union
from datetime import date, datetime, timedelta
import logging
import time
import warnings

from django.conf import settings
import bs4 as bs
import requests

from api.management.commands.initdb import BATCH_SIZE as GENERAL_BATCH_SIZE
from django.db.models import Q

from api.models import LawPolicy, LawPolicySkill
from api.tasks._helpers import DatabaseDict, get_skills_from_iterable, url_to_text


SOURCE = "eur_lex"
ARBITRARY_OLD = "01/01/1500"
DEFAULT_INCREMENTAL_LOOKBACK_DAYS = 90
BASE_EXPERT_QUERY_TEMPLATE = (
    "DTS_SUBDOM = ALL_ALL AND DD >= {from_date} "
    "AND (TI ~ {keyword} OR TE ~ {keyword})"
)
EUROVOC_EXPERT_QUERY_TEMPLATE = "SELECT DC WHERE " + BASE_EXPERT_QUERY_TEMPLATE

with open("api/tasks/data/eur_lex_envelope.xml", "r") as f:
    QUERY_EUR_LEX_BODY = f.read()

logger = logging.getLogger(__name__)


def _parse_response_xml(response_text: str) -> bs.BeautifulSoup:
    try:
        return bs.BeautifulSoup(response_text, "xml")
    except bs.FeatureNotFound:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=bs.XMLParsedAsHTMLWarning)
            return bs.BeautifulSoup(response_text, "html.parser")


def _parse_eur_lex_date(value: str) -> Union[date, None]:
    try:
        return datetime.strptime(str(value), "%d/%m/%Y").date()
    except (TypeError, ValueError):
        return None


def _get_query_from_date(last_time_called: str, lookback_days: int) -> str:
    last_date = _parse_eur_lex_date(last_time_called)
    if last_date is None or str(last_time_called) == ARBITRARY_OLD:
        return ARBITRARY_OLD

    return (last_date - timedelta(days=max(0, lookback_days))).strftime("%d/%m/%Y")


def _normalize_source_id(reference: str) -> str:
    return str(reference).replace("eng_cellar:", "").replace("_en", "")


def _tag_name_matches(tag: bs.element.Tag, name: str) -> bool:
    return bool(tag.name and tag.name.upper() == name.upper())


def _attr_matches(tag: bs.element.Tag, attrs: Dict[str, Union[str, List[str]]]) -> bool:
    for key, expected in attrs.items():
        value = tag.attrs.get(key)
        if value is None:
            value = tag.attrs.get(key.lower())
        if value is None:
            return False

        if isinstance(expected, list):
            if value not in expected:
                return False
        elif value != expected:
            return False

    return True


def _find_all(
    tag: bs.element.Tag,
    name: str,
    attrs: Union[Dict[str, Union[str, List[str]]], None] = None,
) -> List[bs.element.Tag]:
    return tag.find_all(
        lambda child: _tag_name_matches(child, name)
        and (attrs is None or _attr_matches(child, attrs))
    )


def _find_first(
    tag: bs.element.Tag,
    name: str,
    attrs: Union[Dict[str, Union[str, List[str]]], None] = None,
) -> Union[bs.element.Tag, None]:
    matches = _find_all(tag, name, attrs)
    return matches[0] if matches else None


def _select_path(tag: bs.element.Tag, path: str) -> List[bs.element.Tag]:
    nodes = [tag]
    for name in [part.strip() for part in path.split(">")]:
        next_nodes = []
        for node in nodes:
            next_nodes.extend(
                child
                for child in node.find_all(recursive=False)
                if _tag_name_matches(child, name)
            )
        nodes = next_nodes
        if not nodes:
            break
    return nodes


def _select_first_text(tag: bs.element.Tag, path: str) -> Union[str, None]:
    matches = _select_path(tag, path)
    return matches[0].text if matches and matches[0].text else None


def _direct_child_text(tag: bs.element.Tag, name: str) -> Union[str, None]:
    for child in tag.find_all(recursive=False):
        if _tag_name_matches(child, name) and child.text:
            return child.text
    return None


def _extract_eurovoc_descriptors(result: bs.element.Tag) -> List[Dict[str, str]]:
    descriptors = []
    seen = set()

    concepts = result.find_all(
        lambda tag: tag.name
        and tag.name.upper() == "WORK_IS_ABOUT_CONCEPT_EUROVOC_CONCEPT"
    )
    for concept in concepts:
        identifier = _direct_child_text(concept, "IDENTIFIER")
        label = _direct_child_text(concept, "PREFLABEL")

        uri = None
        uri_tag = None
        uri_tag = next(
            (
                child
                for child in concept.find_all(recursive=False)
                if _tag_name_matches(child, "URI")
            ),
            None,
        )
        if uri_tag is not None:
            uri = _direct_child_text(uri_tag, "VALUE")

        if not (identifier or label or uri):
            continue

        key = (identifier, label, uri)
        if key in seen:
            continue
        seen.add(key)

        descriptors.append(
            {
                "identifier": identifier,
                "label": label,
                "uri": uri,
            }
        )

    return descriptors


def _build_expert_query(
    keyword: str, from_date: str, expert_query_template: str
) -> str:
    return expert_query_template.format(keyword=keyword, from_date=from_date)


def _build_eur_lex_body(
    username: str,
    password: str,
    keyword: str,
    page: int,
    language: str,
    from_date: str,
    page_size: int,
    expert_query_template: str = BASE_EXPERT_QUERY_TEMPLATE,
) -> str:
    return QUERY_EUR_LEX_BODY.format(
        username=username,
        password=password,
        expert_query=_build_expert_query(keyword, from_date, expert_query_template),
        page=page,
        lang=language,
        page_size=page_size,
    )


def query_eur_lex_eurovoc_descriptors(
    keyword: str = "skill",
    page: int = 1,
    language: str = "en",
    from_date: str = ARBITRARY_OLD,
    page_size: int = 100,
) -> Dict[str, List[Dict[str, str]]]:
    try:
        username = settings.CONFIG["EUR_LEX_USERNAME"]
        password = settings.CONFIG["EUR_LEX_PASSWORD"]
    except KeyError:
        raise ValueError(
            "EUR_LEX_USERNAME and EUR_LEX_PASSWORD must be set in the configuration file."
        )

    body = _build_eur_lex_body(
        username=username,
        password=password,
        keyword=keyword,
        page=page,
        language=language,
        from_date=from_date,
        page_size=page_size,
        expert_query_template=EUROVOC_EXPERT_QUERY_TEMPLATE,
    )
    response = requests.post(
        "https://eur-lex.europa.eu/EURLexWebService",
        headers={
            "Content-Type": "application/soap+xml; charset=utf-8",
            "SOAPAction": "https://eur-lex.europa.eu/EURLexWebService/doQuery",
        },
        data=body,
        timeout=120,
    )

    soup = _parse_response_xml(response.text)
    descriptors_by_source_id = {}
    for result in _find_all(soup, "result"):
        reference = _find_first(result, "reference")
        if reference is None:
            continue
        descriptors_by_source_id[_normalize_source_id(reference.text)] = (
            _extract_eurovoc_descriptors(result)
        )

    return descriptors_by_source_id


def backfill_eur_lex_eurovoc_descriptors(
    keyword: str = "skill",
    language: str = "en",
    from_date: str = ARBITRARY_OLD,
    start_page: int = 1,
    page_size: int = 100,
    limit_pages: Union[int, None] = None,
    refresh_existing: bool = False,
    sleep_seconds: float = 0,
) -> Dict[str, Union[int, bool]]:
    page = start_page
    pages_seen = 0
    policies_seen = 0
    policies_updated = 0
    policies_with_descriptors = 0

    while True:
        if limit_pages is not None and pages_seen >= limit_pages:
            return {
                "completed": False,
                "last_page": page - 1,
                "pages_seen": pages_seen,
                "policies_seen": policies_seen,
                "policies_updated": policies_updated,
                "policies_with_descriptors": policies_with_descriptors,
            }

        descriptors_by_source_id = query_eur_lex_eurovoc_descriptors(
            keyword=keyword,
            page=page,
            language=language,
            from_date=from_date,
            page_size=page_size,
        )
        if not descriptors_by_source_id:
            break

        source_ids = list(descriptors_by_source_id)
        policies = LawPolicy.objects.filter(source=SOURCE, source_id__in=source_ids)
        if not refresh_existing:
            policies = policies.filter(
                Q(eurovoc_descriptors__isnull=True)
            )

        policies_by_source_id = {policy.source_id: policy for policy in policies}
        to_update = []
        for source_id, descriptors in descriptors_by_source_id.items():
            policy = policies_by_source_id.get(source_id)
            if policy is None:
                continue

            policies_seen += 1
            policy.eurovoc_descriptors = descriptors
            to_update.append(policy)
            if descriptors:
                policies_with_descriptors += 1

        if to_update:
            LawPolicy.objects.bulk_update(
                to_update, ["eurovoc_descriptors"], batch_size=page_size
            )
            policies_updated += len(to_update)

        pages_seen += 1
        logger.info(
            "EUR-Lex EuroVoc backfill progress: page=%s pages_seen=%s "
            "policies_updated=%s policies_with_descriptors=%s",
            page,
            pages_seen,
            policies_updated,
            policies_with_descriptors,
        )
        page += 1

        if sleep_seconds:
            time.sleep(sleep_seconds)

    return {
        "completed": True,
        "last_page": page - 1,
        "pages_seen": pages_seen,
        "policies_seen": policies_seen,
        "policies_updated": policies_updated,
        "policies_with_descriptors": policies_with_descriptors,
    }


def query_eur_lex(
    keyword: str = "skill",
    page: int = 1,
    language: str = "en",
    from_date: str = ARBITRARY_OLD,
    existing_ids: Union[set, None] = None,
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

    def int_or_none(s: Union[str, None]) -> Union[int, None]:
        return int(s) if s else None

    try:
        username = settings.CONFIG["EUR_LEX_USERNAME"]
        password = settings.CONFIG["EUR_LEX_PASSWORD"]
    except KeyError:
        raise ValueError(
            "EUR_LEX_USERNAME and EUR_LEX_PASSWORD must be set in the configuration file."
        )

    page_size = 100
    body = _build_eur_lex_body(
        username=username,
        password=password,
        keyword=keyword,
        page=page,
        language=language,
        from_date=from_date,
        page_size=page_size,
    )

    response = requests.post(
        "https://eur-lex.europa.eu/EURLexWebService",
        headers={
            "Content-Type": "application/soap+xml; charset=utf-8",
            "SOAPAction": "https://eur-lex.europa.eu/EURLexWebService/doQuery",
        },
        data=body,
        timeout=120,
    )

    soup = _parse_response_xml(response.text)
    try:
        eurovoc_by_source_id = query_eur_lex_eurovoc_descriptors(
            keyword=keyword,
            page=page,
            language=language,
            from_date=from_date,
            page_size=page_size,
        )
    except Exception as e:
        logger.warning(
            "Could not retrieve EUR-LEX EuroVoc descriptors for page %s: %s",
            page,
            e,
            exc_info=True,
        )
        eurovoc_by_source_id = {}

    results = []

    for result in _find_all(soup, "result"):
        reference = _find_first(result, "reference")
        if reference is None:
            continue

        source_id = _normalize_source_id(reference.text)
        if existing_ids is not None and source_id in existing_ids:
            continue

        urls = _find_all(result, "document_link", {"type": ["pdf", "html"]})
        url = urls[0].text if urls else None
        summary = url_to_text(url)
        results.append(
            {
                "title": (
                    title.text if (title := _find_first(result, "EXPRESSION_TITLE")) else ""
                ),
                "summary": summary,
                "url": url,
                "type": _select_first_text(
                    result, "NOTICE > WORK > WORK_HAS_RESOURCE-TYPE > PREFLABEL"
                ),
                "publication_date": _select_first_text(
                    result, "NOTICE > WORK > WORK_DATE_DOCUMENT > VALUE"
                ),
                "authors": ", ".join(
                    [
                        author.text
                        for author in _select_path(
                            result,
                            "NOTICE > WORK > WORK_CREATED_BY_AGENT > PREFLABEL"
                        )
                    ]
                ),
                "page_count": (
                    int_or_none(
                        _select_first_text(
                            result,
                            "NOTICE > MANIFESTATION > MANIFESTATION_OFFICIAL-JOURNAL_PART_PAGES_TOTAL > VALUE",
                        )
                    )
                ),
                "source": SOURCE,
                "source_id": source_id,
                "eurovoc_descriptors": eurovoc_by_source_id.get(source_id, []),
            }
        )

    total_hits_tag = _find_first(soup, "totalhits")
    total_hists = int(total_hits_tag.text) if total_hits_tag else len(results)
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
    lookback_days = int(
        database_dict.get(
            "EUR_LEX_LOOKBACK_DAYS", DEFAULT_INCREMENTAL_LOOKBACK_DAYS
        )
    )
    query_from_date = _get_query_from_date(last_time_called, lookback_days)

    BATCH_SIZE = database_dict.get("EUR_LEX_BATCH_SIZE", GENERAL_BATCH_SIZE)
    has_next = True
    page = 1
    batch = []
    existing_ids = set(
        LawPolicy.objects.filter(source=SOURCE).values_list("source_id", flat=True)
    )
    logger.info(
        "Querying EUR-LEX from %s (checkpoint=%s, lookback_days=%s).",
        query_from_date,
        last_time_called,
        lookback_days,
    )

    while has_next:
        try:
            has_next, results = query_eur_lex(
                page=page, from_date=query_from_date, existing_ids=existing_ids
            )
            for law in results:
                if law["source_id"] in existing_ids:
                    continue

                batch.append(LawPolicy(**law))
                existing_ids.add(law["source_id"])

            page += 1

            if batch and (not has_next or len(batch) >= BATCH_SIZE):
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
