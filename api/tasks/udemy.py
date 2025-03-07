from typing import Tuple, List, Dict, Union
import logging
import time
import json
import re

from pyudemy import UdemyAffiliate
from django.conf import settings

from api.management.commands.initdb import BATCH_SIZE as GENERAL_BATCH_SIZE
from api.tasks._helpers import DatabaseDict, get_skills_from_iterable
from api.models import Course, CourseSkill


SOURCE = "udemy"
logger = logging.getLogger(__name__)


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


def _get_courses(udemy: UdemyAffiliate, **kwargs) -> Tuple[bool, List[Dict]]:
    """
    This function gets the courses from the Udemy API

    Args:
        udemy (UdemyAffiliate): The Udemy API object
        **kwargs: Additional arguments to pass to the API.
    Returns:
        Tuple[bool, List[Dict]]: A tuple with a boolean indicating if there are more pages and a DataFrame with the courses.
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
        return False, []

    return True, [
        {k: v for k, v in course.items() if k in cols} for course in courses["results"]
    ]


def _insert_courses(courses: List[Dict]) -> List[Course]:
    """
    This function processes the courses and inserts them into the database.

    Args:
        courses (List[Dict]): The courses to insert.

    Returns (List[Course]): The inserted courses.
    """

    def find(pattern: str, string: str) -> Union[str, None]:
        m = re.search(pattern, string)
        return m.group(0) if m else None

    def zero_float(x: Union[str, None]) -> float:
        return float(x) if x else 0.0

    return Course.objects.bulk_create(
        [
            Course(
                title=c["title"],
                description=re.sub(r"<.*?>", " ", c["description"]),
                last_updated=find(r"\d{4}-\d{2}-\d{2}", c["created"]),
                # Convert rating to 10 scale
                rating=c["avg_rating"] * 2 if c["avg_rating"] is not None else None,
                price=zero_float(find(r"\d+\.\d+", c["price"])),
                url=c["url"],
                source=SOURCE,
                source_id=c["id"],
            )
            for c in courses
        ]
    )


def _insert_skills(courses: List[Course]) -> None:
    skills = get_skills_from_iterable(courses, ["title", "description"])
    CourseSkill.objects.bulk_create(
        [
            CourseSkill(course_id=course.id, skill_id=skill_id)
            for i, course in enumerate(courses)
            for skill_id in skills[i]
        ]
    )


# def get_new_courses():
#     """
#     This function gets the latest 10k courses from Udemy and inserts them into the database.
#     Courses ordering is broken in the Udemy API, so this routine won't work. A request has been made to fix it.
#     (Not much hope because affiliation API isn't as popular as business API)
#     """

#     udemy = _setup_udemy()
#     logger.info("Started udemy get new courses")

#     courses = pd.DataFrame()
#     for i in range(1, 101):
#         _, c = _get_courses(udemy, ordering="newest", page=i)
#         courses = pd.concat([courses, c], ignore_index=True)

#     # print(pd.to_datetime(courses["created"]).mean())
#     _insert_courses(_process_courses(courses))
#     logger.info(f"Added latest {courses.shape[0]} courses")


def get_almost_all_courses():
    """
    This function gets at most the 10k courses per subcategory from Udemy and inserts them into the database.
    It's estimated that in this way it gets around ~100k courses of 210k total in Udemy.
    The API has a 100 calls per minute limit, so it'll take some time.

    ## Performance notes
    When the db is empty, it takes around 2m to fetch 1k courses and extract their skills running on CPU.
    So the 210k courses will take around 7h.
    """

    logger.info("Started udemy get almost all courses")

    def insert_into_batch(
        batch: List[Dict], courses: List[Dict], existing_courses_ids: List[str]
    ):
        # There might be duplicates in the fetched courses
        courses = {str(c["id"]): c for c in courses}

        # Get the new courses
        new_courses_ids = set(courses.keys() - existing_courses_ids)

        # Insert the new courses into the batch
        for course_id in new_courses_ids:
            batch.append(courses[course_id])

        # Update the existing courses ids
        existing_courses_ids.update(new_courses_ids)

    BATCH_SIZE = DatabaseDict().get("UDEMY_BATCH_SIZE", GENERAL_BATCH_SIZE)
    udemy = _setup_udemy()

    existing_courses_ids = set(
        Course.objects.filter(source=SOURCE).values_list("source_id", flat=True)
    )
    batch = []

    for subcategory in udemy.subcategories:
        has_next, courses = _get_courses(udemy, subcategory=subcategory)
        insert_into_batch(batch, courses, existing_courses_ids)

        page = 2  # first page already fetched
        while has_next:
            try:
                has_next, courses = _get_courses(
                    udemy, subcategory=subcategory, page=page
                )
                insert_into_batch(batch, courses, existing_courses_ids)
                page += 1

                if len(batch) >= BATCH_SIZE or (
                    not has_next and subcategory == udemy.subcategories[-1]
                ):
                    inserted_courses = _insert_courses(batch)
                    _insert_skills(inserted_courses)

                    logger.info(
                        f"Successfully inserted {len(inserted_courses)} new courses and their skills."
                    )

                    batch = []
            except Exception as e:
                logger.error(
                    f"Error fetching courses from Udemy on page {page}: {e}",
                    exc_info=True,
                )
                batch = []
                # Wait 5 minutes before retrying in case of network error
                time.sleep(60 * 5)
