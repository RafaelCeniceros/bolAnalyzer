"""Match standalone COA/COQ PDFs to reviewed BOL results by railcar and seals."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from src.bol_analyzer import RAILCAR_PATTERN, railcar_fields_valid
from src.missing_bols import STATUS_NEW, STATUS_SOLVED

ELIGIBLE_STATUSES = (STATUS_SOLVED, STATUS_NEW)

_SEAL_LINE_PATTERN = re.compile(r"seal[^:\n]*:\s*([^\n]+)", re.IGNORECASE)

MATCHED = "matched"
AMBIGUOUS = "ambiguous"
UNMATCHED = "unmatched"


@dataclass(frozen=True)
class CoaTarget:
    entry: str
    railcar_id: str
    railcar_number: str
    status: str
    seals: frozenset[str] = field(default_factory=frozenset)

    @property
    def key(self) -> tuple[str, str]:
        return (self.railcar_id, _number_key(self.railcar_number))

    @property
    def label(self) -> str:
        return (
            f"{self.entry} · {self.railcar_id} {self.railcar_number} · {self.status}"
        )


@dataclass(frozen=True)
class CoaMatch:
    status: str
    targets: tuple[CoaTarget, ...]
    railcars: tuple[tuple[str, str], ...]


def _number_key(number: object) -> str:
    digits = re.sub(r"\D", "", str(number or ""))
    return digits.lstrip("0") or digits


def _seal_tokens(value: object) -> frozenset[str]:
    tokens: set[str] = set()
    for part in re.split(r"[,;\s/]+", str(value or "").upper()):
        cleaned = re.sub(r"[^A-Z0-9-]", "", part)
        if not cleaned:
            continue
        range_match = re.fullmatch(r"(\d+)-(\d+)", cleaned)
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            if 0 <= end - start <= 1000:
                tokens.update(str(n) for n in range(start, end + 1))
            continue
        tokens.add(cleaned.replace("-", ""))
    return frozenset(tokens)


def railcar_candidates(text: str) -> list[tuple[str, str]]:
    """Railcar (ID, number) pairs that appear in the document text."""
    candidates: list[tuple[str, str]] = []
    for match in RAILCAR_PATTERN.finditer(str(text or "")):
        car_id, number = match.group(1).upper(), match.group(2)
        if not railcar_fields_valid(car_id, number):
            continue
        if (car_id, number) not in candidates:
            candidates.append((car_id, number))
    return candidates


def seal_candidates(text: str) -> frozenset[str]:
    tokens: set[str] = set()
    for match in _SEAL_LINE_PATTERN.finditer(str(text or "")):
        tokens.update(_seal_tokens(match.group(1)))
    return frozenset(tokens)


def eligible_targets(results: pd.DataFrame | None) -> list[CoaTarget]:
    """Solved/New rows with an Entry #; duplicates and invalid rows are skipped."""
    if results is None or results.empty:
        return []
    targets: list[CoaTarget] = []
    seen: set[tuple[str, str, str]] = set()
    for _, row in results.iterrows():
        status = str(row.get("Tracking Status") or "").strip()
        entry = str(row.get("Entry #") or "").strip()
        if status not in ELIGIBLE_STATUSES or not entry:
            continue
        car_id = str(row.get("Railcar ID") or "").strip().upper()
        number = re.sub(r"\D", "", str(row.get("Railcar Number") or ""))
        identity = (entry, car_id, number)
        if identity in seen:
            continue
        seen.add(identity)
        targets.append(
            CoaTarget(
                entry=entry,
                railcar_id=car_id,
                railcar_number=number,
                status=status,
                seals=_seal_tokens(row.get("Seal Numbers")),
            )
        )
    return targets


def match_coa(text: str, targets: list[CoaTarget]) -> CoaMatch:
    railcars = railcar_candidates(text)
    keys = {(car_id, _number_key(number)) for car_id, number in railcars}
    matches = [target for target in targets if target.key in keys]
    if len(matches) > 1:
        seals = seal_candidates(text)
        if seals:
            by_seal = [target for target in matches if target.seals & seals]
            if by_seal:
                matches = by_seal
    if len(matches) == 1:
        status = MATCHED
    elif matches:
        status = AMBIGUOUS
    else:
        status = UNMATCHED
    return CoaMatch(status=status, targets=tuple(matches), railcars=tuple(railcars))


def unique_zip_names(names: list[str]) -> list[str]:
    """Add ` (2)`, ` (3)`... before the extension for repeated file names."""
    counts: dict[str, int] = {}
    output: list[str] = []
    for name in names:
        counts[name] = counts.get(name, 0) + 1
        if counts[name] == 1:
            output.append(name)
            continue
        stem, dot, ext = name.rpartition(".")
        if not dot:
            stem, ext = name, ""
        suffix = f" ({counts[name]})"
        output.append(f"{stem}{suffix}.{ext}" if ext else f"{stem}{suffix}")
    return output
