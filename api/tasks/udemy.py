from typing import Tuple
import logging
import json

import pandas as pd
from pyudemy import UdemyAffiliate
from django.conf import settings

from api.models import Course


logger = logging.getLogger("debug")


def _setup_udemy() -> UdemyAffiliate:
    """
    This function sets up the Udemy API object

    Raises:
        ValueError: If UDEMY_ID or UDEMY_SECRET are not set in the environment

    Returns:
        UdemyAffiliate: The Udemy API object
    """

    with open("api/tasks/data/udemy.json", "r") as f:
        subcategories = json.load(f)["subcategory"]

    UDEMY_ID = settings.CONFIG.get("UDEMY_ID")
    UDEMY_SECRET = settings.CONFIG.get("UDEMY_SECRET")
    if not UDEMY_ID or not UDEMY_SECRET:
        raise ValueError("UDEMY_ID and UDEMY_SECRET must be set in the environment")

    udemy = UdemyAffiliate(UDEMY_ID, UDEMY_SECRET)
    udemy.subcategories = subcategories
    return udemy


def _get_courses(udemy: UdemyAffiliate, **kwargs) -> Tuple[bool, pd.DataFrame]:
    """
    This function gets the courses from the Udemy API

    Args:
        udemy (UdemyAffiliate): The Udemy API object
        **kwargs: Additional arguments to pass to the API.
    Returns:
        Tuple[bool, pd.DataFrame]: A tuple with a boolean indicating if there are more pages and a DataFrame with the courses.
    """

    cols = ["id", "url", "title", "description", "price", "avg_rating", "created"]
    courses = udemy.courses(
        **kwargs,
        page_size=100,
        language="en",
        fields=[
            {
                "Object": "course",
                "Setting": "@min",
                "Additions": cols,
                "Minus": [],
            }
        ],
    )

    if len(courses) == 1:  # Only "detail" key explaining no more courses
        return False, pd.DataFrame()

    return True, pd.DataFrame(
        [
            {k: v for k, v in course.items() if k in cols}
            for course in courses["results"]
        ]
    )


def _process_courses(courses: pd.DataFrame) -> pd.DataFrame:
    """
    This function processes the courses DataFrame to make it ready to be inserted into the database.

    Args:
        courses (pd.DataFrame): The courses DataFrame to process.

    Returns:
        pd.DataFrame: The processed courses DataFrame.
    """

    courses["avg_rating"] *= 2  # convert to 10 scale
    courses["price"] = courses["price"].str.extract(r"(\d+\.\d+)").fillna(0)
    courses["description"] = courses["description"].str.replace(
        r"<.*?>", "", regex=True
    )
    courses["created"] = courses["created"].str.extract(r"(\d{4}-\d{2}-\d{2})")
    return courses


def _insert_courses(courses: pd.DataFrame):
    """
    This function inserts the courses into the database.

    Args:
        courses (pd.DataFrame): The courses DataFrame to insert.
    """

    Course.objects.bulk_create(
        [
            Course(
                title=row["title"],
                description=row["description"],
                creation_date=row["created"],
                rating=row["avg_rating"],
                price=row["price"],
                url=row["url"],
                source="udemy",
                source_id=row["id"],
            )
            for _, row in courses.iterrows()
        ],
        ignore_conflicts=True,
    )


def get_new_courses():
    """
    This function gets the latest 10k courses from Udemy and inserts them into the database.
    Courses ordering is broken in the Udemy API, so this routine won't work. A request has been made to fix it.
    (Not much hope because affiliation API isn't as popular as business API)
    """

    udemy = _setup_udemy()
    logger.debug("Started udemy get new courses")

    courses = pd.DataFrame()
    for i in range(1, 101):
        _, c = _get_courses(udemy, ordering="newest", page=i)
        courses = pd.concat([courses, c], ignore_index=True)

    # print(pd.to_datetime(courses["created"]).mean())
    _insert_courses(_process_courses(courses))
    logger.debug(f"Added latest {courses.shape[0]} courses")


def get_almost_all_courses():
    """
    This function gets at most the 10k courses per subcategory from Udemy and inserts them into the database.
    It's estimated that in this way it gets around ~100k courses of 210k total in Udemy.
    The API has a 100 calls per minute limit, so it'll take some time. Could take up to 2 hours.
    For example I ran it for ~8 minutes and got ~8k courses.
    """

    udemy = _setup_udemy()
    logger.debug("Started udemy get almost all courses")

    for subcategory in udemy.subcategories:
        subcategory_courses = pd.DataFrame()
        has_next, courses = _get_courses(udemy, subcategory=subcategory)
        subcategory_courses = pd.concat(
            [subcategory_courses, courses], ignore_index=True
        )

        page = 2  # first page already fetched
        while has_next:
            has_next, courses = _get_courses(udemy, subcategory=subcategory, page=page)
            subcategory_courses = pd.concat(
                [subcategory_courses, courses], ignore_index=True
            )
            page += 1

        _insert_courses(_process_courses(subcategory_courses))
        logger.debug(f"Added {subcategory_courses.shape[0]} courses from {subcategory}")
