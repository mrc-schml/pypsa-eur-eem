# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Generate stable identifiers for source powerplant records."""

from __future__ import annotations

import ast
import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

import pandas as pd

_FINGERPRINT_FIELDS = {
    "country": ("Country", "country"),
    "name": ("Name", "name"),
    "fuel": ("Fueltype", "fueltype", "carrier"),
    "technology": ("Technology", "technology"),
    "capacity": ("Capacity", "capacity_mw", "capacity"),
    "latitude": ("lat", "latitude"),
    "longitude": ("lon", "longitude"),
}
_MISSING_STRINGS = {"", "<na>", "nan", "none", "null"}


def _is_missing(value: Any) -> bool:
    if value is None:
        return True

    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _parse_serialized_identifier(value: Any) -> Any:
    if not isinstance(value, str):
        return value

    text = value.strip()
    if text.casefold() in _MISSING_STRINGS:
        return None

    try:
        return ast.literal_eval(text)
    except (SyntaxError, ValueError):
        return text


def _identifier_value(value: Any) -> Any:
    value = _parse_serialized_identifier(value)
    if _is_missing(value):
        return None

    if isinstance(value, Mapping):
        entries = {
            str(key).strip(): _identifier_value(item) for key, item in value.items()
        }
        entries = {key: item for key, item in entries.items() if item is not None}
        return entries or None

    if isinstance(value, (set, frozenset, list, tuple)):
        items = [_identifier_value(item) for item in value]
        items = [item for item in items if item is not None]
        if not items:
            return None
        return sorted(items, key=lambda item: json.dumps(item, sort_keys=True))

    if isinstance(value, str):
        text = value.strip()
        return None if text.casefold() in _MISSING_STRINGS else text

    if isinstance(value, bool):
        return value

    return str(value).strip()


def _canonical_identifier(value: Any) -> str | None:
    normalized = _identifier_value(value)
    if normalized is None:
        return None
    return json.dumps(
        normalized,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _first_value(row: Mapping[str, Any], columns: tuple[str, ...]) -> Any:
    for column in columns:
        if column in row and not _is_missing(row[column]):
            return row[column]
    return None


def _explicit_identifier(row: Mapping[str, Any]) -> str | None:
    value = row.get("plant_id")
    if _is_missing(value):
        return None
    identifier = str(value).strip()
    if identifier.casefold() in _MISSING_STRINGS:
        return None
    return identifier


def _fingerprint(row: Mapping[str, Any], *, row_label: Any) -> str:
    values: dict[str, str] = {}
    for field, aliases in _FINGERPRINT_FIELDS.items():
        value = _first_value(row, aliases)
        if _is_missing(value) or (
            isinstance(value, str) and value.strip().casefold() in _MISSING_STRINGS
        ):
            msg = (
                "Cannot fingerprint a powerplant row with missing "
                f"{field!r} (row {row_label!r})."
            )
            raise ValueError(msg)

        if field in {"capacity", "latitude", "longitude"}:
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                msg = (
                    "Cannot fingerprint a powerplant row with non-numeric "
                    f"{field!r} (row {row_label!r})."
                )
                raise ValueError(msg) from exc
            if not pd.notna(number) or number in {float("inf"), float("-inf")}:
                msg = (
                    "Cannot fingerprint a powerplant row with non-finite "
                    f"{field!r} (row {row_label!r})."
                )
                raise ValueError(msg)
            values[field] = format(number, ".15g")
        else:
            values[field] = str(value).strip()

    serialized = json.dumps(
        values,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _base_identifier(row: Mapping[str, Any], *, row_label: Any) -> dict[str, Any]:
    explicit = _explicit_identifier(row)
    if explicit is not None:
        return {
            "base": f"plant:{explicit}",
            "kind": "explicit",
            "project": None,
            "fingerprint": None,
            "row_label": row_label,
        }

    eic = _canonical_identifier(_first_value(row, ("EIC", "eic")))
    project = _canonical_identifier(
        _first_value(row, ("projectID", "project_id", "projectid"))
    )

    if eic is not None:
        base = f"eic:{eic}"
        kind = "eic"
    elif project is not None:
        base = f"project:{project}"
        kind = "project"
    else:
        base = f"sha256:{_fingerprint(row, row_label=row_label)}"
        kind = "fingerprint"

    return {
        "base": base,
        "kind": kind,
        "project": project,
        "row_label": row_label,
    }


def generate_plant_ids(powerplants: pd.DataFrame) -> pd.Series:
    """
    Return unique, deterministic IDs for the rows of a plant table.

    Explicit ``plant_id`` values take precedence, followed by EIC and
    projectID identifiers. Rows without those identifiers receive a SHA-256
    fingerprint over country, name, fuel, technology, capacity, and location.
    Repeated EIC/project identifiers are disambiguated by the next stable
    identifier source and fail when no unique discriminator is available.
    """
    records = [
        _base_identifier(row, row_label=label) for label, row in powerplants.iterrows()
    ]

    groups: dict[str, list[int]] = defaultdict(list)
    for position, record in enumerate(records):
        groups[record["base"]].append(position)

    identifiers = [record["base"] for record in records]
    for base, positions in groups.items():
        if len(positions) == 1:
            continue

        kind = records[positions[0]]["kind"]
        if kind == "explicit":
            msg = f"Powerplant table contains duplicate explicit plant IDs: {base!r}."
            raise ValueError(msg)
        if kind == "fingerprint":
            msg = (
                "Powerplant rows have indistinguishable fallback fingerprints; "
                f"cannot assign unique plant IDs for {base!r}."
            )
            raise ValueError(msg)

        discriminators: list[str] | None = None
        if kind == "eic":
            project_ids = [records[position]["project"] for position in positions]
            if all(project_ids) and len(set(project_ids)) == len(project_ids):
                discriminators = [f"project:{value}" for value in project_ids]

        if discriminators is None:
            fingerprints = [
                _fingerprint(
                    powerplants.iloc[position],
                    row_label=records[position]["row_label"],
                )
                for position in positions
            ]
            if len(set(fingerprints)) == len(fingerprints):
                discriminators = [f"sha256:{value}" for value in fingerprints]

        if discriminators is None:
            msg = (
                "Repeated powerplant identifiers have no unique stable "
                f"unit/block discriminator: {base!r}."
            )
            raise ValueError(msg)

        for position, discriminator in zip(positions, discriminators, strict=True):
            identifiers[position] = f"{base}::{discriminator}"

    if len(set(identifiers)) != len(identifiers):
        duplicates = pd.Series(identifiers).loc[
            pd.Series(identifiers).duplicated(keep=False)
        ]
        msg = (
            "Powerplant identifiers are not unique after disambiguation: "
            f"{sorted(duplicates.unique().tolist())}."
        )
        raise ValueError(msg)

    return pd.Series(
        identifiers,
        index=powerplants.index,
        name="plant_id",
        dtype="object",
    )
