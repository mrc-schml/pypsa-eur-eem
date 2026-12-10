# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Adapt the native PyPSA-Eur powerplant table for market-model use."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

# Import registers the `.powerplant` DataFrame accessor.
import powerplantmatching  # noqa: F401
from generator_resolution.common import validate_required_columns
from generator_resolution.plant_ids import generate_plant_ids

REQUIRED_NATIVE_POWERPLANT_COLUMNS = {
    "Name",
    "Fueltype",
    "Technology",
    "Country",
    "Capacity",
    "bus",
}

_CARRIER_RENAMES = {
    "ocgt": "OCGT",
    "ccgt": "CCGT",
    "bioenergy": "biomass",
    "ccgt, thermal": "CCGT",
    "hard coal": "coal",
}
_TECHNOLOGY_RENAMES = {
    "Run-Of-River": "ror",
    "Reservoir": "hydro",
    "Pumped Storage": "PHS",
}


def normalize_native_powerplants(
    powerplants: pd.DataFrame,
    *,
    source_path: str | Path | None = None,
) -> pd.DataFrame:
    """
    Normalize native ``build_powerplants`` output columns.

    The native table's ``bus`` remains the clustered source bus. Its mapping
    to a bidding-zone bus is deliberately performed by the market transform.
    """
    validate_required_columns(
        powerplants,
        REQUIRED_NATIVE_POWERPLANT_COLUMNS,
        table_name="Native PyPSA-Eur powerplant table",
    )

    plant_ids = generate_plant_ids(powerplants)
    normalized = (
        powerplants.powerplant.to_pypsa_names()
        .rename(columns=str.lower)
        .replace(
            {
                "carrier": _CARRIER_RENAMES,
                "technology": _TECHNOLOGY_RENAMES,
            }
        )
    )
    normalized["carrier"] = normalized["carrier"].where(
        ~normalized["carrier"].isin(["hydro", "natural gas"]),
        normalized["technology"],
    )
    normalized = normalized.rename(
        columns={
            "p_nom": "capacity_mw",
            "lat": "latitude",
            "lon": "longitude",
            "projectid": "project_id",
        }
    )
    normalized["plant_id"] = plant_ids.to_numpy()
    normalized["source_row"] = powerplants.index.to_list()
    normalized["source"] = "pypsa_eur"
    normalized["source_path"] = str(source_path) if source_path is not None else pd.NA

    converted_columns = {
        "Name",
        "Fueltype",
        "Technology",
        "Country",
        "Capacity",
        "Efficiency",
        "DateIn",
        "DateOut",
        "lat",
        "lon",
        "EIC",
        "projectID",
        "bus",
    }
    for column in powerplants.columns.difference(converted_columns):
        normalized[f"source__{column}"] = powerplants[column].to_numpy()

    raw_capacities = normalized["capacity_mw"]
    capacities = pd.to_numeric(raw_capacities, errors="coerce")
    non_empty_capacities = raw_capacities.map(
        lambda value: (
            not pd.isna(value) and (not isinstance(value, str) or bool(value.strip()))
        )
    )
    invalid_capacities = non_empty_capacities & capacities.isna()
    if invalid_capacities.any():
        msg = "Native powerplant capacities must be numeric when provided."
        raise ValueError(msg)
    finite_capacities = capacities.dropna()
    if not np.isfinite(finite_capacities.to_numpy(dtype=float)).all():
        msg = "Native powerplant capacities must be finite."
        raise ValueError(msg)
    if (finite_capacities < 0.0).any():
        msg = "Native powerplant capacities must be non-negative."
        raise ValueError(msg)
    normalized["capacity_mw"] = capacities.astype(float)

    if "efficiency" in normalized:
        efficiencies = pd.to_numeric(
            normalized["efficiency"],
            errors="coerce",
        )
        invalid_values = normalized["efficiency"].notna() & efficiencies.isna()
        if invalid_values.any():
            msg = "Native powerplant efficiencies must be numeric when provided."
            raise ValueError(msg)
        finite_efficiencies = efficiencies.dropna()
        if not np.isfinite(finite_efficiencies.to_numpy(dtype=float)).all():
            msg = "Native powerplant efficiencies must be finite when provided."
            raise ValueError(msg)
        normalized["efficiency"] = efficiencies.astype(float)

    for column in ("name", "country", "bus"):
        values = normalized[column].astype("string").str.strip()
        if values.isna().any() or values.eq("").any():
            msg = f"Native powerplant column {column!r} must not be empty."
            raise ValueError(msg)
        normalized[column] = values

    return normalized.reset_index(drop=True)


def load_native_powerplants(path: str | Path) -> pd.DataFrame:
    """Load and normalize the CSV emitted by the local build_powerplants rule."""
    source_path = Path(path)
    if not source_path.is_file():
        msg = f"Native PyPSA-Eur powerplant file does not exist: {source_path}."
        raise FileNotFoundError(msg)

    native = pd.read_csv(
        source_path,
        index_col=0,
        dtype={"bus": "string"},
    )
    return normalize_native_powerplants(native, source_path=source_path)
