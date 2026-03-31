import json
import logging
from pathlib import Path
from typing import Dict, Iterator, List, Optional

from django.db import transaction

from api.models import Profile, ProfileSkill
from api.tasks._helpers import get_skills_from_iterable


logger = logging.getLogger(__name__)

SOURCE = "revelio"
DEFAULT_BATCH_SIZE = 1000
DEFAULT_CHUNK_SIZE = 1024 * 1024

PROFILE_UPDATE_FIELDS = [
    "full_name",
    "location",
    "content",
    "occupation",
    "city",
    "company",
    "country",
    "degree",
    "description",
    "ethnicity_predicted",
    "highest_degree",
    "region",
    "sex_predicted",
    "user_country",
    "user_location",
    "startdate",
    "university_name",
    "university_raw",
    "university_country",
    "university_location",
    "ultimate_parent_school_name",
    "url",
]


def _clean_value(value):
    if value is None:
        return None
    if isinstance(value, str):
        # PostgreSQL rejects text values containing NUL bytes.
        value = value.replace("\x00", "").strip()
        return value or None
    return value


def _skip_json_array_separators(buffer: str, index: int) -> int:
    while index < len(buffer) and buffer[index] in " \t\r\n,[]":
        index += 1
    return index


def iter_revelio_rows(
    file_path: str | Path, chunk_size: int = DEFAULT_CHUNK_SIZE
) -> Iterator[Dict]:
    decoder = json.JSONDecoder()
    buffer = ""
    started = False

    # Revelio dumps may contain a few non-UTF-8 bytes inside otherwise valid text.
    # Replace undecodable bytes so the import can continue instead of aborting mid-run.
    with Path(file_path).open("r", encoding="utf-8", errors="replace") as file:
        while True:
            chunk = file.read(chunk_size)
            if chunk:
                buffer += chunk

            index = 0
            if not started:
                index = buffer.find("[")
                if index == -1:
                    if chunk:
                        continue
                    raise ValueError("Revelio JSON file does not start with an array.")
                index += 1
                started = True

            index = _skip_json_array_separators(buffer, index)

            while index < len(buffer):
                try:
                    row, end = decoder.raw_decode(buffer, index)
                except json.JSONDecodeError:
                    break

                yield row
                index = _skip_json_array_separators(buffer, end)

            buffer = buffer[index:]

            if not chunk:
                if buffer.strip().strip("[]"):
                    raise ValueError("Unexpected trailing JSON content in Revelio file.")
                break


def _profile_kwargs_from_row(row: Dict) -> Optional[Dict]:
    user_id = _clean_value(row.get("user_id"))
    if user_id is None:
        return None

    return {
        "full_name": _clean_value(row.get("fullname")),
        "location": _clean_value(row.get("user_country")),
        "content": _clean_value(row.get("profile_summary")),
        "occupation": _clean_value(row.get("profile_title")),
        "city": _clean_value(row.get("city")),
        "company": _clean_value(row.get("company_name")),
        "country": _clean_value(row.get("country")),
        "degree": _clean_value(row.get("degree")),
        "description": _clean_value(row.get("description")),
        "ethnicity_predicted": _clean_value(row.get("ethnicity_predicted")),
        "highest_degree": _clean_value(row.get("highest_degree")),
        "region": _clean_value(row.get("region")),
        "sex_predicted": _clean_value(row.get("sex_predicted")),
        "user_country": _clean_value(row.get("user_country")),
        "user_location": _clean_value(row.get("user_location")),
        "startdate": _clean_value(row.get("startdate")),
        "university_name": _clean_value(row.get("university_name")),
        "university_raw": _clean_value(row.get("university_raw")),
        "university_country": _clean_value(row.get("university_country")),
        "university_location": _clean_value(row.get("university_location")),
        "ultimate_parent_school_name": _clean_value(
            row.get("ultimate_parent_school_name")
        ),
        "url": _clean_value(row.get("profile_linkedin_url")),
        "source": SOURCE,
        "source_id": str(user_id),
    }


def _upsert_batch(profile_kwargs_batch: List[Dict], extract_skills: bool) -> None:
    deduped_profile_kwargs = list(
        {
            (profile_kwargs["source"], profile_kwargs["source_id"]): profile_kwargs
            for profile_kwargs in profile_kwargs_batch
        }.values()
    )
    profiles = [Profile(**profile_kwargs) for profile_kwargs in deduped_profile_kwargs]
    if not profiles:
        return

    with transaction.atomic():
        Profile.objects.bulk_create(
            profiles,
            update_conflicts=True,
            update_fields=PROFILE_UPDATE_FIELDS,
            unique_fields=["source", "source_id"],
        )

        if not extract_skills:
            return

        skills = get_skills_from_iterable(
            [{"content": profile.content or ""} for profile in profiles], ["content"]
        )
        profile_ids = dict(
            Profile.objects.filter(
                source=SOURCE,
                source_id__in=[profile.source_id for profile in profiles],
            ).values_list("source_id", "id")
        )
        ProfileSkill.objects.bulk_create(
            [
                ProfileSkill(profile_id=profile_ids[profile.source_id], skill_id=skill_id)
                for profile, profile_skills in zip(profiles, skills)
                if profile.source_id in profile_ids
                for skill_id in profile_skills
            ],
            ignore_conflicts=True,
        )


def import_profiles(
    file_path: str | Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    start_at: int = 0,
    extract_skills: bool = False,
) -> Dict[str, int]:
    logger.info("Starting Revelio profile import from %s", file_path)

    imported = 0
    skipped = 0
    seen = 0
    batch: List[Dict] = []

    for row in iter_revelio_rows(file_path):
        seen += 1
        if seen <= start_at:
            continue

        profile_kwargs = _profile_kwargs_from_row(row)
        if profile_kwargs is None:
            skipped += 1
            continue

        batch.append(profile_kwargs)

        if len(batch) >= batch_size:
            _upsert_batch(batch, extract_skills=extract_skills)
            imported += len(batch)
            logger.info("Revelio import progress: %s profiles processed", imported)
            batch.clear()

            if limit is not None and imported >= limit:
                break

        if limit is not None and imported + len(batch) >= limit:
            batch = batch[: max(limit - imported, 0)]
            break

    if batch:
        _upsert_batch(batch, extract_skills=extract_skills)
        imported += len(batch)

    logger.info(
        "Finished Revelio import. start_at=%s seen=%s processed=%s skipped=%s extract_skills=%s",
        start_at,
        seen,
        imported,
        skipped,
        extract_skills,
    )

    return {"processed": imported, "skipped": skipped}
