# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Apply validated parameter updates and additions to powerplant tables."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from generator_resolution.common import validate_required_columns

APPEND_REQUIRED_COLUMNS = {
    "plant_id",
    "name",
    "bidding_zone",
    "carrier",
    "capacity_mw",
}
_PROVENANCE_COLUMNS = {"source", "source_path", "source_row"}
_AUDIT_COLUMNS = [
    "action",
    "plant_id",
    "plant_name",
    "bidding_zone",
    "carrier",
    "capacity_mw",
    "match_on",
    "match_value",
    "supplement_path",
    "plant_source",
    "plant_source_path",
    "plant_source_row",
    "changed_columns",
]


def _key(value: Any, *, column: str, table_name: str) -> str:
    if pd.isna(value):
        msg = f"{table_name} contains an empty {column!r} value."
        raise ValueError(msg)

    result = str(value).strip()
    if not result:
        msg = f"{table_name} contains an empty {column!r} value."
        raise ValueError(msg)
    return result


def _is_empty(value: Any) -> bool:
    if isinstance(value, str):
        return not value.strip()
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _unique_keys(
    table: pd.DataFrame,
    *,
    column: str,
    table_name: str,
) -> list[str]:
    validate_required_columns(table, {column}, table_name=table_name)
    keys = [
        _key(value, column=column, table_name=table_name) for value in table[column]
    ]
    duplicated = pd.Series(keys).duplicated(keep=False)
    if duplicated.any():
        values = sorted(set(pd.Series(keys)[duplicated].tolist()))
        msg = f"{table_name} contains duplicate {column!r} values: {values}."
        raise ValueError(msg)
    return keys


def _validate_zone(
    value: Any,
    *,
    available_zones: set[str],
    plant_id: str,
) -> str:
    zone = _key(value, column="bidding_zone", table_name="Powerplant supplement")
    if zone not in available_zones:
        msg = (
            f"Powerplant {plant_id!r} references unavailable bidding zone "
            f"{zone!r}; available zones are {sorted(available_zones)}."
        )
        raise ValueError(msg)
    return zone


def _validate_capacity(
    value: Any,
    *,
    plant_id: str,
    must_be_positive: bool,
) -> float:
    try:
        capacity = float(value)
    except (TypeError, ValueError) as exc:
        msg = f"Powerplant {plant_id!r} capacity_mw must be numeric."
        raise ValueError(msg) from exc

    if not np.isfinite(capacity):
        msg = f"Powerplant {plant_id!r} capacity_mw must be finite."
        raise ValueError(msg)
    invalid_capacity = capacity <= 0.0 if must_be_positive else capacity < 0.0
    if invalid_capacity:
        qualifier = "positive" if must_be_positive else "non-negative"
        msg = f"Powerplant {plant_id!r} capacity_mw must be {qualifier}."
        raise ValueError(msg)
    return capacity


def _audit_record(
    *,
    action: str,
    plant: Mapping[str, Any],
    match_on: str,
    match_value: str,
    supplement_path: str,
    changed_columns: list[str],
) -> dict[str, Any]:
    return {
        "action": action,
        "plant_id": plant.get("plant_id", pd.NA),
        "plant_name": plant.get("name", pd.NA),
        "bidding_zone": plant.get("bidding_zone", pd.NA),
        "carrier": plant.get("carrier", pd.NA),
        "capacity_mw": plant.get("capacity_mw", pd.NA),
        "match_on": match_on,
        "match_value": match_value,
        "supplement_path": supplement_path,
        "plant_source": plant.get("source", pd.NA),
        "plant_source_path": plant.get("source_path", pd.NA),
        "plant_source_row": plant.get("source_row", pd.NA),
        "changed_columns": json.dumps(sorted(changed_columns)),
    }


def _apply_update(
    powerplants: pd.DataFrame,
    supplement: pd.DataFrame,
    *,
    match_on: str,
    available_zones: set[str],
    supplement_path: str,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    table_name = f"Powerplant update supplement {supplement_path!r}"
    source_keys = _unique_keys(
        powerplants,
        column=match_on,
        table_name="Powerplant source table",
    )
    update_keys = _unique_keys(
        supplement,
        column=match_on,
        table_name=table_name,
    )
    source_positions = {key: position for position, key in enumerate(source_keys)}
    unknown = sorted(set(update_keys) - set(source_positions))
    if unknown:
        msg = f"{table_name} references unknown {match_on!r} values: {unknown}."
        raise ValueError(msg)

    updated = powerplants.copy()
    audit = []
    for row_position, (_, patch) in enumerate(supplement.iterrows()):
        key = update_keys[row_position]
        target_position = source_positions[key]
        current = updated.iloc[target_position].to_dict()
        changed_columns = []

        for column, value in patch.items():
            if column == match_on or _is_empty(value):
                continue
            if column in _PROVENANCE_COLUMNS:
                msg = f"{table_name} cannot overwrite provenance column {column!r}."
                raise ValueError(msg)
            if column == "plant_id":
                if _key(
                    value,
                    column=column,
                    table_name=table_name,
                ) != _key(
                    current.get("plant_id"),
                    column=column,
                    table_name="Powerplant source table",
                ):
                    msg = f"{table_name} cannot change a stable plant_id."
                    raise ValueError(msg)
                continue
            if column == "capacity_mw":
                value = _validate_capacity(
                    value,
                    plant_id=str(current.get("plant_id", key)),
                    must_be_positive=False,
                )
            elif column == "bidding_zone":
                value = _validate_zone(
                    value,
                    available_zones=available_zones,
                    plant_id=str(current.get("plant_id", key)),
                )

            if column not in updated:
                updated[column] = pd.Series(
                    pd.NA,
                    index=updated.index,
                    dtype="object",
                )
            updated.iat[
                target_position,
                updated.columns.get_loc(column),
            ] = value
            changed_columns.append(column)
            current[column] = value

        audit.append(
            _audit_record(
                action="update",
                plant=current,
                match_on=match_on,
                match_value=key,
                supplement_path=supplement_path,
                changed_columns=changed_columns,
            )
        )

    return updated, audit


def _apply_append(
    powerplants: pd.DataFrame,
    supplement: pd.DataFrame,
    *,
    available_zones: set[str],
    supplement_path: str,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    table_name = f"Powerplant append supplement {supplement_path!r}"
    validate_required_columns(
        supplement,
        APPEND_REQUIRED_COLUMNS,
        table_name=table_name,
    )
    existing_ids = _unique_keys(
        powerplants,
        column="plant_id",
        table_name="Powerplant source table",
    )
    appended_ids = _unique_keys(
        supplement,
        column="plant_id",
        table_name=table_name,
    )
    duplicates = sorted(set(existing_ids).intersection(appended_ids))
    if duplicates:
        msg = f"{table_name} duplicates existing plant IDs: {duplicates}."
        raise ValueError(msg)

    rows = []
    audit = []
    for row_position, (_, source_row) in enumerate(supplement.iterrows()):
        plant_id = appended_ids[row_position]
        name = _key(source_row["name"], column="name", table_name=table_name)
        carrier = _key(
            source_row["carrier"],
            column="carrier",
            table_name=table_name,
        )
        zone = _validate_zone(
            source_row["bidding_zone"],
            available_zones=available_zones,
            plant_id=plant_id,
        )
        capacity = _validate_capacity(
            source_row["capacity_mw"],
            plant_id=plant_id,
            must_be_positive=True,
        )

        row = {
            column: value
            for column, value in source_row.items()
            if not _is_empty(value) and column not in _PROVENANCE_COLUMNS
        }
        if _PROVENANCE_COLUMNS.intersection(source_row.index):
            msg = f"{table_name} cannot provide reserved provenance columns."
            raise ValueError(msg)
        row.update(
            {
                "plant_id": plant_id,
                "name": name,
                "bidding_zone": zone,
                "carrier": carrier,
                "capacity_mw": capacity,
                "source": "supplement",
                "source_path": supplement_path,
                "source_row": source_row.name,
            }
        )
        rows.append(row)
        audit.append(
            _audit_record(
                action="append",
                plant=row,
                match_on="plant_id",
                match_value=plant_id,
                supplement_path=supplement_path,
                changed_columns=list(row),
            )
        )

    additions = pd.DataFrame(rows)
    combined = pd.concat([powerplants, additions], ignore_index=True, sort=False)
    return combined, audit


def apply_powerplant_supplements(
    powerplants: pd.DataFrame,
    supplements: Iterable[Mapping[str, Any]],
    *,
    available_zones: Iterable[str],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Apply update and append CSV supplements in configured order.

    Update rows patch only non-empty values and must match exactly one source
    plant. Appended rows require a unique plant ID and explicit MW capacity.
    The returned audit retains both supplement and source provenance.
    """
    validate_required_columns(
        powerplants,
        {"plant_id"},
        table_name="Powerplant source table",
    )
    _unique_keys(
        powerplants,
        column="plant_id",
        table_name="Powerplant source table",
    )
    zones = {str(zone).strip() for zone in available_zones if str(zone).strip()}
    updated = powerplants.reset_index(drop=True).copy()
    audit_rows: list[dict[str, Any]] = []

    for supplement_config in supplements:
        if not isinstance(supplement_config, Mapping):
            msg = "Each powerplant supplement configuration must be a mapping."
            raise TypeError(msg)
        path_value = supplement_config.get("path")
        if not isinstance(path_value, (str, Path)) or not str(path_value).strip():
            msg = "Each powerplant supplement must specify a non-empty path."
            raise ValueError(msg)
        path = Path(path_value)
        if not path.is_file():
            msg = f"Powerplant supplement file does not exist: {path}."
            raise FileNotFoundError(msg)
        mode = supplement_config.get("mode")
        if not isinstance(mode, str) or mode not in {"update", "append"}:
            msg = f"Unsupported powerplant supplement mode: {mode!r}."
            raise ValueError(msg)
        match_on = supplement_config.get("match_on", "plant_id")
        if not isinstance(match_on, str) or not match_on.strip():
            msg = "Powerplant supplement match_on must be a non-empty column name."
            raise ValueError(msg)
        match_on = match_on.strip()
        if mode == "append" and match_on != "plant_id":
            msg = "Append powerplant supplements must use match_on='plant_id'."
            raise ValueError(msg)

        supplement = pd.read_csv(path)
        if supplement.empty:
            msg = f"Powerplant supplement file must not be empty: {path}."
            raise ValueError(msg)
        if mode == "update":
            updated, audit = _apply_update(
                updated,
                supplement,
                match_on=match_on,
                available_zones=zones,
                supplement_path=str(path),
            )
        else:
            updated, audit = _apply_append(
                updated,
                supplement,
                available_zones=zones,
                supplement_path=str(path),
            )
        audit_rows.extend(audit)

    return updated, pd.DataFrame(audit_rows, columns=_AUDIT_COLUMNS)
