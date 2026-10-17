"""Problems and reports produced by the TM4 importer."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

__all__ = ["Problem", "PlanReport", "ImportResult", "Severity", "Code"]


class Severity:
    ERROR = "error"  # the item is not imported
    WARNING = "warning"  # imported, but something is missing or was changed
    INFO = "info"


class Code:
    CORRUPT_JSON = "corrupt_json"
    MISSING_WORK_FILE = "missing_work_file"
    MISSING_PUBLISH_FILE = "missing_publish_file"
    DUPLICATE_TM4_ID = "duplicate_tm4_id"
    WINDOWS_RESERVED_NAME = "windows_reserved_name"
    WINDOWS_INVALID_CHARACTER = "windows_invalid_character"
    PATH_TOO_LONG = "path_too_long"
    WORK_VERSION_GAP = "work_version_gap"
    WORK_VERSION_DUPLICATE = "work_version_duplicate"
    PUBLISH_VERSION_GAP = "publish_version_gap"
    PUBLISH_VERSION_DUPLICATE = "publish_version_duplicate"
    ORPHAN = "orphan"
    PATH_OUTSIDE_PROJECT = "path_outside_project"
    UNMAPPED_WORK_VERSION = "unmapped_work_version"
    CLAIM_COLLISION = "claim_collision"
    MISSING_PROJECT = "missing_project"
    INVALID_METADATA = "invalid_metadata"
    LOCALIZED = "localized"


@dataclass(frozen=True)
class Problem:
    code: str
    severity: str
    message: str
    path: str | None = None

    def __str__(self) -> str:
        where = f" [{self.path}]" if self.path else ""
        return f"{self.severity}: {self.code}: {self.message}{where}"


@dataclass
class PlanReport:
    """What an import would do. Produced by ``TM4Importer.plan()`` without writing anything.

    ``counts`` is the number of TM5 records per kind the import would create
    (records already imported into the given store are left out).
    ``tm4_counts`` counts what was found in the TM4 project.
    """

    counts: dict[str, int] = field(default_factory=dict)
    tm4_counts: dict[str, int] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)
    skipped_existing: int = 0

    def codes(self) -> Counter[str]:
        return Counter(p.code for p in self.problems)

    def by_code(self, code: str) -> list[Problem]:
        return [p for p in self.problems if p.code == code]

    @property
    def has_errors(self) -> bool:
        return any(p.severity == Severity.ERROR for p in self.problems)

    def format(self) -> str:
        lines = ["TM4 import plan", "", "Found in TM4:"]
        lines += [f"  {k}: {v}" for k, v in sorted(self.tm4_counts.items())]
        lines += ["", "TM5 records to create:"]
        lines += [f"  {k}: {v}" for k, v in sorted(self.counts.items())]
        if self.skipped_existing:
            lines.append(f"  (already imported, skipped: {self.skipped_existing})")
        lines += ["", f"Problems: {len(self.problems)}"]
        lines += [f"  {p}" for p in self.problems]
        return "\n".join(lines)


class ImportResult(Mapping[str, str]):
    """The id map of an import: TM4 import key -> TM5 record id.

    Keys look like ``work:Assets/Bob/Bob/Model/maya/Bob_Model_main.twork``; see
    ``tik_manager5.importers.tm4.reader`` for the key of each kind. The map includes records
    that already existed from an earlier import, so it always covers the whole
    TM4 project. ``created`` counts records written by this run.
    """

    def __init__(self) -> None:
        self.id_map: dict[str, str] = {}
        self.created: Counter[str] = Counter()
        self.skipped: Counter[str] = Counter()
        self.problems: list[Problem] = []
        self.pointers: dict[str, str] = {}

    def __getitem__(self, key: str) -> str:
        return self.id_map[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.id_map)

    def __len__(self) -> int:
        return len(self.id_map)

    def by_code(self, code: str) -> list[Problem]:
        return [p for p in self.problems if p.code == code]
