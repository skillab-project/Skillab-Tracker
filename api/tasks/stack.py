from typing import Dict, Union, List
import logging
import json

from stackapi import StackAPI
from django.conf import settings
import pandas as pd

from api.models import Profile, KeyValue


logger = logging.getLogger("debug")


def _load_data() -> Dict[str, Union[str, List[str]]]:
    """
    This function loads the data from the stack.json and the environment.

    Raises:
        ValueError: If STACK_KEY is not set in the environment

    Returns:
        Dict[str, Union[str, List[str]]]: The data loaded from the stack.json and the environment.
    """

    data = {}
    with open("api/tasks/data/stack.json", "r") as f:
        data = json.load(f)

    data["current_page"] = int(
        KeyValue.objects.get_or_create(key="stack_current_page", defaults={"value": 0})[
            0
        ].value
    )

    data["pages_per_call"] = int(
        KeyValue.objects.get_or_create(
            key="stack_pages_per_call", defaults={"value": 10}
        )[0].value
    )

    data["key"] = settings.CONFIG.get("STACK_KEY", None)

    if not data["key"]:
        raise ValueError("STACK_KEY must be set in the environment")

    return data


def _process_profiles(profiles: pd.DataFrame, locations: List[str]) -> pd.DataFrame:
    """
    This function processes the profiles DataFrame.

    Args:
        profiles (pd.DataFrame): The profiles to process.
        locations (List[str]): The locations to filter by.

    Returns:
        pd.DataFrame: The processed profiles.
    """

    profiles = profiles.dropna(subset=["location", "about_me"])
    profiles = profiles[
        profiles["location"].str.contains("|".join(locations), regex=True)
    ]

    profiles["about_me"] = profiles["about_me"].str.replace(r"<.*?>", "", regex=True)

    return profiles


def _insert_profiles(profiles: pd.DataFrame):
    """
    This function inserts the profiles into the database.

    Args:
        profiles (pd.DataFrame): The profiles to insert.
    """

    Profile.objects.bulk_create(
        [
            Profile(
                full_name=row["display_name"],
                location=row["location"],
                content=row["about_me"],
                url=row["link"],
                source=row["source"],
                source_id=row["user_id"],
            )
            for _, row in profiles.iterrows()
        ],
        ignore_conflicts=True,
    )


def get_profiles():
    """
    Rate limit notes:
    The limit is 30 requests/sec and 10k requests/day. The library will handle the rate limiting.
    Maximum page number equals to 25 for anonymous users, so we authenticate using key.

    Each call of this routine gets (default:10 pages) of profiles for each site in the stack.json file (currently 14), makes 140 calls in total.
    Each page has 100 profiles, so we get 14000 profiles per routine call, most of them are dropped because of location or empty about me.

    The number of received pages is stored to the database so we can continue in the next call from the last page.

    Filters are created in stack exchange docs.
    """

    DATA = _load_data()
    USER_FILTER = "!BTeB3SpwRBAFVn(ahAsq(qksUl4Q7I"

    sites = [
        StackAPI(site, max_pages=1, key=DATA["key"])
        for site in DATA["interesting_stacks"]
    ]

    profiles = pd.DataFrame()
    for page in range(
        DATA["current_page"] + 1, DATA["current_page"] + DATA["pages_per_call"] + 1
    ):
        for site in sites:
            res = site.fetch("users", page=page, filter=USER_FILTER)

            if not "items" in res:
                logger.info(f"Page {page} is empty")
                exit()

            profs = pd.DataFrame(res["items"])
            profs["source"] = f"stack: {site._name}"

            profiles = pd.concat([profiles, profs], ignore_index=True)

        logger.info(f"Page {page} is processed")

    KeyValue.objects.filter(key="stack_current_page").update(
        value=DATA["current_page"] + DATA["pages_per_call"]
    )

    _insert_profiles(_process_profiles(profiles, DATA["eu_countries"]))
