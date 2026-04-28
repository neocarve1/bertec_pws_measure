from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .app_config import ConditionFlag


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def base_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def default_results_dir() -> Path:
    return base_dir() / "results"


StorageRoot = Optional[Union[Path, str]]


def results_dir(root: StorageRoot = None) -> Path:
    path = Path(root) if root is not None else default_results_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_subject_slug(subject_name: str) -> str:
    cleaned = "".join(
        char if char.isalnum() or char in ("-", "_") else "_"
        for char in subject_name.strip()
    ).strip("_")
    return cleaned or "unnamed_subject"


def subject_record_path(subject_name: str, root: StorageRoot = None) -> Path:
    return results_dir(root) / f"{safe_subject_slug(subject_name)}_pws.json"


def empty_subject_record(subject_name: str) -> Dict[str, Any]:
    return {
        "subject_name": subject_name.strip() or "unnamed_subject",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "pws": {},
        "runs": [],
    }


def load_subject_record(subject_name: str, root: StorageRoot = None) -> Dict[str, Any]:
    path = subject_record_path(subject_name, root)
    if not path.exists():
        return empty_subject_record(subject_name)
    record = load_subject_record_from_path(path)
    record.setdefault("subject_name", subject_name.strip() or "unnamed_subject")
    record.setdefault("pws", {})
    record.setdefault("runs", [])
    return record


def load_subject_record_from_path(path: Union[Path, str]) -> Dict[str, Any]:
    record_path = Path(path)
    with record_path.open("r", encoding="utf-8") as handle:
        record = json.load(handle)
    record.setdefault("subject_name", record_path.stem.removesuffix("_pws"))
    record.setdefault("pws", {})
    record.setdefault("runs", [])
    return record


def save_subject_record(record: Dict[str, Any], root: StorageRoot = None) -> Path:
    record["updated_at"] = now_iso()
    path = subject_record_path(str(record.get("subject_name", "")), root)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2)
    return path


def update_pws(
    record: Dict[str, Any],
    flag: ConditionFlag,
    speed_mps: float,
    selections: List[Dict[str, Any]],
    root: StorageRoot = None,
) -> Path:
    record.setdefault("pws", {})
    record["pws"][flag.value] = {
        "speed_mps": round(speed_mps, 4),
        "updated_at": now_iso(),
        "selections": selections,
    }
    return save_subject_record(record, root)


def append_run(
    record: Dict[str, Any],
    flag: ConditionFlag,
    speed_mps: float,
    acceleration_mps2: float,
    planned_duration_s: int,
    actual_duration_s: int,
    completed: bool,
    root: StorageRoot = None,
) -> Path:
    record.setdefault("runs", [])
    record["runs"].append(
        {
            "condition": flag.value,
            "speed_mps": round(speed_mps, 4),
            "acceleration_mps2": round(acceleration_mps2, 4),
            "planned_duration_s": planned_duration_s,
            "actual_duration_s": actual_duration_s,
            "completed": completed,
            "finished_at": now_iso(),
        }
    )
    return save_subject_record(record, root)
