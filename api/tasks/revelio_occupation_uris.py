import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from api.models import Profile
from api.tasks.revelio import SOURCE


logger = logging.getLogger(__name__)

CHECKPOINT_VERSION = 1
PARQUET_COLUMNS = ["user_id", "esco_uris"]


def _coerce_profile_source_id(value: Any) -> Optional[str]:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _normalize_occupation_uris(value: Any) -> List[str]:
    if value is None:
        return []

    if isinstance(value, str):
        value = [value]

    if not isinstance(value, (list, tuple)):
        return []

    normalized: List[str] = []
    seen: set[str] = set()
    for item in value:
        if item is None:
            continue
        uri = str(item).strip()
        if not uri or uri in seen:
            continue
        seen.add(uri)
        normalized.append(uri)

    return normalized


def _load_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported Revelio occupation URIs checkpoint version.")
    if data.get("kind") not in (None, "revelio_occupation_uris_backfill"):
        raise ValueError("Checkpoint file is not for Revelio occupation URIs backfill.")
    if data.get("file_path") not in (None, str(file_path)):
        raise ValueError(
            "Checkpoint file does not match the requested Revelio occupation URIs file."
        )

    return (
        int(data.get("row_group_index", 0)),
        int(data.get("row_offset_in_group", 0)),
        int(data.get("seen", 0)),
        int(data.get("updated_profiles", 0)),
        int(data.get("profiles_with_occupation_uris", 0)),
        bool(data.get("completed", False)),
    )


def _write_checkpoint(
    checkpoint_file: Path,
    *,
    file_path: Path,
    row_group_index: int,
    row_offset_in_group: int,
    seen: int,
    updated_profiles: int,
    profiles_with_occupation_uris: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "kind": "revelio_occupation_uris_backfill",
                "file_path": str(file_path),
                "row_group_index": row_group_index,
                "row_offset_in_group": row_offset_in_group,
                "seen": seen,
                "updated_profiles": updated_profiles,
                "profiles_with_occupation_uris": profiles_with_occupation_uris,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _backfill_batch(rows: Sequence[Dict[str, Any]]) -> Tuple[int, int]:
    occupation_uris_by_source_id: Dict[str, List[str]] = {}
    source_ids: List[str] = []
    seen_source_ids: set[str] = set()

    for row in rows:
        source_id = _coerce_profile_source_id(row.get("user_id"))
        if not source_id or source_id in seen_source_ids:
            continue

        seen_source_ids.add(source_id)
        source_ids.append(source_id)
        occupation_uris_by_source_id[source_id] = _normalize_occupation_uris(
            row.get("esco_uris")
        )

    if not source_ids:
        return 0, 0

    profiles = {
        profile.source_id: profile
        for profile in Profile.objects.filter(source=SOURCE, source_id__in=source_ids)
    }
    if not profiles:
        return 0, 0

    profiles_to_update: List[Profile] = []
    profiles_with_occupation_uris = 0

    for source_id in source_ids:
        profile = profiles.get(source_id)
        if profile is None:
            continue

        occupation_uris = occupation_uris_by_source_id.get(source_id, [])
        if occupation_uris:
            profiles_with_occupation_uris += 1

        if profile.occupation_uris != occupation_uris:
            profile.occupation_uris = occupation_uris
            profiles_to_update.append(profile)

    if profiles_to_update:
        Profile.objects.bulk_update(profiles_to_update, ["occupation_uris"])

    return len(profiles_to_update), profiles_with_occupation_uris


def backfill_revelio_profile_occupation_uris(
    *,
    file_path: str | Path,
    batch_size: int = 1000,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
) -> Dict[str, int]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            "pyarrow is required to backfill Revelio occupation URIs from parquet files."
        ) from exc

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    row_group_index = 0
    row_offset_in_group = 0
    seen = 0
    updated_profiles = 0
    profiles_with_occupation_uris = 0
    checkpoint_completed = False

    if resume and checkpoint_path is not None:
        (
            row_group_index,
            row_offset_in_group,
            seen,
            updated_profiles,
            profiles_with_occupation_uris,
            checkpoint_completed,
        ) = _load_checkpoint(checkpoint_path, file_path)

    if checkpoint_completed:
        logger.info(
            "Revelio occupation URIs backfill already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {
            "seen": 0,
            "updated_profiles": 0,
            "profiles_with_occupation_uris": 0,
        }

    if resume and (row_group_index or row_offset_in_group):
        logger.info(
            "Resuming Revelio occupation URIs backfill from checkpoint %s at row_group=%s row_offset_in_group=%s seen=%s updated_profiles=%s profiles_with_occupation_uris=%s",
            checkpoint_path,
            row_group_index,
            row_offset_in_group,
            seen,
            updated_profiles,
            profiles_with_occupation_uris,
        )
    else:
        logger.info("Starting Revelio occupation URIs backfill from %s", file_path)

    parquet_file = pq.ParquetFile(file_path)
    total_row_groups = parquet_file.metadata.num_row_groups
    current_row_group_index = row_group_index
    current_row_offset = row_offset_in_group
    stopped_early = False

    for current_row_group_index in range(row_group_index, total_row_groups):
        rows_seen_in_group = 0
        for record_batch in parquet_file.iter_batches(
            batch_size=batch_size,
            row_groups=[current_row_group_index],
            columns=PARQUET_COLUMNS,
        ):
            batch_rows = record_batch.to_pylist()
            batch_size_raw = len(batch_rows)
            batch_start_offset = rows_seen_in_group
            rows_seen_in_group += batch_size_raw

            if (
                current_row_group_index == row_group_index
                and rows_seen_in_group <= row_offset_in_group
            ):
                continue

            if (
                current_row_group_index == row_group_index
                and row_offset_in_group > batch_start_offset
            ):
                batch_rows = batch_rows[row_offset_in_group - batch_start_offset :]

            if limit is not None:
                remaining = limit - seen
                if remaining <= 0:
                    break
                batch_rows = batch_rows[:remaining]

            if not batch_rows:
                continue

            updated_batch, occupied_batch = _backfill_batch(batch_rows)
            seen += len(batch_rows)
            updated_profiles += updated_batch
            profiles_with_occupation_uris += occupied_batch
            current_row_offset = rows_seen_in_group

            logger.info(
                "Revelio occupation URIs backfill progress: row_group=%s/%s seen=%s updated_profiles=%s profiles_with_occupation_uris=%s",
                current_row_group_index + 1,
                total_row_groups,
                seen,
                updated_profiles,
                profiles_with_occupation_uris,
            )

            if checkpoint_path is not None:
                _write_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    row_group_index=current_row_group_index,
                    row_offset_in_group=current_row_offset,
                    seen=seen,
                    updated_profiles=updated_profiles,
                    profiles_with_occupation_uris=profiles_with_occupation_uris,
                    completed=False,
                )

            if limit is not None and seen >= limit:
                stopped_early = True
                break

        if limit is not None and seen >= limit:
            break

        current_row_offset = 0

    completed = limit is None and not stopped_early
    checkpoint_row_group_index = current_row_group_index
    checkpoint_row_offset = current_row_offset
    if completed:
        checkpoint_row_group_index = total_row_groups
        checkpoint_row_offset = 0

    if checkpoint_path is not None:
        _write_checkpoint(
            checkpoint_path,
            file_path=file_path,
            row_group_index=checkpoint_row_group_index,
            row_offset_in_group=checkpoint_row_offset,
            seen=seen,
            updated_profiles=updated_profiles,
            profiles_with_occupation_uris=profiles_with_occupation_uris,
            completed=completed,
        )

    logger.info(
        "Finished Revelio occupation URIs backfill. seen=%s updated_profiles=%s profiles_with_occupation_uris=%s completed=%s",
        seen,
        updated_profiles,
        profiles_with_occupation_uris,
        completed,
    )

    return {
        "seen": seen,
        "updated_profiles": updated_profiles,
        "profiles_with_occupation_uris": profiles_with_occupation_uris,
    }
