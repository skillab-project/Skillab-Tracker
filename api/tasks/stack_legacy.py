from typing import Dict, Union, List, Tuple, Set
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


def _insert_profiles(profiles: List[Profile], existing_profiles: Set[Tuple]):
    """
    This function inserts the profiles and their skills to the database.

    Args:
        profiles (List[Profile]): The profiles to insert.
        existing_profiles (Set[Tuple]): The existing profiles in the database.
    """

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

    logger.info(f"Inserted {len(profiles)} new profiles and their skills.")

    profiles.clear()
    existing_profiles.update([(p.source, p.source_id) for p in inserted_profiles])


class StackAPIWrapper(StackAPI):
    """
    This is a wrapper of the StackAPI class that in case of quota limit being reached,
    inserts the profiles to the database and exits.
    """

    def __init__(self, profiles, existing_profiles, *args, **kwargs):
        self.profiles = profiles
        self.existing_profiles = existing_profiles
        super().__init__(*args, **kwargs)

    def fetch(self, *args, **kwargs):
        res = super().fetch(*args, **kwargs)

        if res["quota_remaining"] == 0:
            logger.info(
                f"Inserting {len(self.profiles)} new profiles and their skills and exiting due to rate limit."
            )

            DATA = _load_data()
            _insert_profiles(self.profiles, self.existing_profiles)

            KeyValue.objects.filter(key="stack_current_page").update(
                value=DATA["current_page"] + DATA["pages_per_call"]
            )

            exit()

        return res


def get_profiles():
    """
    Rate limit notes:
    The limit is 30 requests/sec and 10k requests/day. The library will handle the rate limiting.
    Maximum page number equals to 25 for anonymous users, so we authenticate using key.

    Each call of this routine gets (default:100 pages) of profiles for each site in the stack.json file (currently 14), makes 1400 calls in total.
    Each page has 100 profiles, so we get 140k profiles per routine call, most of them are dropped because of location.
    For each non dropped profile we get their top 100 tags by doing an additional call.

    With a really rough estimation that 95% of the profiles are dropped:
        * We get around 7k profiles per routine call.
        * We make around 8k requests per routine call. We can risk and call this twice a day, worst case scenario the script will handle the rate limiting gracefully.

    **In any case, with this method we won't get more than 10k profiles per day.**

    The number of received pages is stored to the database so we can continue where we left off the next time.

    ## Performance notes
    * Most of the time is spent on the networking, although on my computer running on CPU it takes around 6m for 1000 profiles. This depends a lot on the network speed.
    """

    BATCH_SIZE = 1000
    DATA = _load_data()

    # A string defining the fields of users we are interested in, generated in stack exchange docs
    USER_FILTER = "!BTeB3SpwRBAFVn(azP__UHTyNU1PPQ"
    TAG_FILTER = "!T.BkwD1MdX1SlETSvh"

    # It's really important to not change the reference of the profiles list or existing_profiles set,
    # because the wrapper uses it for graceful exit upon rate limit.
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

    sites = [
        StackAPIWrapper(profiles, existing_profiles, site, max_pages=1, key=DATA["key"])
        for site in DATA["interesting_stacks"]
    ]

    for page, site in itertools.product(pages, sites):
        res = site.fetch("users", page=page, filter=USER_FILTER)

        if not "items" in res:
            logger.info(f"Page {page} is empty for {site._name}.")
            continue

        for p in res["items"]:
            if (
                # Shouldn't be in the database already
                (f"STACK-{site._name}", p["user_id"]) not in existing_profiles
                # Must be in EU
                and "location" in p
                and re.match(DATA["location_regex"], p["location"], re.IGNORECASE)
            ):

                tags = site.fetch(
                    "users/{ids}/tags",
                    ids=[p["user_id"]],
                    filter=TAG_FILTER,
                    max_pages=1,
                )

                profiles.append(
                    Profile(
                        full_name=p["display_name"],
                        location=p["location"],
                        content=(
                            (p["about_me"] if "about_me" in p else "")
                            + "\n\nTags: "
                            + ";".join([tag["name"] for tag in tags["items"]])
                        ),
                        url=p["link"],
                        source=f"STACK-{site._name}",
                        source_id=p["user_id"],
                    )
                )

        if len(profiles) >= BATCH_SIZE or (page == pages[-1] and site == sites[-1]):
            _insert_profiles(profiles, existing_profiles)

    KeyValue.objects.filter(key="stack_current_page").update(
        value=DATA["current_page"] + DATA["pages_per_call"]
    )
