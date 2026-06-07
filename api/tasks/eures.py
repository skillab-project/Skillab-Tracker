import csv
import json
import logging
import re
import unicodedata
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from django.db import transaction

from api.models import EscoSkill, IscoOccupation, Job, JobOccupation, JobSkill, Organization
from api.tasks._helpers import get_skills_from_iterable


logger = logging.getLogger(__name__)

SOURCE = "eures"
SOURCE_ESCOX = "eures-escox"
EURES_SOURCES = (SOURCE, SOURCE_ESCOX)
CHECKPOINT_VERSION = 1
DEFAULT_BATCH_SIZE = 1000
SKILL_URI_PREFIX = "http://data.europa.eu/esco/skill/"
OCCUPATION_URI_PREFIX = "http://data.europa.eu/esco/occupation/"
NUTS_FILE = Path(__file__).resolve().parent / "data" / "nuts_official_2024.csv"
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
CODE_LIKE_CITY_RE = re.compile(r"^[A-Z]{2}\d{2,}$")

PARQUET_COLUMNS = [
    "euresId",
    "profile_title",
    "profile_description",
    "profile_contractType",
    "profile_workSchedule",
    "updateDate",
    "profile_addresses",
    "profile_skills",
    "profile_jobCategories",
    "profile_experiences",
]

RECLASSIFICATION_COLUMNS = [
    "euresId",
    "profile_skills",
]

ORGANIZATION_BACKFILL_COLUMNS = [
    "euresId",
    "profile_company",
]

LOCATION_BACKFILL_COLUMNS = [
    "euresId",
    "profile_addresses",
]

NUTS_BACKFILL_COLUMNS = [
    "euresId",
    "profile_addresses",
]

UPLOAD_DATE_BACKFILL_COLUMNS = [
    "euresId",
    "updateDate",
]

JOB_UPDATE_FIELDS = [
    "title",
    "description",
    "experience_level",
    "type",
    "location",
    "location_code",
    "nuts1",
    "nuts2",
    "nuts3",
    "upload_date",
]
JOB_UPDATE_WITH_SOURCE_FIELDS = JOB_UPDATE_FIELDS + ["source"]

ORGANIZATION_UPDATE_FIELDS = ["name"]
LOCATION_UPDATE_FIELDS = ["location", "location_code"]
NUTS_UPDATE_FIELDS = ["nuts1", "nuts2", "nuts3"]


def _truncate(value: Optional[str], max_length: int) -> Optional[str]:
    if value is None:
        return None
    return value[:max_length]


def _normalize_label(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = normalized.lower().strip()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized


def _flatten_strings(value: Any) -> List[str]:
    results: List[str] = []

    if value is None:
        return results

    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return results

        if cleaned[0] in "[{" and cleaned[-1] in "]}":
            try:
                parsed = json.loads(cleaned)
            except json.JSONDecodeError:
                parsed = None
            if parsed is not None:
                return _flatten_strings(parsed)

        results.append(cleaned)
        return results

    if isinstance(value, dict):
        for nested in value.values():
            results.extend(_flatten_strings(nested))
        return results

    if isinstance(value, (list, tuple, set)):
        for nested in value:
            results.extend(_flatten_strings(nested))
        return results

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        results.append(str(value))

    return results


def _first_nonempty_string(value: Any) -> Optional[str]:
    for item in _flatten_strings(value):
        if item:
            return item
    return None


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    for item in _flatten_strings(value):
        match = DATE_RE.search(item)
        if not match:
            continue
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            continue
    return None


def _coerce_source_id(value: Any) -> Optional[str]:
    if value is None:
        return None

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(int(value))

    return _first_nonempty_string(value)


def _empty_address() -> Dict[str, str]:
    return {
        "country_code": "",
        "region_code": "",
        "city": "",
        "address_line": "",
        "postal_code": "",
    }


def _extract_addresses(value: Any) -> List[Dict[str, str]]:
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned and cleaned[0] in "[{" and cleaned[-1] in "]}":
            try:
                value = json.loads(cleaned)
            except json.JSONDecodeError:
                value = None

    candidates: List[Dict[str, Any]] = []
    if isinstance(value, dict):
        candidates = [value]
    elif isinstance(value, list):
        candidates = [item for item in value if isinstance(item, dict)]

    addresses: List[Dict[str, str]] = []
    for candidate in candidates:
        if any(
            candidate.get(key)
            for key in ("countryCode", "regionCode", "city", "addressLine")
        ):
            addresses.append(
                {
                    "country_code": (candidate.get("countryCode") or "").strip(),
                    "region_code": (candidate.get("regionCode") or "").strip(),
                    "city": (candidate.get("city") or "").strip(),
                    "address_line": (candidate.get("addressLine") or "").strip(),
                    "postal_code": (candidate.get("postalCode") or "").strip(),
                }
            )

    return addresses


def _extract_address(value: Any) -> Dict[str, str]:
    addresses = _extract_addresses(value)
    return addresses[0] if addresses else _empty_address()


@lru_cache(maxsize=1)
def _load_nuts_labels_by_code() -> Dict[str, Tuple[int, str]]:
    labels_by_code: Dict[str, Tuple[int, str]] = {}
    if not NUTS_FILE.exists():
        return labels_by_code

    with NUTS_FILE.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            code = (row.get("nuts_code") or "").strip().upper()
            label = (row.get("nuts_label") or "").strip()
            if not code or not label:
                continue
            try:
                level = int((row.get("nuts_level") or "").strip())
            except ValueError:
                continue
            if level not in {1, 2, 3}:
                continue
            labels_by_code[code] = (level, label)

    return labels_by_code


def _nuts_labels_from_region_code(
    region_code: Optional[str], country_code: Optional[str]
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    _ = country_code  # regionCode is the authoritative EURES NUTS key.
    code = (region_code or "").strip().upper()
    if not code:
        return None, None, None

    labels_by_code = _load_nuts_labels_by_code()
    match = labels_by_code.get(code)
    if match is None:
        return None, None, None

    level, label = match
    if level == 1:
        return label, None, None
    if level == 2:
        nuts1 = labels_by_code.get(code[:3], (None, None))[1]
        return nuts1, label, None

    nuts1 = labels_by_code.get(code[:3], (None, None))[1]
    nuts2 = labels_by_code.get(code[:4], (None, None))[1]
    return nuts1, nuts2, label


def _candidate_region_codes_from_address(address: Dict[str, str]) -> List[str]:
    candidates = []
    region_code = (address.get("region_code") or "").strip().upper()
    if region_code:
        candidates.append(region_code)

    city = (address.get("city") or "").strip().upper()
    if _is_code_like_city(city):
        candidates.append(city)

    return list(dict.fromkeys(candidates))


def _nuts_labels_from_addresses(
    addresses: Sequence[Dict[str, str]], location_code: Optional[str]
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    best_match: Tuple[Optional[str], Optional[str], Optional[str]] = (None, None, None)
    best_level = 0

    for address in addresses:
        country_code = address.get("country_code") or location_code
        for region_code in _candidate_region_codes_from_address(address):
            labels = _nuts_labels_from_region_code(region_code, country_code)
            level = sum(1 for value in labels if value)
            if level > best_level:
                best_match = labels
                best_level = level
                if best_level == 3:
                    return best_match

    return best_match


def _location_code_from_address(address: Dict[str, str]) -> Optional[str]:
    country_code = (address.get("country_code") or "").strip().upper()
    if country_code:
        return country_code

    region_code = (address.get("region_code") or "").strip().upper()
    if len(region_code) >= 2 and region_code[:2].isalpha():
        return region_code[:2]

    return None


def _is_code_like_city(value: str) -> bool:
    return bool(CODE_LIKE_CITY_RE.fullmatch((value or "").strip().upper()))


def _format_location(
    address: Dict[str, str], location_code: Optional[str]
) -> Optional[str]:
    city = (address.get("city") or "").strip()
    if not city or _is_code_like_city(city):
        return None

    parts = [city]
    if location_code:
        parts.append(location_code)

    return ", ".join(parts)


def _extract_experience_level(value: Any) -> Optional[str]:
    candidates: List[str] = []
    for item in _flatten_strings(value):
        normalized = item.strip()
        if not normalized:
            continue
        if normalized.startswith("http://") or normalized.startswith("https://"):
            continue
        if DATE_RE.search(normalized):
            continue
        if len(normalized) > 128:
            continue
        candidates.append(normalized)

    unique_candidates = list(dict.fromkeys(candidates))
    if len(unique_candidates) == 1:
        return unique_candidates[0]
    return None


def _build_unique_label_map(model, alt_field: Optional[str] = None) -> Dict[str, str]:
    label_to_ids: Dict[str, Set[str]] = {}
    fields = ["id", "label"] + ([alt_field] if alt_field else [])

    for row in model.objects.values(*fields):
        labels = [row.get("label")]
        if alt_field:
            labels.extend(row.get(alt_field) or [])

        for label in labels:
            normalized = _normalize_label(label or "")
            if not normalized:
                continue
            label_to_ids.setdefault(normalized, set()).add(row["id"])

    return {
        label: next(iter(ids))
        for label, ids in label_to_ids.items()
        if len(ids) == 1
    }


def _resolve_uri_or_label(
    value: str,
    *,
    uri_prefix: str,
    valid_ids: Set[str],
    label_map: Dict[str, str],
) -> Optional[str]:
    cleaned = value.strip()
    if not cleaned:
        return None

    if cleaned in valid_ids:
        return cleaned

    if cleaned.startswith(uri_prefix):
        return cleaned if cleaned in valid_ids else None

    if UUID_RE.fullmatch(cleaned):
        candidate = f"{uri_prefix}{cleaned}"
        return candidate if candidate in valid_ids else None

    return label_map.get(_normalize_label(cleaned))


def _extract_source_ids(
    raw_value: Any,
    *,
    uri_prefix: str,
    valid_ids: Set[str],
    label_map: Dict[str, str],
) -> List[str]:
    resolved_ids = []
    seen = set()
    for item in _flatten_strings(raw_value):
        resolved = _resolve_uri_or_label(
            item,
            uri_prefix=uri_prefix,
            valid_ids=valid_ids,
            label_map=label_map,
        )
        if resolved and resolved not in seen:
            resolved_ids.append(resolved)
            seen.add(resolved)
    return resolved_ids


def _job_kwargs_from_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    source_id = _truncate(_coerce_source_id(row.get("euresId")), 255)
    title = _truncate(_first_nonempty_string(row.get("profile_title")), 255)
    if not source_id or not title:
        return None

    description = _first_nonempty_string(row.get("profile_description"))
    location_kwargs = _job_location_kwargs_from_row(row)

    job_type = _first_nonempty_string(row.get("profile_contractType"))
    if not job_type:
        job_type = _first_nonempty_string(row.get("profile_workSchedule"))

    return {
        "title": title,
        "description": description,
        "experience_level": _extract_experience_level(row.get("profile_experiences")),
        "type": job_type,
        **location_kwargs,
        "upload_date": _parse_date(row.get("updateDate")),
        "source": SOURCE,
        "source_id": source_id,
    }


def _job_location_kwargs_from_row(row: Dict[str, Any]) -> Dict[str, Optional[str]]:
    addresses = _extract_addresses(row.get("profile_addresses"))
    address = addresses[0] if addresses else _empty_address()
    location_code = _truncate(_location_code_from_address(address), 255)
    location = _format_location(address, location_code)
    nuts1, nuts2, nuts3 = _nuts_labels_from_addresses(addresses, location_code)

    return {
        "location": location,
        "location_code": location_code,
        "nuts1": _truncate(nuts1, 255),
        "nuts2": _truncate(nuts2, 255),
        "nuts3": _truncate(nuts3, 255),
    }


def _organization_kwargs_from_row(
    row: Dict[str, Any], job_source_id: str
) -> Optional[Dict[str, Any]]:
    name = _truncate(_first_nonempty_string(row.get("profile_company")), 16384)
    if not name:
        return None

    return {
        "name": name,
        "source": SOURCE,
        "source_id": job_source_id,
    }


def _classify_import_source(
    source_skill_ids: Sequence[str], fallback_skill_ids: Sequence[str]
) -> str:
    if source_skill_ids:
        return SOURCE
    if fallback_skill_ids:
        return SOURCE_ESCOX
    return SOURCE


def _classify_existing_source(source_skill_ids: Sequence[str], has_skills: bool) -> str:
    if source_skill_ids:
        return SOURCE
    if has_skills:
        return SOURCE_ESCOX
    return SOURCE


def _load_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported EURES checkpoint version.")
    if data.get("file_path") not in (None, str(file_path)):
        raise ValueError("Checkpoint file does not match the requested EURES file.")

    return (
        int(data.get("row_group_index", 0)),
        int(data.get("row_offset_in_group", 0)),
        int(data.get("seen", 0)),
        int(data.get("processed", 0)),
        int(data.get("skill_links_attempted", 0)),
        int(data.get("occupation_links_attempted", 0)),
        bool(data.get("completed", False)),
    )


def _write_checkpoint(
    checkpoint_file: Path,
    *,
    file_path: Path,
    row_group_index: int,
    row_offset_in_group: int,
    seen: int,
    processed: int,
    skill_links_attempted: int,
    occupation_links_attempted: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "file_path": str(file_path),
                "row_group_index": row_group_index,
                "row_offset_in_group": row_offset_in_group,
                "seen": seen,
                "processed": processed,
                "skill_links_attempted": skill_links_attempted,
                "occupation_links_attempted": occupation_links_attempted,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _load_existing_eures_jobs(source_ids: Sequence[str]) -> Dict[str, Job]:
    jobs = list(
        Job.objects.filter(source__in=EURES_SOURCES, source_id__in=source_ids).order_by("id")
    )

    jobs_by_source_id: Dict[str, Job] = {}
    duplicate_source_ids: List[str] = []
    for job in jobs:
        if job.source_id in jobs_by_source_id:
            duplicate_source_ids.append(job.source_id)
            continue
        jobs_by_source_id[job.source_id] = job

    if duplicate_source_ids:
        unique_duplicates = sorted(set(duplicate_source_ids))
        raise ValueError(
            "Found multiple EURES jobs with the same source_id. "
            f"Examples: {unique_duplicates[:10]}"
        )

    return jobs_by_source_id


def _load_existing_eures_organizations(source_ids: Sequence[str]) -> Dict[str, Organization]:
    organizations = list(
        Organization.objects.filter(source=SOURCE, source_id__in=source_ids).order_by("id")
    )

    organizations_by_source_id: Dict[str, Organization] = {}
    duplicate_source_ids: List[str] = []
    for organization in organizations:
        if organization.source_id in organizations_by_source_id:
            duplicate_source_ids.append(organization.source_id)
            continue
        organizations_by_source_id[organization.source_id] = organization

    if duplicate_source_ids:
        unique_duplicates = sorted(set(duplicate_source_ids))
        raise ValueError(
            "Found multiple EURES organizations with the same source_id. "
            f"Examples: {unique_duplicates[:10]}"
        )

    return organizations_by_source_id


def _persist_eures_organizations(
    organization_kwargs_batch: Sequence[Dict[str, Any]]
) -> Dict[str, Organization]:
    if not organization_kwargs_batch:
        return {}

    unique_organization_kwargs = {
        organization_kwargs["source_id"]: organization_kwargs
        for organization_kwargs in organization_kwargs_batch
    }
    source_ids = list(unique_organization_kwargs)
    existing_organizations = _load_existing_eures_organizations(source_ids)

    organizations_to_create: List[Organization] = []
    organizations_to_update: List[Organization] = []

    for source_id, organization_kwargs in unique_organization_kwargs.items():
        existing_organization = existing_organizations.get(source_id)
        if existing_organization is None:
            organizations_to_create.append(Organization(**organization_kwargs))
            continue

        for field in ORGANIZATION_UPDATE_FIELDS:
            setattr(existing_organization, field, organization_kwargs[field])
        organizations_to_update.append(existing_organization)

    with transaction.atomic():
        if organizations_to_create:
            Organization.objects.bulk_create(organizations_to_create)
        if organizations_to_update:
            Organization.objects.bulk_update(
                organizations_to_update, ORGANIZATION_UPDATE_FIELDS
            )

    return _load_existing_eures_organizations(source_ids)


def _persist_eures_jobs(job_kwargs_batch: Sequence[Dict[str, Any]]) -> Dict[str, Job]:
    source_ids = [job_kwargs["source_id"] for job_kwargs in job_kwargs_batch]
    existing_jobs = _load_existing_eures_jobs(source_ids)

    jobs_to_create: List[Job] = []
    jobs_to_update: List[Job] = []

    for job_kwargs in job_kwargs_batch:
        existing_job = existing_jobs.get(job_kwargs["source_id"])
        if existing_job is None:
            jobs_to_create.append(Job(**job_kwargs))
            continue

        for field in JOB_UPDATE_WITH_SOURCE_FIELDS:
            setattr(existing_job, field, job_kwargs[field])
        jobs_to_update.append(existing_job)

    with transaction.atomic():
        if jobs_to_create:
            Job.objects.bulk_create(jobs_to_create)
        if jobs_to_update:
            Job.objects.bulk_update(jobs_to_update, JOB_UPDATE_WITH_SOURCE_FIELDS)

    return _load_existing_eures_jobs(source_ids)


def _upsert_batch(
    rows: Sequence[Dict[str, Any]],
    *,
    valid_skill_ids: Set[str],
    valid_occupation_ids: Set[str],
    skill_label_map: Dict[str, str],
    occupation_label_map: Dict[str, str],
    extract_missing_skills: bool,
) -> Tuple[int, int, int]:
    job_kwargs_batch: List[Dict[str, Any]] = []
    source_skill_ids_batch: List[List[str]] = []
    source_occupation_ids_batch: List[List[str]] = []

    for row in rows:
        job_kwargs = _job_kwargs_from_row(row)
        if job_kwargs is None:
            continue

        job_kwargs_batch.append(job_kwargs)
        source_skill_ids_batch.append(
            _extract_source_ids(
                row.get("profile_skills"),
                uri_prefix=SKILL_URI_PREFIX,
                valid_ids=valid_skill_ids,
                label_map=skill_label_map,
            )
        )
        source_occupation_ids_batch.append(
            _extract_source_ids(
                row.get("profile_jobCategories"),
                uri_prefix=OCCUPATION_URI_PREFIX,
                valid_ids=valid_occupation_ids,
                label_map=occupation_label_map,
            )
        )

    if not job_kwargs_batch:
        return 0, 0, 0

    fallback_indexes = [
        index
        for index, skill_ids in enumerate(source_skill_ids_batch)
        if not skill_ids and extract_missing_skills
    ]
    fallback_skill_results: Dict[int, List[str]] = {}
    if fallback_indexes:
        extraction_payload = [
            {
                "title": job_kwargs_batch[index]["title"] or "",
                "description": job_kwargs_batch[index]["description"] or "",
            }
            for index in fallback_indexes
        ]
        extracted_skill_ids = get_skills_from_iterable(
            extraction_payload, ["title", "description"]
        )
        for index, skill_ids in zip(fallback_indexes, extracted_skill_ids):
            fallback_skill_results[index] = [
                skill_id for skill_id in skill_ids if skill_id in valid_skill_ids
            ]

    for index, job_kwargs in enumerate(job_kwargs_batch):
        job_kwargs["source"] = _classify_import_source(
            source_skill_ids_batch[index],
            fallback_skill_results.get(index, []),
        )

    persisted_jobs = _persist_eures_jobs(job_kwargs_batch)

    job_skills: List[JobSkill] = []
    job_occupations: List[JobOccupation] = []

    for index, job_kwargs in enumerate(job_kwargs_batch):
        persisted_job = persisted_jobs.get(job_kwargs["source_id"])
        if persisted_job is None:
            continue

        skill_ids = source_skill_ids_batch[index] or fallback_skill_results.get(
            index, []
        )
        occupation_ids = source_occupation_ids_batch[index]

        job_skills.extend(
            JobSkill(job_id=persisted_job.id, skill_id=skill_id)
            for skill_id in skill_ids
        )
        job_occupations.extend(
            JobOccupation(job_id=persisted_job.id, occupation_id=occupation_id)
            for occupation_id in occupation_ids
        )

    with transaction.atomic():
        if job_skills:
            JobSkill.objects.bulk_create(job_skills, ignore_conflicts=True)
        if job_occupations:
            JobOccupation.objects.bulk_create(job_occupations, ignore_conflicts=True)

    return len(job_kwargs_batch), len(job_skills), len(job_occupations)


def _load_reclassification_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported EURES source reclassification checkpoint version.")
    if data.get("kind") not in (None, "source_reclassification"):
        raise ValueError("Checkpoint file is not for EURES source reclassification.")
    if data.get("file_path") not in (None, str(file_path)):
        raise ValueError(
            "Checkpoint file does not match the requested EURES reclassification file."
        )

    return (
        int(data.get("row_group_index", 0)),
        int(data.get("row_offset_in_group", 0)),
        int(data.get("seen", 0)),
        int(data.get("updated_jobs", 0)),
        int(data.get("classified_eures", 0)),
        int(data.get("classified_eures_escox", 0)),
        bool(data.get("completed", False)),
    )


def _write_reclassification_checkpoint(
    checkpoint_file: Path,
    *,
    file_path: Path,
    row_group_index: int,
    row_offset_in_group: int,
    seen: int,
    updated_jobs: int,
    classified_eures: int,
    classified_eures_escox: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "kind": "source_reclassification",
                "file_path": str(file_path),
                "row_group_index": row_group_index,
                "row_offset_in_group": row_offset_in_group,
                "seen": seen,
                "updated_jobs": updated_jobs,
                "classified_eures": classified_eures,
                "classified_eures_escox": classified_eures_escox,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _load_organization_backfill_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported EURES organization backfill checkpoint version.")
    if data.get("kind") not in (None, "organization_backfill"):
        raise ValueError("Checkpoint file is not for EURES organization backfill.")
    if data.get("file_path") not in (None, str(file_path)):
        raise ValueError(
            "Checkpoint file does not match the requested EURES organization backfill file."
        )

    return (
        int(data.get("row_group_index", 0)),
        int(data.get("row_offset_in_group", 0)),
        int(data.get("seen", 0)),
        int(data.get("updated_jobs", 0)),
        int(data.get("jobs_with_company", 0)),
        bool(data.get("completed", False)),
    )


def _write_organization_backfill_checkpoint(
    checkpoint_file: Path,
    *,
    file_path: Path,
    row_group_index: int,
    row_offset_in_group: int,
    seen: int,
    updated_jobs: int,
    jobs_with_company: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "kind": "organization_backfill",
                "file_path": str(file_path),
                "row_group_index": row_group_index,
                "row_offset_in_group": row_offset_in_group,
                "seen": seen,
                "updated_jobs": updated_jobs,
                "jobs_with_company": jobs_with_company,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _backfill_organization_batch(rows: Sequence[Dict[str, Any]]) -> Tuple[int, int]:
    organization_kwargs_by_source_id: Dict[str, Dict[str, Any]] = {}
    source_ids: List[str] = []
    seen_source_ids: Set[str] = set()

    for row in rows:
        source_id = _truncate(_coerce_source_id(row.get("euresId")), 255)
        if not source_id or source_id in seen_source_ids:
            continue

        seen_source_ids.add(source_id)
        source_ids.append(source_id)
        organization_kwargs = _organization_kwargs_from_row(row, source_id)
        if organization_kwargs is not None:
            organization_kwargs_by_source_id[source_id] = organization_kwargs

    if not source_ids:
        return 0, 0

    existing_jobs = _load_existing_eures_jobs(source_ids)
    if not existing_jobs:
        return 0, 0

    persisted_organizations = _persist_eures_organizations(
        list(organization_kwargs_by_source_id.values())
    )

    jobs_to_update: List[Job] = []
    jobs_with_company = 0

    for source_id in source_ids:
        job = existing_jobs.get(source_id)
        if job is None:
            continue

        target_organization = persisted_organizations.get(source_id)
        if target_organization is not None:
            jobs_with_company += 1

        if job.organization_id != getattr(target_organization, "id", None):
            job.organization = target_organization
            jobs_to_update.append(job)

    if jobs_to_update:
        Job.objects.bulk_update(jobs_to_update, ["organization"])

    return len(jobs_to_update), jobs_with_company


def backfill_eures_job_organizations(
    *,
    file_path: str | Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
) -> Dict[str, int]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            "pyarrow is required to backfill EURES organizations from parquet files."
        ) from exc

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    row_group_index = 0
    row_offset_in_group = 0
    seen = 0
    updated_jobs = 0
    jobs_with_company = 0
    checkpoint_completed = False

    if resume and checkpoint_path is not None:
        (
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_company,
            checkpoint_completed,
        ) = _load_organization_backfill_checkpoint(checkpoint_path, file_path)

    if checkpoint_completed:
        logger.info(
            "EURES organization backfill already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {
            "seen": 0,
            "updated_jobs": 0,
            "jobs_with_company": 0,
        }

    if resume and (row_group_index or row_offset_in_group):
        logger.info(
            "Resuming EURES organization backfill from checkpoint %s at row_group=%s row_offset_in_group=%s seen=%s updated_jobs=%s jobs_with_company=%s",
            checkpoint_path,
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_company,
        )
    else:
        logger.info("Starting EURES organization backfill from %s", file_path)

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
            columns=ORGANIZATION_BACKFILL_COLUMNS,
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

            updated_batch, jobs_with_company_batch = _backfill_organization_batch(
                batch_rows
            )

            seen += len(batch_rows)
            updated_jobs += updated_batch
            jobs_with_company += jobs_with_company_batch
            current_row_offset = rows_seen_in_group

            logger.info(
                "EURES organization backfill progress: row_group=%s/%s seen=%s updated_jobs=%s jobs_with_company=%s",
                current_row_group_index + 1,
                total_row_groups,
                seen,
                updated_jobs,
                jobs_with_company,
            )

            if checkpoint_path is not None:
                _write_organization_backfill_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    row_group_index=current_row_group_index,
                    row_offset_in_group=current_row_offset,
                    seen=seen,
                    updated_jobs=updated_jobs,
                    jobs_with_company=jobs_with_company,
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
        _write_organization_backfill_checkpoint(
            checkpoint_path,
            file_path=file_path,
            row_group_index=checkpoint_row_group_index,
            row_offset_in_group=checkpoint_row_offset,
            seen=seen,
            updated_jobs=updated_jobs,
            jobs_with_company=jobs_with_company,
            completed=completed,
        )

    logger.info(
        "Finished EURES organization backfill. seen=%s updated_jobs=%s jobs_with_company=%s completed=%s",
        seen,
        updated_jobs,
        jobs_with_company,
        completed,
    )

    return {
        "seen": seen,
        "updated_jobs": updated_jobs,
        "jobs_with_company": jobs_with_company,
    }


def _load_location_backfill_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported EURES location backfill checkpoint version.")
    if data.get("kind") not in (None, "location_backfill"):
        raise ValueError("Checkpoint file is not for EURES location backfill.")
    if data.get("file_path") not in (None, str(file_path)):
        raise ValueError(
            "Checkpoint file does not match the requested EURES location backfill file."
        )

    return (
        int(data.get("row_group_index", 0)),
        int(data.get("row_offset_in_group", 0)),
        int(data.get("seen", 0)),
        int(data.get("updated_jobs", 0)),
        int(data.get("jobs_with_location_code", 0)),
        int(data.get("jobs_with_location", 0)),
        bool(data.get("completed", False)),
    )


def _write_location_backfill_checkpoint(
    checkpoint_file: Path,
    *,
    file_path: Path,
    row_group_index: int,
    row_offset_in_group: int,
    seen: int,
    updated_jobs: int,
    jobs_with_location_code: int,
    jobs_with_location: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "kind": "location_backfill",
                "file_path": str(file_path),
                "row_group_index": row_group_index,
                "row_offset_in_group": row_offset_in_group,
                "seen": seen,
                "updated_jobs": updated_jobs,
                "jobs_with_location_code": jobs_with_location_code,
                "jobs_with_location": jobs_with_location,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _backfill_location_batch(rows: Sequence[Dict[str, Any]]) -> Tuple[int, int, int]:
    location_kwargs_by_source_id: Dict[str, Dict[str, Optional[str]]] = {}
    source_ids: List[str] = []
    seen_source_ids: Set[str] = set()

    for row in rows:
        source_id = _truncate(_coerce_source_id(row.get("euresId")), 255)
        if not source_id or source_id in seen_source_ids:
            continue

        seen_source_ids.add(source_id)
        source_ids.append(source_id)
        location_kwargs_by_source_id[source_id] = _job_location_kwargs_from_row(row)

    if not source_ids:
        return 0, 0, 0

    existing_jobs = _load_existing_eures_jobs(source_ids)
    if not existing_jobs:
        return 0, 0, 0

    jobs_to_update: List[Job] = []
    jobs_with_location_code = 0
    jobs_with_location = 0

    for source_id in source_ids:
        job = existing_jobs.get(source_id)
        if job is None:
            continue

        location_kwargs = location_kwargs_by_source_id[source_id]
        if location_kwargs["location_code"] is not None:
            jobs_with_location_code += 1
        if location_kwargs["location"] is not None:
            jobs_with_location += 1

        has_changes = False
        for field in LOCATION_UPDATE_FIELDS:
            if getattr(job, field) != location_kwargs[field]:
                setattr(job, field, location_kwargs[field])
                has_changes = True
        if has_changes:
            jobs_to_update.append(job)

    if jobs_to_update:
        Job.objects.bulk_update(jobs_to_update, LOCATION_UPDATE_FIELDS)

    return len(jobs_to_update), jobs_with_location_code, jobs_with_location


def backfill_eures_job_locations(
    *,
    file_path: str | Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
) -> Dict[str, int]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            "pyarrow is required to backfill EURES locations from parquet files."
        ) from exc

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    row_group_index = 0
    row_offset_in_group = 0
    seen = 0
    updated_jobs = 0
    jobs_with_location_code = 0
    jobs_with_location = 0
    checkpoint_completed = False

    if resume and checkpoint_path is not None:
        (
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_location_code,
            jobs_with_location,
            checkpoint_completed,
        ) = _load_location_backfill_checkpoint(checkpoint_path, file_path)

    if checkpoint_completed:
        logger.info(
            "EURES location backfill already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {
            "seen": 0,
            "updated_jobs": 0,
            "jobs_with_location_code": 0,
            "jobs_with_location": 0,
        }

    if resume and (row_group_index or row_offset_in_group):
        logger.info(
            "Resuming EURES location backfill from checkpoint %s at row_group=%s row_offset_in_group=%s seen=%s updated_jobs=%s jobs_with_location_code=%s jobs_with_location=%s",
            checkpoint_path,
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_location_code,
            jobs_with_location,
        )
    else:
        logger.info("Starting EURES location backfill from %s", file_path)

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
            columns=LOCATION_BACKFILL_COLUMNS,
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

            (
                updated_batch,
                jobs_with_location_code_batch,
                jobs_with_location_batch,
            ) = _backfill_location_batch(batch_rows)

            seen += len(batch_rows)
            updated_jobs += updated_batch
            jobs_with_location_code += jobs_with_location_code_batch
            jobs_with_location += jobs_with_location_batch
            current_row_offset = rows_seen_in_group

            logger.info(
                "EURES location backfill progress: row_group=%s/%s seen=%s updated_jobs=%s jobs_with_location_code=%s jobs_with_location=%s",
                current_row_group_index + 1,
                total_row_groups,
                seen,
                updated_jobs,
                jobs_with_location_code,
                jobs_with_location,
            )

            if checkpoint_path is not None:
                _write_location_backfill_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    row_group_index=current_row_group_index,
                    row_offset_in_group=current_row_offset,
                    seen=seen,
                    updated_jobs=updated_jobs,
                    jobs_with_location_code=jobs_with_location_code,
                    jobs_with_location=jobs_with_location,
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
        _write_location_backfill_checkpoint(
            checkpoint_path,
            file_path=file_path,
            row_group_index=checkpoint_row_group_index,
            row_offset_in_group=checkpoint_row_offset,
            seen=seen,
            updated_jobs=updated_jobs,
            jobs_with_location_code=jobs_with_location_code,
            jobs_with_location=jobs_with_location,
            completed=completed,
        )

    logger.info(
        "Finished EURES location backfill. seen=%s updated_jobs=%s jobs_with_location_code=%s jobs_with_location=%s completed=%s",
        seen,
        updated_jobs,
        jobs_with_location_code,
        jobs_with_location,
        completed,
    )

    return {
        "seen": seen,
        "updated_jobs": updated_jobs,
        "jobs_with_location_code": jobs_with_location_code,
        "jobs_with_location": jobs_with_location,
    }


def _load_nuts_backfill_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, int, int, bool, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, 0, 0, False, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported EURES NUTS backfill checkpoint version.")
    if data.get("kind") != "nuts_backfill":
        raise ValueError("Checkpoint file is not for EURES NUTS backfill.")
    if data.get("file_path") != str(file_path):
        raise ValueError(
            "Checkpoint file does not match the requested EURES NUTS backfill file."
        )

    return (
        int(data.get("row_group_index", 0)),
        int(data.get("row_offset_in_group", 0)),
        int(data.get("seen", 0)),
        int(data.get("updated_jobs", 0)),
        int(data.get("jobs_with_nuts", 0)),
        int(data.get("cleared_jobs", 0)),
        bool(data.get("replace_existing", False)),
        bool(data.get("completed", False)),
    )


def _write_nuts_backfill_checkpoint(
    checkpoint_file: Path,
    *,
    file_path: Path,
    row_group_index: int,
    row_offset_in_group: int,
    seen: int,
    updated_jobs: int,
    jobs_with_nuts: int,
    cleared_jobs: int,
    replace_existing: bool,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "kind": "nuts_backfill",
                "file_path": str(file_path),
                "row_group_index": row_group_index,
                "row_offset_in_group": row_offset_in_group,
                "seen": seen,
                "updated_jobs": updated_jobs,
                "jobs_with_nuts": jobs_with_nuts,
                "cleared_jobs": cleared_jobs,
                "replace_existing": replace_existing,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _backfill_nuts_batch(rows: Sequence[Dict[str, Any]]) -> Tuple[int, int]:
    nuts_kwargs_by_source_id: Dict[str, Dict[str, Optional[str]]] = {}
    source_ids: List[str] = []
    seen_source_ids: Set[str] = set()

    for row in rows:
        source_id = _truncate(_coerce_source_id(row.get("euresId")), 255)
        if not source_id or source_id in seen_source_ids:
            continue

        seen_source_ids.add(source_id)
        source_ids.append(source_id)
        location_kwargs = _job_location_kwargs_from_row(row)
        nuts_kwargs_by_source_id[source_id] = {
            field: location_kwargs[field] for field in NUTS_UPDATE_FIELDS
        }

    if not source_ids:
        return 0, 0

    existing_jobs = _load_existing_eures_jobs(source_ids)
    if not existing_jobs:
        return 0, 0

    jobs_to_update: List[Job] = []
    jobs_with_nuts = 0

    for source_id in source_ids:
        job = existing_jobs.get(source_id)
        if job is None:
            continue

        nuts_kwargs = nuts_kwargs_by_source_id[source_id]
        if not any(nuts_kwargs.values()):
            continue

        jobs_with_nuts += 1
        has_changes = False
        for field in NUTS_UPDATE_FIELDS:
            if getattr(job, field) != nuts_kwargs[field]:
                setattr(job, field, nuts_kwargs[field])
                has_changes = True
        if has_changes:
            jobs_to_update.append(job)

    if jobs_to_update:
        Job.objects.bulk_update(jobs_to_update, NUTS_UPDATE_FIELDS)

    return len(jobs_to_update), jobs_with_nuts


def backfill_eures_job_nuts(
    *,
    file_path: str | Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
    replace_existing: bool = False,
) -> Dict[str, int]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            "pyarrow is required to backfill EURES NUTS from parquet files."
        ) from exc

    if replace_existing and limit is not None:
        raise ValueError("replace_existing cannot be combined with limit.")

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    row_group_index = 0
    row_offset_in_group = 0
    seen = 0
    updated_jobs = 0
    jobs_with_nuts = 0
    cleared_jobs = 0
    checkpoint_replace_existing = False
    checkpoint_completed = False

    if resume and checkpoint_path is not None:
        (
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_nuts,
            cleared_jobs,
            checkpoint_replace_existing,
            checkpoint_completed,
        ) = _load_nuts_backfill_checkpoint(checkpoint_path, file_path)
        if checkpoint_replace_existing != replace_existing:
            raise ValueError(
                "Checkpoint replace_existing value does not match the requested run."
            )

    if checkpoint_completed:
        logger.info(
            "EURES NUTS backfill already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {
            "seen": seen,
            "updated_jobs": updated_jobs,
            "jobs_with_nuts": jobs_with_nuts,
            "cleared_jobs": cleared_jobs,
        }

    if replace_existing and not resume:
        cleared_jobs = Job.objects.filter(source__in=EURES_SOURCES).update(
            nuts1=None, nuts2=None, nuts3=None
        )
        if checkpoint_path is not None:
            _write_nuts_backfill_checkpoint(
                checkpoint_path,
                file_path=file_path,
                row_group_index=0,
                row_offset_in_group=0,
                seen=0,
                updated_jobs=0,
                jobs_with_nuts=0,
                cleared_jobs=cleared_jobs,
                replace_existing=True,
                completed=False,
            )

    if resume and (row_group_index or row_offset_in_group):
        logger.info(
            "Resuming EURES NUTS backfill from checkpoint %s at row_group=%s row_offset_in_group=%s seen=%s updated_jobs=%s jobs_with_nuts=%s cleared_jobs=%s",
            checkpoint_path,
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_nuts,
            cleared_jobs,
        )
    else:
        logger.info("Starting EURES NUTS backfill from %s", file_path)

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
            columns=NUTS_BACKFILL_COLUMNS,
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

            updated_batch, jobs_with_nuts_batch = _backfill_nuts_batch(batch_rows)

            seen += len(batch_rows)
            updated_jobs += updated_batch
            jobs_with_nuts += jobs_with_nuts_batch
            current_row_offset = rows_seen_in_group

            logger.info(
                "EURES NUTS backfill progress: row_group=%s/%s seen=%s updated_jobs=%s jobs_with_nuts=%s cleared_jobs=%s",
                current_row_group_index + 1,
                total_row_groups,
                seen,
                updated_jobs,
                jobs_with_nuts,
                cleared_jobs,
            )

            if checkpoint_path is not None:
                _write_nuts_backfill_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    row_group_index=current_row_group_index,
                    row_offset_in_group=current_row_offset,
                    seen=seen,
                    updated_jobs=updated_jobs,
                    jobs_with_nuts=jobs_with_nuts,
                    cleared_jobs=cleared_jobs,
                    replace_existing=replace_existing,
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
        _write_nuts_backfill_checkpoint(
            checkpoint_path,
            file_path=file_path,
            row_group_index=checkpoint_row_group_index,
            row_offset_in_group=checkpoint_row_offset,
            seen=seen,
            updated_jobs=updated_jobs,
            jobs_with_nuts=jobs_with_nuts,
            cleared_jobs=cleared_jobs,
            replace_existing=replace_existing,
            completed=completed,
        )

    logger.info(
        "Finished EURES NUTS backfill. seen=%s updated_jobs=%s jobs_with_nuts=%s cleared_jobs=%s completed=%s",
        seen,
        updated_jobs,
        jobs_with_nuts,
        cleared_jobs,
        completed,
    )

    return {
        "seen": seen,
        "updated_jobs": updated_jobs,
        "jobs_with_nuts": jobs_with_nuts,
        "cleared_jobs": cleared_jobs,
    }


def _load_upload_date_backfill_checkpoint(
    checkpoint_file: Path, file_path: Path
) -> Tuple[int, int, int, int, int, bool]:
    if not checkpoint_file.exists():
        return 0, 0, 0, 0, 0, False

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported EURES upload date backfill checkpoint version.")
    if data.get("kind") not in (None, "upload_date_backfill"):
        raise ValueError("Checkpoint file is not for EURES upload date backfill.")
    if data.get("file_path") not in (None, str(file_path)):
        raise ValueError(
            "Checkpoint file does not match the requested EURES upload date backfill file."
        )

    return (
        int(data.get("row_group_index", 0)),
        int(data.get("row_offset_in_group", 0)),
        int(data.get("seen", 0)),
        int(data.get("updated_jobs", 0)),
        int(data.get("jobs_with_update_date", 0)),
        bool(data.get("completed", False)),
    )


def _write_upload_date_backfill_checkpoint(
    checkpoint_file: Path,
    *,
    file_path: Path,
    row_group_index: int,
    row_offset_in_group: int,
    seen: int,
    updated_jobs: int,
    jobs_with_update_date: int,
    completed: bool,
) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(
            {
                "version": CHECKPOINT_VERSION,
                "kind": "upload_date_backfill",
                "file_path": str(file_path),
                "row_group_index": row_group_index,
                "row_offset_in_group": row_offset_in_group,
                "seen": seen,
                "updated_jobs": updated_jobs,
                "jobs_with_update_date": jobs_with_update_date,
                "completed": completed,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _backfill_upload_date_batch(rows: Sequence[Dict[str, Any]]) -> Tuple[int, int]:
    upload_dates_by_source_id: Dict[str, date] = {}
    source_ids: List[str] = []
    seen_source_ids: Set[str] = set()

    for row in rows:
        source_id = _truncate(_coerce_source_id(row.get("euresId")), 255)
        if not source_id or source_id in seen_source_ids:
            continue

        upload_date = _parse_date(row.get("updateDate"))
        if upload_date is None:
            continue

        seen_source_ids.add(source_id)
        source_ids.append(source_id)
        upload_dates_by_source_id[source_id] = upload_date

    if not source_ids:
        return 0, 0

    existing_jobs = _load_existing_eures_jobs(source_ids)
    if not existing_jobs:
        return 0, 0

    jobs_to_update: List[Job] = []
    jobs_with_update_date = 0

    for source_id in source_ids:
        job = existing_jobs.get(source_id)
        if job is None:
            continue

        upload_date = upload_dates_by_source_id[source_id]
        jobs_with_update_date += 1
        if job.upload_date != upload_date:
            job.upload_date = upload_date
            jobs_to_update.append(job)

    if jobs_to_update:
        Job.objects.bulk_update(jobs_to_update, ["upload_date"])

    return len(jobs_to_update), jobs_with_update_date


def backfill_eures_upload_dates(
    *,
    file_path: str | Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
) -> Dict[str, int]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            "pyarrow is required to backfill EURES upload dates from parquet files."
        ) from exc

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    row_group_index = 0
    row_offset_in_group = 0
    seen = 0
    updated_jobs = 0
    jobs_with_update_date = 0
    checkpoint_completed = False

    if resume and checkpoint_path is not None:
        (
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_update_date,
            checkpoint_completed,
        ) = _load_upload_date_backfill_checkpoint(checkpoint_path, file_path)

    if checkpoint_completed:
        logger.info(
            "EURES upload date backfill already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {
            "seen": 0,
            "updated_jobs": 0,
            "jobs_with_update_date": 0,
        }

    if resume and (row_group_index or row_offset_in_group):
        logger.info(
            "Resuming EURES upload date backfill from checkpoint %s at row_group=%s row_offset_in_group=%s seen=%s updated_jobs=%s jobs_with_update_date=%s",
            checkpoint_path,
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            jobs_with_update_date,
        )
    else:
        logger.info("Starting EURES upload date backfill from %s", file_path)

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
            columns=UPLOAD_DATE_BACKFILL_COLUMNS,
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

            updated_batch, jobs_with_update_date_batch = _backfill_upload_date_batch(
                batch_rows
            )

            seen += len(batch_rows)
            updated_jobs += updated_batch
            jobs_with_update_date += jobs_with_update_date_batch
            current_row_offset = rows_seen_in_group

            logger.info(
                "EURES upload date backfill progress: row_group=%s/%s seen=%s updated_jobs=%s jobs_with_update_date=%s",
                current_row_group_index + 1,
                total_row_groups,
                seen,
                updated_jobs,
                jobs_with_update_date,
            )

            if checkpoint_path is not None:
                _write_upload_date_backfill_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    row_group_index=current_row_group_index,
                    row_offset_in_group=current_row_offset,
                    seen=seen,
                    updated_jobs=updated_jobs,
                    jobs_with_update_date=jobs_with_update_date,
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
        _write_upload_date_backfill_checkpoint(
            checkpoint_path,
            file_path=file_path,
            row_group_index=checkpoint_row_group_index,
            row_offset_in_group=checkpoint_row_offset,
            seen=seen,
            updated_jobs=updated_jobs,
            jobs_with_update_date=jobs_with_update_date,
            completed=completed,
        )

    logger.info(
        "Finished EURES upload date backfill. seen=%s updated_jobs=%s jobs_with_update_date=%s completed=%s",
        seen,
        updated_jobs,
        jobs_with_update_date,
        completed,
    )

    return {
        "seen": seen,
        "updated_jobs": updated_jobs,
        "jobs_with_update_date": jobs_with_update_date,
    }


def _reclassify_batch(
    rows: Sequence[Dict[str, Any]],
    *,
    valid_skill_ids: Set[str],
    skill_label_map: Dict[str, str],
) -> Tuple[int, int, int]:
    row_source_skills_by_source_id: Dict[str, List[str]] = {}

    for row in rows:
        source_id = _truncate(_coerce_source_id(row.get("euresId")), 255)
        if not source_id or source_id in row_source_skills_by_source_id:
            continue

        row_source_skills_by_source_id[source_id] = _extract_source_ids(
            row.get("profile_skills"),
            uri_prefix=SKILL_URI_PREFIX,
            valid_ids=valid_skill_ids,
            label_map=skill_label_map,
        )

    if not row_source_skills_by_source_id:
        return 0, 0, 0

    existing_jobs = _load_existing_eures_jobs(list(row_source_skills_by_source_id))
    if not existing_jobs:
        return 0, 0, 0

    jobs_with_skills = set(
        JobSkill.objects.filter(job_id__in=[job.id for job in existing_jobs.values()])
        .values_list("job_id", flat=True)
        .distinct()
    )

    jobs_to_update: List[Job] = []
    classified_eures = 0
    classified_eures_escox = 0

    for source_id, source_skill_ids in row_source_skills_by_source_id.items():
        job = existing_jobs.get(source_id)
        if job is None:
            continue

        target_source = _classify_existing_source(
            source_skill_ids, job.id in jobs_with_skills
        )
        if target_source == SOURCE:
            classified_eures += 1
        else:
            classified_eures_escox += 1

        if job.source != target_source:
            job.source = target_source
            jobs_to_update.append(job)

    if jobs_to_update:
        Job.objects.bulk_update(jobs_to_update, ["source"])

    return len(jobs_to_update), classified_eures, classified_eures_escox


def import_eures_jobs(
    *,
    file_path: str | Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
    extract_missing_skills: bool = True,
) -> Dict[str, int]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            "pyarrow is required to import EURES parquet files."
        ) from exc

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    row_group_index = 0
    row_offset_in_group = 0
    seen = 0
    processed = 0
    skill_links_attempted = 0
    occupation_links_attempted = 0
    checkpoint_completed = False

    if resume and checkpoint_path is not None:
        (
            row_group_index,
            row_offset_in_group,
            seen,
            processed,
            skill_links_attempted,
            occupation_links_attempted,
            checkpoint_completed,
        ) = _load_checkpoint(checkpoint_path, file_path)

    if checkpoint_completed:
        logger.info(
            "EURES import already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {
            "seen": 0,
            "processed": 0,
            "skill_links_attempted": 0,
            "occupation_links_attempted": 0,
        }

    if resume and (row_group_index or row_offset_in_group):
        logger.info(
            "Resuming EURES import from checkpoint %s at row_group=%s row_offset_in_group=%s seen=%s processed=%s",
            checkpoint_path,
            row_group_index,
            row_offset_in_group,
            seen,
            processed,
        )
    else:
        logger.info("Starting EURES job import from %s", file_path)

    parquet_file = pq.ParquetFile(file_path)
    valid_skill_ids = set(EscoSkill.objects.values_list("id", flat=True))
    valid_occupation_ids = set(IscoOccupation.objects.values_list("id", flat=True))
    skill_label_map = _build_unique_label_map(EscoSkill, alt_field="alternative_labels")
    occupation_label_map = _build_unique_label_map(
        IscoOccupation, alt_field="alternative_labels"
    )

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

            processed_batch, skill_links_batch, occupation_links_batch = _upsert_batch(
                batch_rows,
                valid_skill_ids=valid_skill_ids,
                valid_occupation_ids=valid_occupation_ids,
                skill_label_map=skill_label_map,
                occupation_label_map=occupation_label_map,
                extract_missing_skills=extract_missing_skills,
            )

            seen += len(batch_rows)
            processed += processed_batch
            skill_links_attempted += skill_links_batch
            occupation_links_attempted += occupation_links_batch
            current_row_offset = rows_seen_in_group

            logger.info(
                "EURES import progress: row_group=%s/%s seen=%s processed=%s skill_links_attempted=%s occupation_links_attempted=%s",
                current_row_group_index + 1,
                total_row_groups,
                seen,
                processed,
                skill_links_attempted,
                occupation_links_attempted,
            )

            if checkpoint_path is not None:
                _write_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    row_group_index=current_row_group_index,
                    row_offset_in_group=current_row_offset,
                    seen=seen,
                    processed=processed,
                    skill_links_attempted=skill_links_attempted,
                    occupation_links_attempted=occupation_links_attempted,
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
            processed=processed,
            skill_links_attempted=skill_links_attempted,
            occupation_links_attempted=occupation_links_attempted,
            completed=completed,
        )

    logger.info(
        "Finished EURES import. seen=%s processed=%s skill_links_attempted=%s occupation_links_attempted=%s completed=%s",
        seen,
        processed,
        skill_links_attempted,
        occupation_links_attempted,
        completed,
    )

    return {
        "seen": seen,
        "processed": processed,
        "skill_links_attempted": skill_links_attempted,
        "occupation_links_attempted": occupation_links_attempted,
    }


def reclassify_eures_job_sources(
    *,
    file_path: str | Path,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
) -> Dict[str, int]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            "pyarrow is required to reclassify EURES parquet files."
        ) from exc

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    row_group_index = 0
    row_offset_in_group = 0
    seen = 0
    updated_jobs = 0
    classified_eures = 0
    classified_eures_escox = 0
    checkpoint_completed = False

    if resume and checkpoint_path is not None:
        (
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
            classified_eures,
            classified_eures_escox,
            checkpoint_completed,
        ) = _load_reclassification_checkpoint(checkpoint_path, file_path)

    if checkpoint_completed:
        logger.info(
            "EURES source reclassification already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        return {
            "seen": 0,
            "updated_jobs": 0,
            "classified_eures": 0,
            "classified_eures_escox": 0,
        }

    if resume and (row_group_index or row_offset_in_group):
        logger.info(
            "Resuming EURES source reclassification from checkpoint %s at row_group=%s row_offset_in_group=%s seen=%s updated_jobs=%s",
            checkpoint_path,
            row_group_index,
            row_offset_in_group,
            seen,
            updated_jobs,
        )
    else:
        logger.info("Starting EURES source reclassification from %s", file_path)

    parquet_file = pq.ParquetFile(file_path)
    valid_skill_ids = set(EscoSkill.objects.values_list("id", flat=True))
    skill_label_map = _build_unique_label_map(EscoSkill, alt_field="alternative_labels")

    total_row_groups = parquet_file.metadata.num_row_groups
    current_row_group_index = row_group_index
    current_row_offset = row_offset_in_group
    stopped_early = False

    for current_row_group_index in range(row_group_index, total_row_groups):
        rows_seen_in_group = 0
        for record_batch in parquet_file.iter_batches(
            batch_size=batch_size,
            row_groups=[current_row_group_index],
            columns=RECLASSIFICATION_COLUMNS,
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

            updated_batch, eures_batch, eures_escox_batch = _reclassify_batch(
                batch_rows,
                valid_skill_ids=valid_skill_ids,
                skill_label_map=skill_label_map,
            )

            seen += len(batch_rows)
            updated_jobs += updated_batch
            classified_eures += eures_batch
            classified_eures_escox += eures_escox_batch
            current_row_offset = rows_seen_in_group

            logger.info(
                "EURES source reclassification progress: row_group=%s/%s seen=%s updated_jobs=%s classified_eures=%s classified_eures_escox=%s",
                current_row_group_index + 1,
                total_row_groups,
                seen,
                updated_jobs,
                classified_eures,
                classified_eures_escox,
            )

            if checkpoint_path is not None:
                _write_reclassification_checkpoint(
                    checkpoint_path,
                    file_path=file_path,
                    row_group_index=current_row_group_index,
                    row_offset_in_group=current_row_offset,
                    seen=seen,
                    updated_jobs=updated_jobs,
                    classified_eures=classified_eures,
                    classified_eures_escox=classified_eures_escox,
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
        _write_reclassification_checkpoint(
            checkpoint_path,
            file_path=file_path,
            row_group_index=checkpoint_row_group_index,
            row_offset_in_group=checkpoint_row_offset,
            seen=seen,
            updated_jobs=updated_jobs,
            classified_eures=classified_eures,
            classified_eures_escox=classified_eures_escox,
            completed=completed,
        )

    logger.info(
        "Finished EURES source reclassification. seen=%s updated_jobs=%s classified_eures=%s classified_eures_escox=%s completed=%s",
        seen,
        updated_jobs,
        classified_eures,
        classified_eures_escox,
        completed,
    )

    return {
        "seen": seen,
        "updated_jobs": updated_jobs,
        "classified_eures": classified_eures,
        "classified_eures_escox": classified_eures_escox,
    }
