import json
import logging
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET

from django.db import connection
from django.db.models import Q

from api.models import (
    IscoOccupation,
    JobOccupation,
    JobSector,
    NaceSector,
    Profile,
    ProfileSector,
)
from api.tasks.revelio_occupation_uris import _normalize_occupation_uris


logger = logging.getLogger(__name__)

CHECKPOINT_VERSION = 1
CHECKPOINT_KIND = "nace_sector_backfill"
TARGETS = {"all", "jobs", "profiles"}
PHASE_JOBS = "jobs"
PHASE_PROFILES = "profiles"
PHASE_COMPLETED = "completed"
LEGACY_MAPPING_HEADERS = frozenset(
    {"occupation", "nace_lvl1", "nace_lvl1_label", "nace_lvl2", "nace_lvl2_label"}
)
EURES_MAPPING_HEADERS = frozenset({"ESCO URI", "NACE code", "NACE title"})
SUPPORTED_MAPPING_HEADERS = (EURES_MAPPING_HEADERS, LEGACY_MAPPING_HEADERS)

XLSX_NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


@dataclass(frozen=True)
class SectorRecord:
    id: str
    code: str
    label: str
    level: int


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).strip().split())


def _normalize_match_text(value: Any) -> str:
    return _normalize_text(value).casefold()


def _column_index(cell_reference: str) -> int:
    letters = ""
    for char in cell_reference:
        if char.isalpha():
            letters += char.upper()
        else:
            break

    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _text_from_node(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return "".join(node.itertext())


def _xlsx_cell_value(
    cell: ET.Element,
    shared_strings: Sequence[str],
) -> str:
    cell_type = cell.attrib.get("t")
    value_node = cell.find("main:v", XLSX_NS)

    if cell_type == "s" and value_node is not None:
        return shared_strings[int(value_node.text or 0)]
    if cell_type == "inlineStr":
        return _text_from_node(cell.find("main:is", XLSX_NS))

    return value_node.text if value_node is not None and value_node.text else ""


def _parsed_rows_from_sheet(
    sheet_root: ET.Element,
    shared_strings: Sequence[str],
) -> List[List[str]]:
    parsed_rows: List[List[str]] = []
    for row in sheet_root.findall("main:sheetData/main:row", XLSX_NS):
        values: List[str] = []
        for cell in row.findall("main:c", XLSX_NS):
            cell_ref = cell.attrib.get("r", "")
            column_index = _column_index(cell_ref)
            while len(values) <= column_index:
                values.append("")
            values[column_index] = _normalize_text(
                _xlsx_cell_value(cell, shared_strings)
            )
        parsed_rows.append(values)
    return parsed_rows


def _rows_from_parsed_rows(
    parsed_rows: Sequence[Sequence[str]],
) -> List[Dict[str, str]]:
    if not parsed_rows:
        return []

    headers = parsed_rows[0]
    rows: List[Dict[str, str]] = []
    for parsed_row in parsed_rows[1:]:
        rows.append(
            {
                header: parsed_row[index] if index < len(parsed_row) else ""
                for index, header in enumerate(headers)
                if header
            }
        )

    return rows


def _read_xlsx_rows(file_path: Path) -> List[Dict[str, str]]:
    with zipfile.ZipFile(file_path) as archive:
        names = archive.namelist()
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names:
            shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(item.itertext())
                for item in shared_root.findall("main:si", XLSX_NS)
            ]

        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_map = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}
        sheets = workbook.findall("main:sheets/main:sheet", XLSX_NS)
        if not sheets:
            raise ValueError("The NACE mapping workbook has no sheets.")

        for sheet in sheets:
            relationship_id = sheet.attrib[
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            ]
            sheet_target = rel_map[relationship_id].lstrip("/")
            sheet_path = (
                sheet_target
                if sheet_target.startswith("xl/")
                else f"xl/{sheet_target}"
            )
            sheet_root = ET.fromstring(archive.read(sheet_path))
            parsed_rows = _parsed_rows_from_sheet(sheet_root, shared_strings)
            if not parsed_rows:
                continue

            headers = set(parsed_rows[0])
            if any(required.issubset(headers) for required in SUPPORTED_MAPPING_HEADERS):
                return _rows_from_parsed_rows(parsed_rows)

    supported_headers = " or ".join(
        ", ".join(sorted(headers)) for headers in SUPPORTED_MAPPING_HEADERS
    )
    raise ValueError(
        "The NACE mapping workbook does not contain a supported mapping sheet. "
        f"Expected headers: {supported_headers}."
    )


def _sector_id(level: int, code: str, label: str) -> str:
    value = code or label
    return f"nace-lvl{level}:{value}"


def _nace_level_from_code(code: str) -> int:
    code = _normalize_text(code).upper()
    if not code:
        return 0

    if "." in code:
        suffix = "".join(code.split(".", 1)[1].split("."))
        return 4 if len(suffix) >= 2 else 3

    remainder = code[1:] if code[0].isalpha() else code
    return 2 if any(char.isdigit() for char in remainder) else 1


def load_nace_sector_mapping(
    file_path: str | Path,
) -> Tuple[Dict[str, List[str]], Dict[str, SectorRecord]]:
    rows = _read_xlsx_rows(Path(file_path))
    sectors_by_occupation: Dict[str, List[str]] = {}
    sector_records: Dict[str, SectorRecord] = {}

    for row in rows:
        if "ESCO URI" in row:
            occupation_uri = _normalize_text(row.get("ESCO URI"))
            code = _normalize_text(row.get("NACE code"))
            label = _normalize_text(row.get("NACE title"))
            if not occupation_uri or not label:
                continue

            level = _nace_level_from_code(code)
            sector_id = _sector_id(level, code, label)
            sector_records[sector_id] = SectorRecord(
                id=sector_id,
                code=code,
                label=label,
                level=level,
            )
            sectors_by_occupation.setdefault(occupation_uri, [])
            if sector_id not in sectors_by_occupation[occupation_uri]:
                sectors_by_occupation[occupation_uri].append(sector_id)
            continue

        occupation_uri = _normalize_text(row.get("occupation"))
        if not occupation_uri:
            continue

        for level in (1, 2):
            code = _normalize_text(row.get(f"nace_lvl{level}"))
            label = _normalize_text(row.get(f"nace_lvl{level}_label"))
            if not label:
                continue

            sector_id = _sector_id(level, code, label)
            sector_records[sector_id] = SectorRecord(
                id=sector_id,
                code=code,
                label=label,
                level=level,
            )
            sectors_by_occupation.setdefault(occupation_uri, [])
            if sector_id not in sectors_by_occupation[occupation_uri]:
                sectors_by_occupation[occupation_uri].append(sector_id)

    return sectors_by_occupation, sector_records


def _replace_existing_sector_data(target: str) -> None:
    models = []
    if target in ("all", "jobs"):
        models.append(JobSector)
    if target in ("all", "profiles"):
        models.append(ProfileSector)
    if target == "all":
        models.append(NaceSector)

    if not models:
        return

    table_names = ", ".join(
        connection.ops.quote_name(model._meta.db_table) for model in models
    )
    with connection.cursor() as cursor:
        cursor.execute(f"TRUNCATE TABLE {table_names} RESTART IDENTITY")


def _upsert_sectors(sector_records: Dict[str, SectorRecord]) -> int:
    for sector in sector_records.values():
        NaceSector.objects.update_or_create(
            id=sector.id,
            defaults={
                "code": sector.code,
                "label": sector.label,
                "level": sector.level,
            },
        )
    return len(sector_records)


def _build_occupation_text_map(
    occupation_uris: Sequence[str],
) -> Dict[str, List[str]]:
    text_map: Dict[str, List[str]] = {}
    occupations = IscoOccupation.objects.filter(id__in=occupation_uris).values_list(
        "id", "label", "alternative_labels"
    )

    for occupation_id, label, alternative_labels in occupations.iterator(
        chunk_size=1000
    ):
        labels = [label, *(alternative_labels or [])]
        for item in labels:
            key = _normalize_match_text(item)
            if not key:
                continue
            text_map.setdefault(key, [])
            if occupation_id not in text_map[key]:
                text_map[key].append(occupation_id)

    return text_map


def _sector_ids_for_occupation_uris(
    occupation_uris: Sequence[str],
    sectors_by_occupation: Dict[str, List[str]],
) -> List[str]:
    sector_ids: List[str] = []
    seen: set[str] = set()

    for occupation_uri in occupation_uris:
        for sector_id in sectors_by_occupation.get(occupation_uri, []):
            if sector_id in seen:
                continue
            seen.add(sector_id)
            sector_ids.append(sector_id)

    return sector_ids


def _occupation_uris_for_profile(
    occupation_uris: Any,
    occupation: Any,
    occupation_text_map: Dict[str, List[str]],
) -> List[str]:
    uris = _normalize_occupation_uris(occupation_uris)
    text_key = _normalize_match_text(occupation)
    if text_key:
        for uri in occupation_text_map.get(text_key, []):
            if uri not in uris:
                uris.append(uri)
    return uris


def _backfill_job_sector_batch(
    rows: Sequence[Tuple[int, int, str]],
    sectors_by_occupation: Dict[str, List[str]],
) -> Tuple[int, int]:
    links: List[JobSector] = []
    jobs_with_sectors: set[int] = set()

    for _, job_id, occupation_id in rows:
        sector_ids = _sector_ids_for_occupation_uris(
            [occupation_id], sectors_by_occupation
        )
        if not sector_ids:
            continue

        jobs_with_sectors.add(job_id)
        for sector_id in sector_ids:
            links.append(JobSector(job_id=job_id, sector_id=sector_id))

    if links:
        JobSector.objects.bulk_create(links, batch_size=5000, ignore_conflicts=True)

    return len(links), len(jobs_with_sectors)


def _backfill_profile_sector_batch(
    rows: Sequence[Tuple[int, Any, Optional[str]]],
    sectors_by_occupation: Dict[str, List[str]],
    occupation_text_map: Dict[str, List[str]],
) -> Tuple[int, int]:
    links: List[ProfileSector] = []
    profiles_with_sectors: set[int] = set()

    for profile_id, occupation_uris, occupation in rows:
        uris = _occupation_uris_for_profile(
            occupation_uris, occupation, occupation_text_map
        )
        sector_ids = _sector_ids_for_occupation_uris(uris, sectors_by_occupation)
        if not sector_ids:
            continue

        profiles_with_sectors.add(profile_id)
        for sector_id in sector_ids:
            links.append(ProfileSector(profile_id=profile_id, sector_id=sector_id))

    if links:
        ProfileSector.objects.bulk_create(links, batch_size=5000, ignore_conflicts=True)

    return len(links), len(profiles_with_sectors)


def _initial_phase(target: str) -> str:
    if target in ("all", "jobs"):
        return PHASE_JOBS
    return PHASE_PROFILES


def _initial_state(file_path: Path, target: str) -> Dict[str, Any]:
    return {
        "version": CHECKPOINT_VERSION,
        "kind": CHECKPOINT_KIND,
        "file_path": str(file_path),
        "target": target,
        "phase": _initial_phase(target),
        "job_occupation_last_id": 0,
        "profile_last_id": 0,
        "seen_job_occupations": 0,
        "seen_profiles": 0,
        "job_sector_links": 0,
        "profile_sector_links": 0,
        "jobs_with_sectors": 0,
        "profiles_with_sectors": 0,
        "replace_existing": False,
        "completed": False,
    }


def _load_checkpoint(
    checkpoint_file: Path, file_path: Path, target: str
) -> Dict[str, Any]:
    if not checkpoint_file.exists():
        return _initial_state(file_path, target)

    data = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    if data.get("version") != CHECKPOINT_VERSION:
        raise ValueError("Unsupported NACE sector checkpoint version.")
    if data.get("kind") != CHECKPOINT_KIND:
        raise ValueError("Checkpoint file is not for NACE sector backfill.")
    if data.get("file_path") != str(file_path):
        raise ValueError("Checkpoint file does not match the requested mapping file.")
    if data.get("target") != target:
        raise ValueError("Checkpoint target does not match the requested target.")

    return {**_initial_state(file_path, target), **data}


def _write_checkpoint(checkpoint_file: Path, state: Dict[str, Any]) -> None:
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = checkpoint_file.with_name(f"{checkpoint_file.name}.tmp")
    tmp_file.write_text(
        json.dumps(state, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    tmp_file.replace(checkpoint_file)


def _seen_total(state: Dict[str, Any]) -> int:
    return int(state["seen_job_occupations"]) + int(state["seen_profiles"])


def _remaining_limit(limit: Optional[int], state: Dict[str, Any]) -> Optional[int]:
    if limit is None:
        return None
    return max(limit - _seen_total(state), 0)


def backfill_nace_sectors(
    *,
    file_path: str | Path,
    target: str = "all",
    batch_size: int = 1000,
    limit: Optional[int] = None,
    checkpoint_file: str | Path | None = None,
    resume: bool = False,
    replace_existing: bool = False,
) -> Dict[str, int | str | bool]:
    if target not in TARGETS:
        raise ValueError(f"Unsupported target: {target}")
    if replace_existing and limit is not None:
        raise ValueError("replace_existing cannot be combined with limit.")

    file_path = Path(file_path)
    checkpoint_path = Path(checkpoint_file) if checkpoint_file is not None else None

    if resume and checkpoint_path is None:
        raise ValueError("Resume requires a checkpoint file.")

    if resume and checkpoint_path is not None:
        state = _load_checkpoint(checkpoint_path, file_path, target)
    else:
        state = _initial_state(file_path, target)

    if resume and bool(state.get("replace_existing")) != replace_existing:
        raise ValueError(
            "Checkpoint replace_existing value does not match the requested run."
        )

    sectors_by_occupation, sector_records = load_nace_sector_mapping(file_path)
    if replace_existing and not resume:
        state["replace_existing"] = True
        _replace_existing_sector_data(target)
        if checkpoint_path is not None:
            _write_checkpoint(checkpoint_path, state)

    upserted_sectors = _upsert_sectors(sector_records)
    occupation_text_map = _build_occupation_text_map(list(sectors_by_occupation))

    if state["completed"]:
        logger.info(
            "NACE sector backfill already completed according to %s; nothing to do.",
            checkpoint_path,
        )
        state["upserted_sectors"] = upserted_sectors
        return state

    logger.info(
        "Starting NACE sector backfill target=%s phase=%s mapping_occupations=%s sectors=%s",
        target,
        state["phase"],
        len(sectors_by_occupation),
        len(sector_records),
    )

    if state["phase"] == PHASE_JOBS and target in ("all", "jobs"):
        occupation_ids = list(sectors_by_occupation)
        while True:
            remaining = _remaining_limit(limit, state)
            if remaining == 0:
                break
            current_batch_size = min(batch_size, remaining or batch_size)
            rows = list(
                JobOccupation.objects.filter(
                    id__gt=state["job_occupation_last_id"],
                    occupation_id__in=occupation_ids,
                )
                .order_by("id")
                .values_list("id", "job_id", "occupation_id")[:current_batch_size]
            )
            if not rows:
                state["phase"] = PHASE_PROFILES if target == "all" else PHASE_COMPLETED
                break

            link_count, jobs_with_sectors = _backfill_job_sector_batch(
                rows, sectors_by_occupation
            )
            state["job_occupation_last_id"] = rows[-1][0]
            state["seen_job_occupations"] += len(rows)
            state["job_sector_links"] += link_count
            state["jobs_with_sectors"] += jobs_with_sectors

            logger.info(
                "NACE job sector backfill progress: seen_job_occupations=%s job_sector_links=%s jobs_with_sectors=%s last_id=%s",
                state["seen_job_occupations"],
                state["job_sector_links"],
                state["jobs_with_sectors"],
                state["job_occupation_last_id"],
            )
            if checkpoint_path is not None:
                _write_checkpoint(checkpoint_path, state)

        if (
            state["phase"] == PHASE_JOBS
            and limit is not None
            and _seen_total(state) >= limit
        ):
            state["upserted_sectors"] = upserted_sectors
            if checkpoint_path is not None:
                _write_checkpoint(checkpoint_path, state)
            return state

    if state["phase"] == PHASE_PROFILES and target in ("all", "profiles"):
        profile_filter = Q(occupation_uris__isnull=False) | (
            Q(occupation__isnull=False) & ~Q(occupation="")
        )
        while True:
            remaining = _remaining_limit(limit, state)
            if remaining == 0:
                break
            current_batch_size = min(batch_size, remaining or batch_size)
            rows = list(
                Profile.objects.filter(id__gt=state["profile_last_id"])
                .filter(profile_filter)
                .order_by("id")
                .values_list("id", "occupation_uris", "occupation")[
                    :current_batch_size
                ]
            )
            if not rows:
                state["phase"] = PHASE_COMPLETED
                break

            link_count, profiles_with_sectors = _backfill_profile_sector_batch(
                rows, sectors_by_occupation, occupation_text_map
            )
            state["profile_last_id"] = rows[-1][0]
            state["seen_profiles"] += len(rows)
            state["profile_sector_links"] += link_count
            state["profiles_with_sectors"] += profiles_with_sectors

            logger.info(
                "NACE profile sector backfill progress: seen_profiles=%s profile_sector_links=%s profiles_with_sectors=%s last_id=%s",
                state["seen_profiles"],
                state["profile_sector_links"],
                state["profiles_with_sectors"],
                state["profile_last_id"],
            )
            if checkpoint_path is not None:
                _write_checkpoint(checkpoint_path, state)

    state["completed"] = state["phase"] == PHASE_COMPLETED
    state["upserted_sectors"] = upserted_sectors

    if checkpoint_path is not None:
        _write_checkpoint(checkpoint_path, state)

    logger.info(
        "Finished NACE sector backfill. target=%s phase=%s completed=%s seen_job_occupations=%s seen_profiles=%s job_sector_links=%s profile_sector_links=%s",
        target,
        state["phase"],
        state["completed"],
        state["seen_job_occupations"],
        state["seen_profiles"],
        state["job_sector_links"],
        state["profile_sector_links"],
    )

    return state
