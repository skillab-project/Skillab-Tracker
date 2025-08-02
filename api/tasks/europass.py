"""
This is a reverse engineered API for europass courses.
"""

from typing import List
from datetime import datetime
import logging
import time

import requests as req

from api.management.commands.initdb import BATCH_SIZE
from api.tasks._helpers import get_skills_from_iterable
from api.models import Course, CourseSkill


SOURCE = "europass"
logger = logging.getLogger(__name__)


def _get_courses_uris_for_eqf_level(eqf_level: int) -> List[str]:
    """
    Get the course URLs for a specific EQF level.

    Args:
        eqf_level (int): The EQF level to filter courses by.

    Returns:
        List[str]: A list of course URLs for the specified EQF level.
    """

    if eqf_level < 1 or eqf_level > 8:
        raise ValueError("EQF level must be between 1 and 8.")

    base_url = (
        "https://europa.eu/europass/eportfolio/api/qdr/europass/qdr-search/search"
    )

    params = {
        "size": 10000,
        "from": 0,
        "sortType": "publication date",
        "language": "en",
        "type": "learning-opportunity",
        "eqfLevel": f"http://data.europa.eu/snb/eqf/{eqf_level}",
        "version": "1.8",
    }

    res = req.get(base_url, params=params)
    courses = res.json().get("courses", [])
    return [course["uri"] for course in courses if course.get("uri")]


def _get_course_from_uri(uri: str) -> Course | None:
    """
    Fetch a single course by its URI.

    Args:
        uri (str): The URI of the course to fetch.

    Returns:
        Course: The Course object corresponding to the URI. Returns None if the course cannot be fetched.
    """

    try:
        url = "https://europa.eu/europass/eportfolio/api/qdr/europass/qdr-search/learning-opportunity"
        params = {"uri": uri, "language": "en", "version": "1.8"}
        res = req.get(url, params=params)
        course = res.json()

        title = course.get("title", "")
        description = (
            course.get("learningAchievementSpecification", {})
            .get("learningOutcomeSummary", {})
            .get("noteLiteral", "")
            + "\n"
            + " ".join(
                note.get("noteLiteral", "").strip()
                for outcome in course.get("learningAchievementSpecification", {}).get(
                    "learningOutcome", []
                )
                for note in outcome.get("additionalNote", [])
                if note.get("noteLiteral")
            )
        )

        if not title or not description:
            return None

        return Course(
            title=title,
            description=description,
            last_updated=datetime.strptime(
                course["modified"]["value"], "%Y-%m-%dT%H:%M:%SZ"
            ),
            url=uri,
            source=SOURCE,
            source_id=uri,
        )

    except Exception as e:
        logger.error(
            f"Failed to fetch course from URI, sleeping for 2 minutes just in case of networking error: {uri} - {e}"
        )
        time.sleep(2 * 60)
        return None


def insert_courses():
    Course.objects.filter(source=SOURCE).delete()
    logger.info("Starting to insert Europass courses...")

    for eqf_level in range(1, 9):
        course_uris = _get_courses_uris_for_eqf_level(eqf_level)

        for i, batch in enumerate(range(0, len(course_uris), BATCH_SIZE)):
            batch_uris = course_uris[batch : batch + BATCH_SIZE]

            # If all courses in the batch already exist, skip to the next eqf level
            # Batches are sorted by publication date, so if the first batch is already in the database,
            # all subsequent batches will also be in the database.
            if (
                len(batch_uris)
                == Course.objects.filter(
                    source=SOURCE, source_id__in=batch_uris
                ).count()
            ):
                logger.info(
                    f"All courses for EQF level {eqf_level} in batch {i + 1} already exist, skipping the rest of the level."
                )
                break

            courses = [
                course
                for course in [_get_course_from_uri(uri) for uri in batch_uris]
                if course
            ]

            if not courses:
                continue

            inserted_courses = Course.objects.bulk_create(
                courses,
                update_conflicts=True,
                update_fields=[
                    "title",
                    "description",
                    "last_updated",
                    "rating",
                    "price",
                    "url",
                ],
                unique_fields=["source", "source_id"],
            )

            skills = get_skills_from_iterable(
                inserted_courses, ["title", "description"]
            )

            CourseSkill.objects.bulk_create(
                [
                    CourseSkill(course_id=inserted_courses[i].id, skill_id=skill_id)
                    for i in range(len(inserted_courses))
                    for skill_id in skills[i]
                ],
                ignore_conflicts=True,
            )

            logger.info(
                f"Inserted {len(inserted_courses)} courses for EQF level {eqf_level} in batch {i + 1}."
            )
