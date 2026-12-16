# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Apply validated directional NTCs to a copy of a zonal PyPSA network."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from generator_resolution.common import validate_required_columns
from market_ntc.inventory import inventory_cross_zonal_branches
from market_ntc.validation import (
    validate_ntc_definitions,
    validate_zone_bus_mapping,
)

_REPLACEMENT_COMPONENTS = {"Line", "Transformer", "Link"}
_MANIFEST_REQUIRED_COLUMNS = {"component", "name"}
_MANIFEST_ALLOWED_COLUMNS = _MANIFEST_REQUIRED_COLUMNS | {"reason"}
_LINK_AUDIT_COLUMNS = [
    "link_name",
    "from_zone",
    "to_zone",
    "bus0",
    "bus1",
    "carrier",
    "capacity_mw",
    "source",
    "efficiency",
    "marginal_cost",
    "status",
]
_RECONCILIATION_COLUMNS = [
    "from_zone",
    "to_zone",
    "input_capacity_mw",
    "installed_capacity_mw",
    "difference_mw",
    "source",
    "status",
]
_REPLACED_BRANCH_COLUMNS = [
    "component",
    "name",
    "bus0",
    "bus1",
    "carrier",
    "from_zone",
    "to_zone",
    "classification",
    "reason",
]


@dataclass(frozen=True)
class NtcTransformationResult:
    """Transformed network and audit tables."""

    network: Any
    link_audit: pd.DataFrame
    reconciliation: pd.DataFrame
    replaced_branches: pd.DataFrame


def empty_ntc_transformation_result(network: Any) -> NtcTransformationResult:
    """Return a pass-through result with schema-correct empty audit tables."""
    return NtcTransformationResult(
        network=network.copy(),
        link_audit=pd.DataFrame(columns=_LINK_AUDIT_COLUMNS),
        reconciliation=pd.DataFrame(columns=_RECONCILIATION_COLUMNS),
        replaced_branches=pd.DataFrame(columns=_REPLACED_BRANCH_COLUMNS),
    )


def load_replacement_manifest(path: str | Path) -> pd.DataFrame:
    """Load an explicit list of existing branches approved for replacement."""
    source_path = Path(path)
    if not source_path.is_file():
        msg = f"NTC replacement manifest does not exist: {source_path}."
        raise FileNotFoundError(msg)

    try:
        return pd.read_csv(source_path, keep_default_na=False)
    except pd.errors.EmptyDataError as exc:
        msg = f"NTC replacement manifest is empty: {source_path}."
        raise ValueError(msg) from exc


def _validate_replacement_manifest(
    manifest: pd.DataFrame | None,
    existing_branches: pd.DataFrame,
) -> pd.DataFrame:
    if manifest is None:
        msg = (
            "replacement_mode='explicit' requires a replacement manifest "
            "listing every cross-zonal electricity branch to remove."
        )
        raise ValueError(msg)
    if manifest.columns.duplicated().any():
        msg = "NTC replacement manifest contains duplicate column names."
        raise ValueError(msg)

    validate_required_columns(
        manifest,
        _MANIFEST_REQUIRED_COLUMNS,
        table_name="NTC replacement manifest",
    )
    unexpected = set(manifest.columns).difference(_MANIFEST_ALLOWED_COLUMNS)
    if unexpected:
        msg = (
            "NTC replacement manifest contains unsupported columns: "
            f"{sorted(unexpected)}."
        )
        raise ValueError(msg)

    replacements = manifest.loc[:, ["component", "name"]].copy()
    for column in ("component", "name"):
        values = replacements[column].astype("string").str.strip()
        if values.isna().any() or values.eq("").any():
            msg = f"NTC replacement manifest column {column!r} must not be empty."
            raise ValueError(msg)
        replacements[column] = values

    if "reason" in manifest.columns:
        reasons = manifest["reason"].astype("string").str.strip().fillna("")
        replacements["reason"] = reasons
    else:
        replacements["reason"] = ""

    invalid_components = sorted(
        set(replacements["component"]).difference(_REPLACEMENT_COMPONENTS)
    )
    if invalid_components:
        msg = (
            "NTC replacement manifest has unsupported component types: "
            f"{invalid_components}."
        )
        raise ValueError(msg)

    duplicated = replacements.duplicated(["component", "name"], keep=False)
    if duplicated.any():
        pairs = (
            replacements.loc[duplicated, ["component", "name"]]
            .drop_duplicates()
            .sort_values(["component", "name"])
            .to_dict("records")
        )
        msg = f"NTC replacement manifest contains duplicate branches: {pairs}."
        raise ValueError(msg)

    existing = existing_branches.loc[
        :,
        [
            "component",
            "name",
            "bus0",
            "bus1",
            "carrier",
            "from_zone",
            "to_zone",
            "classification",
        ],
    ]
    existing_keys = set(zip(existing["component"], existing["name"], strict=True))
    replacement_keys = set(
        zip(replacements["component"], replacements["name"], strict=True)
    )
    unknown = sorted(replacement_keys.difference(existing_keys))
    if unknown:
        msg = (
            "NTC replacement manifest references branches that are not "
            f"cross-zonal electricity branches: {unknown}."
        )
        raise ValueError(msg)
    missing = sorted(existing_keys.difference(replacement_keys))
    if missing:
        msg = (
            "NTC replacement manifest leaves unmanaged cross-zonal electricity "
            f"branches in the network: {missing}."
        )
        raise ValueError(msg)

    return existing.merge(
        replacements,
        on=["component", "name"],
        how="left",
        validate="one_to_one",
    ).loc[:, _REPLACED_BRANCH_COLUMNS]


def _diagnostic_table(table: pd.DataFrame) -> str:
    return table.to_string(index=False)


def transform_directional_ntcs(
    network: Any,
    definitions: pd.DataFrame,
    *,
    zone_to_bus: Mapping[str, str],
    carrier: str = "NTC",
    marginal_cost: float = 0.0,
    default_efficiency: float = 1.0,
    replacement_mode: str = "fail_if_existing",
    replacement_manifest: pd.DataFrame | None = None,
    require_reverse_direction: bool = False,
    reject_duplicate_directions: bool = True,
    require_known_zones: bool = True,
    reject_negative_capacities: bool = True,
) -> NtcTransformationResult:
    """Validate all inputs, remove approved branches, and add NTC links atomically."""
    if replacement_mode not in {"explicit", "fail_if_existing"}:
        msg = (
            "replacement_mode must be 'explicit' or 'fail_if_existing'; "
            f"got {replacement_mode!r}."
        )
        raise ValueError(msg)

    carrier = str(carrier).strip()
    if not carrier:
        msg = "NTC link carrier must not be empty."
        raise ValueError(msg)
    try:
        marginal_cost = float(marginal_cost)
    except (TypeError, ValueError) as exc:
        msg = "NTC marginal cost must be numeric."
        raise ValueError(msg) from exc
    if not np.isfinite(marginal_cost):
        msg = "NTC marginal cost must be finite."
        raise ValueError(msg)

    mapping = pd.DataFrame(
        {
            "bidding_zone": list(zone_to_bus),
            "bus": list(zone_to_bus.values()),
        }
    )
    zone_to_bus = validate_zone_bus_mapping(mapping, network.buses)
    validated_definitions = validate_ntc_definitions(
        definitions,
        known_zones=zone_to_bus,
        default_efficiency=default_efficiency,
        require_reverse_direction=require_reverse_direction,
        reject_duplicate_directions=reject_duplicate_directions,
        require_known_zones=require_known_zones,
        reject_negative_capacities=reject_negative_capacities,
    )

    unresolved_zones = sorted(
        (set(validated_definitions["from_zone"]) | set(validated_definitions["to_zone"]))
        .difference(zone_to_bus)
    )
    if unresolved_zones:
        msg = (
            "NTC endpoints must resolve to mapped electricity buses; "
            f"unresolved zones: {unresolved_zones}."
        )
        raise ValueError(msg)
    if validated_definitions["capacity_mw"].lt(0.0).any():
        msg = "NTC transformation cannot create links with negative capacity."
        raise ValueError(msg)

    inventory = inventory_cross_zonal_branches(network, zone_to_bus)
    unmapped = inventory.loc[inventory["classification"].eq("unmapped")]
    if not unmapped.empty:
        msg = (
            "Cannot safely transform NTCs while electricity branches have "
            "unmapped endpoints:\n"
            f"{_diagnostic_table(unmapped)}"
        )
        raise ValueError(msg)

    cross_zonal = inventory.loc[inventory["classification"].eq("cross_zonal")]
    if replacement_mode == "fail_if_existing":
        if replacement_manifest is not None:
            msg = (
                "A replacement manifest is only valid with "
                "replacement_mode='explicit'."
            )
            raise ValueError(msg)
        if not cross_zonal.empty:
            msg = (
                "Existing cross-zonal electricity branches found with "
                "replacement_mode='fail_if_existing':\n"
                f"{_diagnostic_table(cross_zonal)}"
            )
            raise ValueError(msg)
        replaced_branches = pd.DataFrame(columns=_REPLACED_BRANCH_COLUMNS)
    else:
        replaced_branches = _validate_replacement_manifest(
            replacement_manifest,
            cross_zonal,
        )

    link_rows = []
    reconciliation_rows = []
    for row in validated_definitions.itertuples(index=False):
        link_name = f"NTC::{row.from_zone}->{row.to_zone}"
        status = "omitted_zero_capacity" if row.capacity_mw == 0.0 else "added"
        bus0 = zone_to_bus[row.from_zone]
        bus1 = zone_to_bus[row.to_zone]
        link_rows.append(
            {
                "link_name": link_name,
                "from_zone": row.from_zone,
                "to_zone": row.to_zone,
                "bus0": bus0,
                "bus1": bus1,
                "carrier": carrier,
                "capacity_mw": row.capacity_mw,
                "source": row.source,
                "efficiency": row.efficiency,
                "marginal_cost": marginal_cost,
                "status": status,
            }
        )
        reconciliation_rows.append(
            {
                "from_zone": row.from_zone,
                "to_zone": row.to_zone,
                "input_capacity_mw": row.capacity_mw,
                "installed_capacity_mw": row.capacity_mw if status == "added" else 0.0,
                "difference_mw": 0.0,
                "source": row.source,
                "status": status,
            }
        )

    link_audit = pd.DataFrame.from_records(
        link_rows,
        columns=_LINK_AUDIT_COLUMNS,
    )
    reconciliation = pd.DataFrame.from_records(
        reconciliation_rows,
        columns=_RECONCILIATION_COLUMNS,
    )
    removed_link_names = set(
        replaced_branches.loc[
            replaced_branches["component"].eq("Link"),
            "name",
        ]
    )
    remaining_link_names = set(map(str, network.links.index)).difference(
        removed_link_names
    )
    duplicate_generated_names = link_audit.loc[
        link_audit["status"].eq("added")
        & link_audit["link_name"].duplicated(keep=False),
        "link_name",
    ].unique()
    if len(duplicate_generated_names):
        msg = (
            "Directional NTC definitions generate duplicate link names: "
            f"{sorted(duplicate_generated_names)}."
        )
        raise ValueError(msg)

    name_collisions = sorted(
        remaining_link_names.intersection(
            link_audit.loc[link_audit["status"].eq("added"), "link_name"]
        )
    )
    if name_collisions:
        msg = f"Generated NTC link names already exist: {name_collisions}."
        raise ValueError(msg)

    transformed = network.copy()
    for component in ("Line", "Transformer", "Link"):
        names = replaced_branches.loc[
            replaced_branches["component"].eq(component),
            "name",
        ].tolist()
        if names:
            transformed.remove(component, names)

    if carrier not in transformed.carriers.index:
        transformed.add("Carrier", carrier)
    for row in link_audit.loc[link_audit["status"].eq("added")].itertuples(
        index=False
    ):
        transformed.add(
            "Link",
            row.link_name,
            bus0=row.bus0,
            bus1=row.bus1,
            carrier=carrier,
            p_nom=row.capacity_mw,
            p_nom_extendable=False,
            p_min_pu=0.0,
            p_max_pu=1.0,
            efficiency=row.efficiency,
            marginal_cost=row.marginal_cost,
        )

    return NtcTransformationResult(
        network=transformed,
        link_audit=link_audit,
        reconciliation=reconciliation,
        replaced_branches=replaced_branches,
    )
