# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Load and validate directional NTC data and bidding-zone bus mappings."""

from __future__ import annotations

import warnings
from collections.abc import Collection
from pathlib import Path

import numpy as np
import pandas as pd
from generator_resolution.common import validate_required_columns

_REQUIRED_NTC_COLUMNS = {"from_zone", "to_zone", "capacity_mw"}
_ALLOWED_NTC_COLUMNS = _REQUIRED_NTC_COLUMNS | {"efficiency", "source"}
_ZONE_BUS_COLUMNS = {"bidding_zone", "bus"}
_ELECTRICITY_BUS_CARRIERS = {"AC", "DC", "electricity"}


def _clean_text_column(
    table: pd.DataFrame,
    column: str,
    *,
    table_name: str,
) -> pd.Series:
    values = table[column].astype("string").str.strip()
    if values.isna().any() or values.eq("").any():
        msg = f"{table_name} column {column!r} must not contain empty values."
        raise ValueError(msg)
    return values


def _numeric_column(
    table: pd.DataFrame,
    column: str,
    *,
    table_name: str,
) -> pd.Series:
    values = pd.to_numeric(table[column], errors="coerce")
    if values.isna().any():
        msg = f"{table_name} column {column!r} must contain numeric values."
        raise ValueError(msg)
    if not np.isfinite(values.to_numpy(dtype=float)).all():
        msg = f"{table_name} column {column!r} must contain finite values."
        raise ValueError(msg)
    return values.astype(float)


def validate_ntc_definitions(
    definitions: pd.DataFrame,
    *,
    known_zones: Collection[str] | None = None,
    default_efficiency: float = 1.0,
    require_reverse_direction: bool = False,
    reject_duplicate_directions: bool = True,
    require_known_zones: bool = True,
    reject_negative_capacities: bool = True,
) -> pd.DataFrame:
    """Validate and normalize static directional NTC definitions."""
    table_name = "Directional NTC table"
    if definitions.columns.duplicated().any():
        msg = f"{table_name} contains duplicate column names."
        raise ValueError(msg)

    validate_required_columns(
        definitions,
        _REQUIRED_NTC_COLUMNS,
        table_name=table_name,
    )
    if definitions.empty:
        msg = f"{table_name} must contain at least one row."
        raise ValueError(msg)

    unexpected = set(definitions.columns).difference(_ALLOWED_NTC_COLUMNS)
    if unexpected:
        msg = f"{table_name} contains unsupported columns: {sorted(unexpected)}."
        raise ValueError(msg)

    try:
        default_efficiency = float(default_efficiency)
    except (TypeError, ValueError) as exc:
        msg = "Default NTC efficiency must be numeric."
        raise ValueError(msg) from exc
    if not np.isfinite(default_efficiency) or not 0.0 < default_efficiency <= 1.0:
        msg = "Default NTC efficiency must be finite and in the interval (0, 1]."
        raise ValueError(msg)

    validated = definitions.loc[:, ["from_zone", "to_zone", "capacity_mw"]].copy()
    for column in ("from_zone", "to_zone"):
        validated[column] = _clean_text_column(
            validated,
            column,
            table_name=table_name,
        )

    if validated["from_zone"].eq(validated["to_zone"]).any():
        rows = validated.index[validated["from_zone"].eq(validated["to_zone"])].tolist()
        msg = f"{table_name} must not contain self-links; rows: {rows}."
        raise ValueError(msg)

    capacities = _numeric_column(
        validated,
        "capacity_mw",
        table_name=table_name,
    )
    if reject_negative_capacities and capacities.lt(0.0).any():
        rows = capacities.index[capacities.lt(0.0)].tolist()
        msg = f"{table_name} capacities must be non-negative; rows: {rows}."
        raise ValueError(msg)
    validated["capacity_mw"] = capacities

    if "efficiency" in definitions.columns:
        raw_efficiencies = definitions["efficiency"]
        missing_efficiencies = raw_efficiencies.isna() | (
            raw_efficiencies.astype("string").str.strip().eq("")
        )
        efficiencies = pd.to_numeric(raw_efficiencies, errors="coerce")
        invalid_efficiencies = ~missing_efficiencies & efficiencies.isna()
        if invalid_efficiencies.any():
            msg = f"{table_name} efficiencies must be numeric when provided."
            raise ValueError(msg)
        efficiencies = efficiencies.mask(missing_efficiencies, default_efficiency)
        if not np.isfinite(efficiencies.to_numpy(dtype=float)).all():
            msg = f"{table_name} efficiencies must be finite."
            raise ValueError(msg)
        if efficiencies.le(0.0).any() or efficiencies.gt(1.0).any():
            msg = f"{table_name} efficiencies must be in the interval (0, 1]."
            raise ValueError(msg)
        validated["efficiency"] = efficiencies.astype(float)
    else:
        validated["efficiency"] = default_efficiency

    if "source" in definitions.columns:
        validated["source"] = _clean_text_column(
            definitions,
            "source",
            table_name=table_name,
        )
    else:
        validated["source"] = "unspecified"

    if require_known_zones:
        if known_zones is None:
            msg = "Known bidding zones must be provided to validate NTC endpoints."
            raise ValueError(msg)
        known = {str(zone).strip() for zone in known_zones}
        endpoints = set(validated["from_zone"]) | set(validated["to_zone"])
        unknown = sorted(endpoints.difference(known))
        if unknown:
            msg = f"{table_name} contains unknown bidding zones: {unknown}."
            raise ValueError(msg)

    duplicated = validated.duplicated(
        subset=["from_zone", "to_zone"],
        keep=False,
    )
    if reject_duplicate_directions and duplicated.any():
        pairs = (
            validated.loc[duplicated, ["from_zone", "to_zone"]]
            .drop_duplicates()
            .sort_values(["from_zone", "to_zone"])
            .to_dict("records")
        )
        msg = f"{table_name} contains duplicate ordered zone pairs: {pairs}."
        raise ValueError(msg)

    directions = set(zip(validated["from_zone"], validated["to_zone"], strict=True))
    missing_reverse = sorted(
        (from_zone, to_zone)
        for from_zone, to_zone in directions
        if (to_zone, from_zone) not in directions
    )
    if missing_reverse:
        formatted = [
            f"{from_zone}->{to_zone}" for from_zone, to_zone in missing_reverse
        ]
        message = (
            "Directional NTC table is missing reverse-direction rows for "
            f"{formatted}; capacities are not mirrored."
        )
        if require_reverse_direction:
            raise ValueError(message)
        warnings.warn(message, UserWarning, stacklevel=2)

    return validated.reset_index(drop=True)


def load_ntc_definitions(
    path: str | Path,
    *,
    known_zones: Collection[str] | None = None,
    default_efficiency: float = 1.0,
    require_reverse_direction: bool = False,
    reject_duplicate_directions: bool = True,
    require_known_zones: bool = True,
    reject_negative_capacities: bool = True,
) -> pd.DataFrame:
    """Load and validate a static directional NTC CSV."""
    definitions = read_ntc_definitions(path)
    return validate_ntc_definitions(
        definitions,
        known_zones=known_zones,
        default_efficiency=default_efficiency,
        require_reverse_direction=require_reverse_direction,
        reject_duplicate_directions=reject_duplicate_directions,
        require_known_zones=require_known_zones,
        reject_negative_capacities=reject_negative_capacities,
    )


def read_ntc_definitions(path: str | Path) -> pd.DataFrame:
    """Read a static directional NTC CSV without validating its contents."""
    source_path = Path(path)
    if not source_path.is_file():
        msg = f"Directional NTC definition file does not exist: {source_path}."
        raise FileNotFoundError(msg)

    try:
        definitions = pd.read_csv(
            source_path,
            dtype={
                "from_zone": "string",
                "to_zone": "string",
                "source": "string",
            },
            keep_default_na=False,
        )
    except pd.errors.EmptyDataError as exc:
        msg = f"Directional NTC definition file is empty: {source_path}."
        raise ValueError(msg) from exc

    return definitions


def validate_zone_bus_mapping(
    mapping: pd.DataFrame | None,
    buses: pd.DataFrame,
    *,
    zones: Collection[str] | None = None,
) -> dict[str, str]:
    """
    Validate a one-to-one bidding-zone to electricity-bus mapping.

    When no mapping table is supplied, ``zones`` must exactly match network bus
    names; zone identity is never inferred from country codes.
    """
    if mapping is None:
        if zones is None:
            msg = "Provide a zone-to-bus mapping or exact zone bus names."
            raise ValueError(msg)
        labels = sorted({str(zone).strip() for zone in zones})
        mapping = pd.DataFrame(
            {
                "bidding_zone": labels,
                "bus": labels,
            }
        )

    if mapping.columns.duplicated().any():
        msg = "Zone-to-bus mapping contains duplicate column names."
        raise ValueError(msg)
    validate_required_columns(
        mapping,
        _ZONE_BUS_COLUMNS,
        table_name="Zone-to-bus mapping",
    )
    unexpected = set(mapping.columns).difference(_ZONE_BUS_COLUMNS)
    if unexpected:
        msg = f"Zone-to-bus mapping contains unsupported columns: {sorted(unexpected)}."
        raise ValueError(msg)
    if mapping.empty:
        msg = "Zone-to-bus mapping must contain at least one row."
        raise ValueError(msg)
    if not buses.index.is_unique:
        msg = "Network bus names must be unique before mapping bidding zones."
        raise ValueError(msg)
    if "carrier" not in buses.columns:
        msg = "Network buses must include a carrier column for electricity checks."
        raise ValueError(msg)

    validated = mapping.loc[:, ["bidding_zone", "bus"]].copy()
    for column in ("bidding_zone", "bus"):
        validated[column] = _clean_text_column(
            validated,
            column,
            table_name="Zone-to-bus mapping",
        )
    if validated["bidding_zone"].duplicated(keep=False).any():
        duplicates = sorted(
            validated.loc[
                validated["bidding_zone"].duplicated(keep=False),
                "bidding_zone",
            ].unique()
        )
        msg = f"Zone-to-bus mapping contains duplicate bidding zones: {duplicates}."
        raise ValueError(msg)
    if validated["bus"].duplicated(keep=False).any():
        duplicates = sorted(
            validated.loc[validated["bus"].duplicated(keep=False), "bus"].unique()
        )
        msg = f"Zone-to-bus mapping must be one-to-one; duplicate buses: {duplicates}."
        raise ValueError(msg)

    bus_names = pd.Index(buses.index.map(str))
    if not bus_names.is_unique:
        msg = "Network bus names are ambiguous after string normalization."
        raise ValueError(msg)
    unknown_buses = sorted(set(validated["bus"]).difference(bus_names))
    if unknown_buses:
        msg = f"Zone-to-bus mapping references unknown network buses: {unknown_buses}."
        raise ValueError(msg)

    carriers = buses["carrier"].astype("string")
    carrier_by_bus = dict(zip(bus_names, carriers, strict=True))
    invalid_buses = sorted(
        bus
        for bus in validated["bus"]
        if carrier_by_bus[bus] not in _ELECTRICITY_BUS_CARRIERS
    )
    if invalid_buses:
        msg = (
            "Zone-to-bus mapping must reference electricity buses; "
            f"invalid buses: {invalid_buses}."
        )
        raise ValueError(msg)

    return dict(zip(validated["bidding_zone"], validated["bus"], strict=True))


def load_zone_bus_mapping(
    path: str | Path,
    buses: pd.DataFrame,
) -> dict[str, str]:
    """Load and validate a bidding-zone to bus CSV."""
    source_path = Path(path)
    if not source_path.is_file():
        msg = f"Zone-to-bus mapping file does not exist: {source_path}."
        raise FileNotFoundError(msg)

    try:
        mapping = pd.read_csv(
            source_path,
            dtype={"bidding_zone": "string", "bus": "string"},
            keep_default_na=False,
        )
    except pd.errors.EmptyDataError as exc:
        msg = f"Zone-to-bus mapping file is empty: {source_path}."
        raise ValueError(msg) from exc

    return validate_zone_bus_mapping(mapping, buses)
