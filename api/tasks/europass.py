"""
This is a reverse engineered API for europass courses.
"""

from typing import Any, Dict, List
from datetime import datetime
import logging
import time

import requests as req
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from api.management.commands.initdb import BATCH_SIZE
from api.tasks._helpers import get_skills_from_iterable
from api.models import Course, CourseSkill


SOURCE = "europass"
logger = logging.getLogger(__name__)


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in (
            "prefLabel",
            "label",
            "noteLiteral",
            "contentUrl",
            "value",
            "legalName",
            "en",
        ):
            text = _as_text(value.get(key))
            if text:
                return text
    return None


def _first_text(items: Any, key: str) -> str | None:
    for item in _as_list(items):
        if not isinstance(item, dict):
            continue
        text = _as_text(item.get(key))
        if text:
            return text
    return None


def _note_literals(notes: Any) -> List[str]:
    values: List[str] = []
    for note in _as_list(notes):
        if not isinstance(note, dict):
            continue
        text = _as_text(note.get("noteLiteral"))
        if text:
            values.append(text)
    return values


def _join_texts(values: List[str]) -> str:
    return "\n".join(value for value in values if value).strip()


def _parse_datetime(value: str | None):
    if not value:
        return None

    parsed = parse_datetime(value)
    if parsed is None:
        return None

    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _get_learning_outcomes(specification: Dict[str, Any]) -> str:
    values = _note_literals(specification.get("learningOutcomeSummary"))

    for outcome in _as_list(specification.get("learningOutcome")):
        if isinstance(outcome, dict):
            values.extend(_note_literals(outcome.get("additionalNote")))

    return _join_texts(values)


def _get_languages(specification: Dict[str, Any]) -> List[str] | None:
    values = [
        label
        for label in (
            _as_text(language)
            for language in _as_list(specification.get("language"))
        )
        if label
    ]
    return values or None


def _get_credits(specification: Dict[str, Any]) -> List[Dict[str, str]] | None:
    credits = []

    for credit in _as_list(specification.get("creditPoint")):
        if not isinstance(credit, dict):
            continue

        item = {
            "point": _as_text(credit.get("point")),
            "framework": _as_text(credit.get("framework")),
        }
        item = {key: value for key, value in item.items() if value}
        if item:
            credits.append(item)

    return credits or None


def _get_nqf_level(specification: Dict[str, Any]) -> str | None:
    labels = [
        label
        for label in (
            _as_text(level)
            for level in _as_list(specification.get("NQFLevel"))
        )
        if label
    ]
    return ", ".join(labels) if labels else None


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
        res = req.get(url, params=params, timeout=30)
        course = res.json()

        title = course.get("title", "")
        specification = course.get("learningAchievementSpecification") or {}
        if not isinstance(specification, dict):
            specification = {}
        learning_outcomes = _get_learning_outcomes(specification)
        description = learning_outcomes
        temporal = course.get("temporal") or {}
        if not isinstance(temporal, dict):
            temporal = {}
        start_date = temporal.get("startDate") or {}
        if not isinstance(start_date, dict):
            start_date = {}
        entry_requirement = specification.get("entryRequirement") or {}
        if not isinstance(entry_requirement, dict):
            entry_requirement = {}

        if not title or not description:
            return None

        return Course(
            title=title,
            description=description,
            learning_outcomes=learning_outcomes,
            entry_requirements=_as_text(entry_requirement.get("noteLiteral")),
            provider_name=_first_text(course.get("providedBy"), "legalName"),
            languages=_get_languages(specification),
            start_date=_parse_datetime(start_date.get("value")),
            eqf_level=_as_text(specification.get("EQFLevel")),
            nqf_level=_get_nqf_level(specification),
            credits=_get_credits(specification),
            homepage=_first_text(course.get("homepage"), "contentUrl"),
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
                == Course._base_manager.filter(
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
                    "learning_outcomes",
                    "entry_requirements",
                    "provider_name",
                    "languages",
                    "start_date",
                    "eqf_level",
                    "nqf_level",
                    "credits",
                    "homepage",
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
