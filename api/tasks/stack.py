from typing import Dict, Union, List
import itertools
import logging
import json
import re

from stackapi import StackAPI
from django.conf import settings

from api.tasks._helpers import get_skills_from_iterable
from api.models import Profile, ProfileSkill, KeyValue


logger = logging.getLogger(__name__)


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

    data["location_regex"] = "|".join(data["eu_countries"])

    data["current_page"] = int(
        KeyValue.objects.get_or_create(key="stack_current_page", defaults={"value": 0})[
            0
        ].value
    )

    data["pages_per_call"] = int(
        KeyValue.objects.get_or_create(
            key="stack_pages_per_call", defaults={"value": 100}
        )[0].value
    )

    data["key"] = settings.CONFIG.get("STACK_KEY", None)

    if not data["key"]:
        raise ValueError("STACK_KEY must be set in the environment")

    return data


def get_profiles():
    """
    Rate limit notes:
    The limit is 30 requests/sec and 10k requests/day. The library will handle the rate limiting.
    Maximum page number equals to 25 for anonymous users, so we authenticate using key.

    Each call of this routine gets (default:100 pages) of profiles for each site in the stack.json file (currently 14), makes 1400 calls in total.
    Each page has 100 profiles, so we get 140000 profiles per routine call, most of them are dropped because of location or empty about me.

    The number of received pages is stored to the database so we can continue in the next call from the last page.

    ## Performance notes
    * On my computer running on CPU, it takes around 2 minutes to get 1000 profiles and their skills. Of course running on cuda will be faster.
    """

    BATCH_SIZE = 1000
    DATA = _load_data()

    # A string defining the fields of users we are interested in, generated in stack exchange docs
    USER_FILTER = "!BTeB3SpwRBAFVn(ahAsq(qksUl4Q7I"

    sites = [
        StackAPI(site, max_pages=1, key=DATA["key"])
        for site in DATA["interesting_stacks"]
    ]

    existing_profiles = set(
        Profile.objects.filter(source__startswith="STACK-").values_list(
            "source", "source_id"
        )
    )

    profiles = []
    pages = list(
        range(
            DATA["current_page"] + 1, DATA["current_page"] + DATA["pages_per_call"] + 1
        )
    )

    loops = list(itertools.product(pages, sites))
    for i, (page, site) in enumerate(loops):
        res = site.fetch("users", page=page, filter=USER_FILTER)

        if not "items" in res:
            logger.info(f"Page {page} is empty for {site._name}.")
            continue

        profiles += [
            Profile(
                full_name=p["display_name"],
                location=p["location"],
                content=p["about_me"],
                url=p["link"],
                source=f"STACK-{site._name}",
                source_id=p["user_id"],
            )
            for p in res["items"]
            if (
                (f"STACK-{site._name}", p["user_id"]) not in existing_profiles
                and "location" in p
                and "about_me" in p
                and p["location"]
                and p["about_me"]
                and re.match(DATA["location_regex"], p["location"], re.IGNORECASE)
            )
        ]

        if len(profiles) >= BATCH_SIZE or (page == pages[-1] and site == sites[-1]):
            # Insert Profiles
            inserted_profiles = Profile.objects.bulk_create(profiles)

            # Insert their skills
            skills = get_skills_from_iterable(profiles, ["content"])
            ProfileSkill.objects.bulk_create(
                [
                    ProfileSkill(profile_id=profile.id, skill_id=skill_id)
                    for i, profile in enumerate(profiles)
                    for skill_id in skills[i]
                ]
            )

            logger.info(
                f"Inserted {len(profiles)} new profiles and their skills. Iteration {i} from {len(loops)}."
            )

            profiles = []
            existing_profiles.update([p.source_id for p in inserted_profiles])

    KeyValue.objects.filter(key="stack_current_page").update(
        value=DATA["current_page"] + DATA["pages_per_call"]
    )
