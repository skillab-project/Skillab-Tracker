import json
import logging
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from django.db import transaction

from api.models import Profile, ProfileSkill
from api.tasks._helpers import get_skills_from_iterable


logger = logging.getLogger(__name__)

SOURCE = "revelio"
DEFAULT_BATCH_SIZE = 1000
DEFAULT_CHUNK_SIZE = 1024 * 1024
CHECKPOINT_VERSION = 1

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


def _default_revelio_occupation_value() -> List[str]:
    # Revelio occupations are backfilled from the separate parquet file.
    return []


def _skip_json_array_separators(buffer: str, index: int) -> int:
    while index < len(buffer) and buffer[index] in " \t\r\n,[]":
        index += 1
    return index


def _iter_revelio_row_payloads(
    file_path: str | Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    resume_offset: int = 0,
) -> Iterator[Tuple[bytes, int]]:
    decoder = json.JSONDecoder()
    buffer = b""
    started = resume_offset > 0

    with Path(file_path).open("rb") as file:
        if resume_offset:
            file.seek(resume_offset)

        buffer_offset = file.tell()

        while True:
            chunk = file.read(chunk_size)
            if chunk:
                buffer += chunk

            index = 0
            if not started:
                array_start = buffer.find(b"[")
                if array_start == -1:
                    if chunk:
                        buffer_offset += len(buffer)
                        buffer = b""
                        continue
                    raise ValueError("Revelio JSON file does not start with an array.")

                buffer_offset += array_start + 1
                buffer = buffer[array_start + 1 :]
                started = True

            buffer_text = buffer.decode("latin-1")
            while index < len(buffer):
                while index < len(buffer) and buffer[index] in b" \t\r\n,":
                    index += 1

                if index >= len(buffer):
                    break

                if buffer[index] == ord("]"):
                    trailing = buffer[index + 1 :].strip()
                    if trailing:
                        raise ValueError("Unexpected trailing JSON content in Revelio file.")
                    return

                try:
                    _, end = decoder.raw_decode(buffer_text, index)
                except json.JSONDecodeError:
                    break

                row_bytes = bytes(buffer[index:end])
                next_offset = buffer_offset + end

                buffer = buffer[end:]
                buffer_offset = next_offset
                index = 0

                yield row_bytes, next_offset

                buffer_text = buffer.decode("latin-1")

            if index > 0:
                buffer = buffer[index:]
                buffer_offset += index

            if not chunk:
                if buffer.strip().strip(b"[]"):
                    raise ValueError("Unexpected trailing JSON content in Revelio file.")
                break


def iter_revelio_rows(
    file_path: str | Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    resume_offset: int = 0,
) -> Iterator[Tuple[Dict, int]]:
    for row_bytes, next_offset in _iter_revelio_row_payloads(
        file_path, chunk_size=chunk_size, resume_offset=resume_offset
    ):
        row = json.loads(row_bytes.decode("utf-8", errors="replace"))
        yield row, next_offset


def _load_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported Revelio checkpoint version.")
    if data.get("file_path") not in (None, str(file_path)):
        raise ValueError("Checkpoint file does not match the requested Revelio file.")

    return (
        int(data.get("resume_offset", 0)),
        int(data.get("seen", 0)),
        int(data.get("processed", 0)),
        int(data.get("skipped", 0)),
        bool(data.get("completed", False)),
    )


def _write_checkpoint(
    checkpoint_file: Path,
    file_path: Path,
    resume_offset: int,
    seen: int,
    processed: int,
    skipped: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "file_path": str(file_path),
                "resume_offset": resume_offset,
                "seen": seen,
                "processed": processed,
                "skipped": skipped,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _skip_resume_row(
    file_path: Path,
    resume_offset: int,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> Optional[int]:
    with file_path.open("rb") as file:
        file.seek(resume_offset)

        # Resume offsets point to the byte immediately after the last
        # successfully processed row, so skip separators until the current
        # top-level row starts.
        row_start = None
        while True:
            byte = file.read(1)
            if not byte:
                return None
            if byte in b" \t\r\n,":
                continue
            if byte == b"]":
                return None
            row_start = byte[0]
            break

        if row_start not in (ord("{"), ord("[")):
            raise ValueError(
                f"Unexpected Revelio JSON token while skipping row at offset={resume_offset}: {chr(row_start)!r}"
            )

        depth = 1
        in_string = False
        escape = False

        while depth > 0:
            chunk = file.read(chunk_size)
            if not chunk:
                raise ValueError(
                    f"Unexpected EOF while skipping Revelio row at offset={resume_offset}."
                )

            for index, byte in enumerate(chunk):
                if in_string:
                    if escape:
                        escape = False
                    elif byte == ord("\\"):
                        escape = True
                    elif byte == ord('"'):
                        in_string = False
                    continue

                if byte == ord('"'):
                    in_string = True
                elif byte in (ord("{"), ord("[")):
                    depth += 1
                elif byte in (ord("}"), ord("]")):
                    depth -= 1
                    if depth == 0:
                        # Match checkpoint semantics used by the main importer:
                        # store the byte offset immediately after the current
                        # row payload, before any following separators.
                        unread = len(chunk) - (index + 1)
                        if unread:
                            file.seek(-unread, 1)
                        return file.tell()

        return file.tell()


def _profile_kwargs_from_row(row: Dict) -> Optional[Dict]:
    user_id = _clean_value(row.get("user_id"))
    if user_id is None:
        return None

    return {
        "full_name": _clean_value(row.get("fullname")),
        "location": _clean_value(row.get("user_country")),
        "content": _clean_value(row.get("profile_summary")),
        "occupation": _default_revelio_occupation_value(),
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
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
    skip_current_on_resume: bool = False,
    extract_skills: bool = False,
) -> Dict[str, int]:
    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    resume_offset = 0
    resume_seen = 0
    resume_processed = 0
    resume_skipped = 0
    resume_completed = False

    if resume and checkpoint_path is not None:
        (
            resume_offset,
            resume_seen,
            resume_processed,
            resume_skipped,
            resume_completed,
        ) = _load_checkpoint(checkpoint_path, file_path)

    if resume_completed:
        logger.info(
            "Revelio import already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {"processed": 0, "skipped": 0}

    if skip_current_on_resume:
        if checkpoint_path is None or not resume:
            raise ValueError("Skipping the current row requires both --resume and a checkpoint file.")
        if resume_offset:
            skipped_offset = resume_offset
            next_offset = _skip_resume_row(file_path, resume_offset)
            resume_seen += 1
            resume_skipped += 1
            if next_offset is None:
                _write_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    resume_offset=resume_offset,
                    seen=resume_seen,
                    processed=resume_processed,
                    skipped=resume_skipped,
                    completed=True,
                )
                logger.warning(
                    "Skipped the final Revelio row at offset=%s; checkpoint marked as completed.",
                    skipped_offset,
                )
                return {"processed": 0, "skipped": 1}

            resume_offset = next_offset
            _write_checkpoint(
                checkpoint_path,
                file_path=file_path,
                resume_offset=resume_offset,
                seen=resume_seen,
                processed=resume_processed,
                skipped=resume_skipped,
                completed=False,
            )
            logger.warning(
                "Skipped problematic Revelio row at offset=%s; resuming from offset=%s seen=%s skipped=%s",
                skipped_offset,
                resume_offset,
                resume_seen,
                resume_skipped,
            )

    if resume and resume_offset:
        logger.info(
            "Resuming Revelio import from checkpoint %s at offset=%s seen=%s processed=%s skipped=%s",
            checkpoint_path,
            resume_offset,
            resume_seen,
            resume_processed,
            resume_skipped,
        )
    else:
        logger.info("Starting Revelio profile import from %s", file_path)

    imported = 0
    skipped = 0
    seen = 0
    batch: List[Dict] = []
    batch_end_offset = resume_offset

    row_iterator = iter_revelio_rows(file_path, resume_offset=resume_offset)

    for row, next_offset in row_iterator:
        seen += 1
        if seen <= start_at:
            batch_end_offset = next_offset
            continue

        profile_kwargs = _profile_kwargs_from_row(row)
        if profile_kwargs is None:
            skipped += 1
            batch_end_offset = next_offset
            continue

        batch.append(profile_kwargs)
        batch_end_offset = next_offset

        if len(batch) >= batch_size:
            _upsert_batch(batch, extract_skills=extract_skills)
            imported += len(batch)
            logger.info("Revelio import progress: %s profiles processed", imported)
            if checkpoint_path is not None:
                _write_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    resume_offset=batch_end_offset,
                    seen=resume_seen + seen,
                    processed=resume_processed + imported,
                    skipped=resume_skipped + skipped,
                    completed=False,
                )
            batch.clear()

            if limit is not None and imported >= limit:
                break

        if limit is not None and imported + len(batch) >= limit:
            batch = batch[: max(limit - imported, 0)]
            break

    if batch:
        _upsert_batch(batch, extract_skills=extract_skills)
        imported += len(batch)
        if checkpoint_path is not None:
            _write_checkpoint(
                checkpoint_path,
                file_path=file_path,
                resume_offset=batch_end_offset,
                seen=resume_seen + seen,
                processed=resume_processed + imported,
                skipped=resume_skipped + skipped,
                completed=False,
            )

    if checkpoint_path is not None:
        _write_checkpoint(
            checkpoint_path,
            file_path=file_path,
            resume_offset=batch_end_offset,
            seen=resume_seen + seen,
            processed=resume_processed + imported,
            skipped=resume_skipped + skipped,
            completed=limit is None,
        )

    logger.info(
        "Finished Revelio import. start_at=%s resume_offset=%s seen=%s processed=%s skipped=%s extract_skills=%s",
        start_at,
        resume_offset,
        resume_seen + seen,
        resume_processed + imported,
        resume_skipped + skipped,
        extract_skills,
    )

    return {"processed": imported, "skipped": skipped}
