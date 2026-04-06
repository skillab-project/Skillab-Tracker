import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from django.db import transaction

from api.models import Profile, ProfileSkill
from api.tasks._helpers import get_skills_from_iterable


logger = logging.getLogger(__name__)

SOURCE = "revelio"
CHECKPOINT_VERSION = 1
DEFAULT_BATCH_SIZE = 1000


def _load_checkpoint(checkpoint_file: Path) -> Tuple[int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported Revelio skills checkpoint version.")
    if data.get("source") not in (None, SOURCE):
        raise ValueError("Checkpoint file does not match the Revelio skills source.")

    return (
        int(data.get("last_profile_id", 0)),
        int(data.get("processed_profiles", 0)),
        int(data.get("skill_links_attempted", 0)),
        bool(data.get("completed", False)),
    )


def _write_checkpoint(
    checkpoint_file: Path,
    *,
    last_profile_id: int,
    processed_profiles: int,
    skill_links_attempted: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "source": SOURCE,
                "last_profile_id": last_profile_id,
                "processed_profiles": processed_profiles,
                "skill_links_attempted": skill_links_attempted,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _fetch_batch(last_profile_id: int, batch_size: int) -> List[Dict]:
    return list(
        Profile.objects.filter(source=SOURCE, id__gt=last_profile_id)
        .order_by("id")
        .values("id", "content")[:batch_size]
    )


def _insert_skills(batch: List[Dict]) -> int:
    extractable_profiles = [
        {"id": row["id"], "content": row.get("content") or ""}
        for row in batch
        if row.get("content")
    ]
    if not extractable_profiles:
        return 0

    skills = get_skills_from_iterable(extractable_profiles, ["content"])
    profile_skills = [
        ProfileSkill(profile_id=profile["id"], skill_id=skill_id)
        for profile, profile_skills in zip(extractable_profiles, skills)
        for skill_id in profile_skills
    ]
    if not profile_skills:
        return 0

    with transaction.atomic():
        ProfileSkill.objects.bulk_create(profile_skills, ignore_conflicts=True)

    return len(profile_skills)


def backfill_revelio_skills(
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
) -> Dict[str, int]:
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None
    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    last_profile_id = 0
    resume_processed = 0
    resume_skill_links = 0
    resume_completed = False

    if resume and checkpoint_path is not None:
        (
            last_profile_id,
            resume_processed,
            resume_skill_links,
            resume_completed,
        ) = _load_checkpoint(checkpoint_path)

    if resume_completed:
        logger.info(
            "Revelio skills backfill already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {"processed_profiles": 0, "skill_links_attempted": 0}

    if resume and last_profile_id:
        logger.info(
            "Resuming Revelio skills backfill from checkpoint %s at profile_id=%s processed_profiles=%s skill_links_attempted=%s",
            checkpoint_path,
            last_profile_id,
            resume_processed,
            resume_skill_links,
        )
    else:
        logger.info("Starting Revelio skills backfill from the database")

    processed_profiles = 0
    skill_links_attempted = 0

    while True:
        remaining = None if limit is None else max(limit - processed_profiles, 0)
        if remaining == 0:
            break

        current_batch_size = batch_size if remaining is None else min(batch_size, remaining)
        batch = _fetch_batch(last_profile_id, current_batch_size)
        if not batch:
            break

        skill_links_attempted += _insert_skills(batch)
        processed_profiles += len(batch)
        last_profile_id = batch[-1]["id"]

        logger.info(
            "Revelio skills backfill progress: processed_profiles=%s skill_links_attempted=%s last_profile_id=%s",
            processed_profiles,
            skill_links_attempted,
            last_profile_id,
        )

        if checkpoint_path is not None:
            _write_checkpoint(
                checkpoint_path,
                last_profile_id=last_profile_id,
                processed_profiles=resume_processed + processed_profiles,
                skill_links_attempted=resume_skill_links + skill_links_attempted,
                completed=False,
            )

    completed = limit is None and not _fetch_batch(last_profile_id, 1)

    if checkpoint_path is not None:
        _write_checkpoint(
            checkpoint_path,
            last_profile_id=last_profile_id,
            processed_profiles=resume_processed + processed_profiles,
            skill_links_attempted=resume_skill_links + skill_links_attempted,
            completed=completed,
        )

    logger.info(
        "Finished Revelio skills backfill. processed_profiles=%s skill_links_attempted=%s last_profile_id=%s completed=%s",
        resume_processed + processed_profiles,
        resume_skill_links + skill_links_attempted,
        last_profile_id,
        completed,
    )

    return {
        "processed_profiles": processed_profiles,
        "skill_links_attempted": skill_links_attempted,
    }
