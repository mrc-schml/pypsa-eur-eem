# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Build individual generators from native powerplant records."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np
import pandas as pd
from generator_resolution.common import make_generator_name, validate_required_columns

_UNSUPPORTED_OPERATIONAL_ATTRIBUTES = {
    "start_up_cost": 0.0,
    "shut_down_cost": 0.0,
    "stand_by_cost": 0.0,
    "min_up_time": 0.0,
    "min_down_time": 0.0,
}
_UNSUPPORTED_RAMP_ATTRIBUTES = {
    "ramp_limit_up",
    "ramp_limit_down",
    "ramp_limit_start_up",
    "ramp_limit_shut_down",
}


def _clean(value: Any) -> str | None:
    if pd.isna(value):
        return None
    result = str(value).strip()
    return result or None


def _numeric(
    value: Any,
    *,
    column: str,
    plant_id: str,
    positive: bool = False,
) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        msg = f"Powerplant {plant_id!r} has a non-numeric {column!r} value."
        raise ValueError(msg) from exc

    if not np.isfinite(result):
        msg = f"Powerplant {plant_id!r} has a non-finite {column!r} value."
        raise ValueError(msg)
    if positive and result <= 0.0:
        msg = f"Powerplant {plant_id!r} {column!r} must be positive."
        raise ValueError(msg)
    return result


def _year_value(value: Any, *, column: str, plant_id: str) -> int:
    result = _numeric(value, column=column, plant_id=plant_id)
    if not result.is_integer():
        msg = f"Powerplant {plant_id!r} {column!r} must be a whole year."
        raise ValueError(msg)
    return int(result)


def _plant_build_year_and_lifetime(
    plant: pd.Series, plant_id: str
) -> tuple[int, float]:
    build_year_value = plant.get("build_year", pd.NA)
    if pd.isna(build_year_value):
        build_year_value = plant.get("datein", pd.NA)
    build_year = (
        0
        if pd.isna(build_year_value)
        else _year_value(
            build_year_value,
            column="build_year",
            plant_id=plant_id,
        )
    )

    lifetime_value = plant.get("lifetime", pd.NA)
    if not pd.isna(lifetime_value):
        try:
            lifetime = float(lifetime_value)
        except (TypeError, ValueError) as exc:
            msg = f"Powerplant {plant_id!r} has a non-numeric 'lifetime' value."
            raise ValueError(msg) from exc
        if np.isnan(lifetime) or lifetime <= 0.0:
            msg = f"Powerplant {plant_id!r} 'lifetime' must be positive."
            raise ValueError(msg)
        return build_year, lifetime

    date_in = plant.get("datein", pd.NA)
    date_out = plant.get("dateout", pd.NA)
    if pd.isna(date_in) or pd.isna(date_out):
        return build_year, float("inf")
    lifetime = _year_value(
        date_out,
        column="dateout",
        plant_id=plant_id,
    ) - _year_value(
        date_in,
        column="datein",
        plant_id=plant_id,
    )
    if lifetime <= 0:
        msg = f"Powerplant {plant_id!r} lifetime must be positive."
        raise ValueError(msg)
    return build_year, float(lifetime)


def _plant_count(plant: pd.Series) -> int:
    count = plant.get("merged_plant_count", pd.NA)
    return 1 if pd.isna(count) else int(count)


def _merge_small_plants(plants: pd.DataFrame, min_capacity_mw: float) -> pd.DataFrame:
    """Replace plants below the capacity threshold by one residual plant."""
    if min_capacity_mw <= 0.0:
        return plants

    capacity = pd.to_numeric(plants["capacity_mw"], errors="coerce")
    small = capacity.notna() & (capacity > 0.0) & (capacity < min_capacity_mw)
    if not small.any():
        return plants

    small_plants = plants.loc[small]
    weights = capacity.loc[small]
    residual: dict[str, Any] = dict.fromkeys(plants.columns, pd.NA)
    for column in ("marginal_cost", "efficiency", "p_min_pu", "p_max_pu"):
        if column not in plants:
            continue
        values = pd.to_numeric(small_plants[column], errors="coerce")
        valid = values.notna()
        if valid.any():
            residual[column] = float(
                np.average(values.loc[valid], weights=weights.loc[valid])
            )
    residual.update(
        {
            "plant_id": RESIDUAL_PLANT_ID,
            "name": f"residual of {len(small_plants)} plants below {min_capacity_mw:g} MW",
            "bidding_zone": small_plants["bidding_zone"].iloc[0],
            "carrier": small_plants["carrier"].iloc[0],
            "capacity_mw": float(weights.sum()),
            "merged_plant_count": len(small_plants),
        }
    )
    if "source" in plants:
        residual["source"] = "merged_small_plants"
    return pd.concat(
        [plants.loc[~small], pd.DataFrame([residual], columns=plants.columns)],
        ignore_index=True,
    )


def _weighted_value(
    generators: pd.DataFrame,
    column: str,
) -> float | None:
    if generators.empty or column not in generators:
        return None

    values = pd.to_numeric(generators[column], errors="coerce")
    if values.isna().any() or not np.isfinite(values.to_numpy(dtype=float)).all():
        return None

    weights = pd.to_numeric(generators["p_nom"], errors="coerce")
    if weights.isna().any() or (weights < 0.0).any():
        msg = "Composed generator group has invalid p_nom values."
        raise ValueError(msg)

    total = float(weights.sum())
    if total > 0.0:
        return float(np.average(values, weights=weights))
    if values.nunique() == 1:
        return float(values.iloc[0])
    return None


def map_powerplant_zones(
    powerplants: pd.DataFrame,
    bus_to_zone: pd.DataFrame,
    *,
    busmap: Mapping[str, str] | pd.Series | None,
    available_zones: set[str],
) -> pd.DataFrame:
    """Map source or clustered buses to explicit bidding-zone buses."""
    validate_required_columns(
        bus_to_zone,
        {"bus", "bidding_zone"},
        table_name="Bus-to-bidding-zone mapping",
    )

    mapping = bus_to_zone.loc[:, ["bus", "bidding_zone"]].copy()
    for column in ("bus", "bidding_zone"):
        mapping[column] = mapping[column].map(_clean)
    if mapping.isna().any().any():
        msg = "Bus-to-bidding-zone mapping contains empty values."
        raise ValueError(msg)

    if mapping["bus"].duplicated(keep=False).any():
        buses = sorted(
            mapping.loc[mapping["bus"].duplicated(keep=False), "bus"].unique()
        )
        msg = f"Bus-to-bidding-zone mapping contains duplicate buses: {buses}."
        raise ValueError(msg)
    zone_by_bus = mapping.set_index("bus")["bidding_zone"].to_dict()

    if isinstance(busmap, pd.Series):
        if not busmap.index.is_unique:
            msg = "The network busmap must have unique source-bus indices."
            raise ValueError(msg)
        busmap_values = busmap.to_dict()
    else:
        busmap_values = dict(busmap or {})

    result = powerplants.copy()
    if "bidding_zone" not in result:
        result["bidding_zone"] = pd.NA

    for position, row in enumerate(result.itertuples(index=False)):
        current_zone = _clean(getattr(row, "bidding_zone", pd.NA))
        if current_zone is not None:
            continue

        source_bus = _clean(getattr(row, "bus", pd.NA))
        if source_bus is None:
            continue

        zones = {zone_by_bus[source_bus]} if source_bus in zone_by_bus else set()
        clustered_bus = _clean(busmap_values.get(source_bus))
        if clustered_bus in zone_by_bus:
            zones.add(zone_by_bus[clustered_bus])
        if source_bus in available_zones:
            zones.add(source_bus)
        if len(zones) > 1:
            msg = (
                f"Powerplant bus {source_bus!r} maps to multiple bidding "
                f"zones: {sorted(zones)}."
            )
            raise ValueError(msg)
        if zones:
            result.iat[
                position,
                result.columns.get_loc("bidding_zone"),
            ] = zones.pop()

    return result


EXPANSION_LABEL = "expansion"


def _source_extendable_mask(
    source_generators: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
) -> pd.Series:
    """Return the extendable flags of a composed fleet, rejecting mixed fleets."""
    if source_generators.empty or "p_nom_extendable" not in source_generators:
        return pd.Series(False, index=source_generators.index)
    extendable = source_generators["p_nom_extendable"].fillna(False).astype(bool)
    if extendable.any() and not extendable.all():
        msg = (
            f"Cannot preserve {bidding_zone}/{carrier} individually because "
            "the composed fleet mixes extendable and fixed generators."
        )
        raise ValueError(msg)
    return extendable


def _build_expansion_row(
    name: str,
    source_generators: pd.DataFrame,
    *,
    existing_capacity: float,
    marginal_cost: float | None,
    efficiency: float | None,
    p_min_pu: float | None,
    p_max_pu: float | None,
    availability: pd.Series | None,
    bidding_zone: str,
    carrier: str,
) -> dict[str, Any]:
    """Build the zero-capacity extendable generator for new capacity."""
    capital_cost = _weighted_value(source_generators, "capital_cost")
    if capital_cost is None:
        msg = (
            f"Extendable {bidding_zone}/{carrier} generators need a finite "
            "capital_cost to be represented as an expansion generator."
        )
        raise ValueError(msg)
    if marginal_cost is None or efficiency is None or availability is None:
        msg = (
            f"Cannot derive the expansion generator for {bidding_zone}/{carrier} "
            "from the composed fleet."
        )
        raise ValueError(msg)

    p_nom_max = float("inf")
    if "p_nom_max" in source_generators:
        limits = pd.to_numeric(source_generators["p_nom_max"], errors="coerce")
        if limits.notna().all() and np.isfinite(limits.to_numpy(dtype=float)).all():
            p_nom_max = max(float(limits.sum()) - existing_capacity, 0.0)

    return {
        "name": name,
        "plant_id": EXPANSION_LABEL,
        "plant_name": f"{bidding_zone} {carrier} expansion",
        "bidding_zone": bidding_zone,
        "bus": bidding_zone,
        "carrier": carrier,
        "source_carrier": carrier,
        "p_nom": 0.0,
        "p_nom_min": 0.0,
        "p_nom_max": p_nom_max,
        "p_nom_extendable": True,
        "capital_cost": capital_cost,
        "build_year": 0,
        "lifetime": float("inf"),
        "marginal_cost": marginal_cost,
        "marginal_cost_source": "network_zone_carrier",
        "efficiency": efficiency,
        "efficiency_source": "network_zone_carrier",
        "p_min_pu": p_min_pu if p_min_pu is not None else 0.0,
        "p_max_pu": (p_max_pu if p_max_pu is not None else float(availability.iloc[0])),
        "committable": False,
        "market_model_kind": "individual_expansion",
        "source_generator_count": len(source_generators),
        "source_capacity": float(
            pd.to_numeric(source_generators["p_nom"], errors="coerce").sum()
        ),
        "availability_source": "network_zone_carrier_common",
    }


def build_individual_generators(
    powerplants: pd.DataFrame,
    source_generators: pd.DataFrame,
    source_availability: pd.DataFrame,
    source_marginal_cost: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
    min_capacity_mw: float = 0.0,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Build one fixed-capacity generator and common/explicit profile per plant.

    Plants below ``min_capacity_mw`` are merged into a single residual
    generator that keeps their total capacity.

    Marginal cost and efficiency are taken from the plant supplement when
    present, otherwise from the composed zone/carrier fleet. Dynamic marginal
    costs and availability are inherited as capacity-weighted common profiles
    when the composed network contains them.
    """
    validate_required_columns(
        powerplants,
        {
            "plant_id",
            "name",
            "bidding_zone",
            "carrier",
            "capacity_mw",
        },
        table_name="Individual powerplant source",
    )
    if powerplants.empty:
        msg = (
            "No native or appended powerplants are available for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    plants = powerplants.copy()
    for column in ("plant_id", "name", "bidding_zone", "carrier"):
        plants[column] = plants[column].map(_clean)
        if plants[column].isna().any():
            msg = (
                "Individual powerplant source contains empty "
                f"{column!r} values for {bidding_zone}/{carrier}."
            )
            raise ValueError(msg)

    if plants["plant_id"].duplicated(keep=False).any():
        duplicates = sorted(
            plants.loc[plants["plant_id"].duplicated(keep=False), "plant_id"]
            .unique()
            .tolist()
        )
        msg = f"Individual powerplant IDs are duplicated: {duplicates}."
        raise ValueError(msg)

    plants = plants.loc[
        plants["bidding_zone"].eq(bidding_zone) & plants["carrier"].eq(carrier)
    ].copy()
    if plants.empty:
        msg = (
            "No native or appended powerplants are available for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)
    plants = _merge_small_plants(plants, min_capacity_mw)
    if source_availability.index.empty:
        msg = "Individual generator preservation requires network snapshots."
        raise ValueError(msg)

    if (
        "committable" in source_generators
        and source_generators["committable"].fillna(False).astype(bool).any()
    ):
        msg = (
            f"Cannot preserve {bidding_zone}/{carrier} individually because "
            "the composed fleet has unit-commitment constraints that cannot "
            "be mapped to source plants."
        )
        raise ValueError(msg)

    for column, default in _UNSUPPORTED_OPERATIONAL_ATTRIBUTES.items():
        if column not in source_generators:
            continue
        values = pd.to_numeric(source_generators[column], errors="coerce")
        active = values.notna() & ~np.isclose(values.fillna(default), default)
        if active.any():
            msg = (
                f"Cannot preserve {bidding_zone}/{carrier} individually "
                f"because composed {column!r} constraints cannot be mapped "
                "to source plants."
            )
            raise ValueError(msg)
    for column in _UNSUPPORTED_RAMP_ATTRIBUTES:
        if column in source_generators:
            values = pd.to_numeric(source_generators[column], errors="coerce")
            if values.notna().any():
                msg = (
                    f"Cannot preserve {bidding_zone}/{carrier} individually "
                    f"because composed {column!r} constraints cannot be mapped "
                    "to source plants."
                )
                raise ValueError(msg)

    base_marginal_cost = _weighted_value(source_generators, "marginal_cost")
    base_efficiency = _weighted_value(source_generators, "efficiency")
    base_p_min_pu = _weighted_value(source_generators, "p_min_pu")
    base_p_max_pu = _weighted_value(source_generators, "p_max_pu")

    common_availability: pd.Series | None = None
    common_marginal_cost: pd.Series | None = None
    if not source_generators.empty:
        weights = pd.to_numeric(source_generators["p_nom"], errors="coerce")
        if weights.isna().any() or (weights < 0.0).any():
            msg = "Composed generator group has invalid p_nom values."
            raise ValueError(msg)
        total_capacity = float(weights.sum())
        if total_capacity <= 0.0:
            msg = (
                f"Cannot derive common availability for {bidding_zone}/{carrier} "
                "from a zero-capacity composed fleet."
            )
            raise ValueError(msg)
        missing_profiles = source_generators.index.difference(
            source_availability.columns
        )
        if not missing_profiles.empty:
            msg = (
                "Composed generator availability is missing source units: "
                f"{missing_profiles.tolist()}."
            )
            raise ValueError(msg)
        common_availability = (
            source_availability.loc[:, source_generators.index]
            .mul(weights, axis="columns")
            .sum(axis="columns")
            / total_capacity
        )
        if not source_marginal_cost.empty:
            missing_cost_profiles = source_generators.index.difference(
                source_marginal_cost.columns
            )
            if not missing_cost_profiles.empty:
                msg = (
                    "Composed marginal-cost profiles are missing source "
                    f"units: {missing_cost_profiles.tolist()}."
                )
                raise ValueError(msg)
            common_marginal_cost = (
                source_marginal_cost.loc[:, source_generators.index]
                .mul(weights, axis="columns")
                .sum(axis="columns")
                / total_capacity
            )

    rows: list[dict[str, Any]] = []
    profiles: dict[str, pd.Series] = {}
    marginal_cost_profiles: dict[str, pd.Series] = {}
    names: set[str] = set()

    for _, plant in plants.iterrows():
        plant_id = str(plant["plant_id"])
        capacity = _numeric(
            plant["capacity_mw"],
            column="capacity_mw",
            plant_id=plant_id,
            positive=True,
        )

        marginal_cost_value = plant.get("marginal_cost", pd.NA)
        if pd.isna(marginal_cost_value):
            marginal_cost_value = base_marginal_cost
            marginal_cost_source = "network_zone_carrier"
        else:
            marginal_cost_source = "supplement"
        if marginal_cost_value is None or pd.isna(marginal_cost_value):
            msg = (
                f"Powerplant {plant_id!r} has no marginal_cost in its "
                "supplement or composed zone/carrier fleet."
            )
            raise ValueError(msg)
        marginal_cost = _numeric(
            marginal_cost_value,
            column="marginal_cost",
            plant_id=plant_id,
        )
        efficiency_value = plant.get("efficiency", pd.NA)
        if pd.isna(efficiency_value):
            efficiency_value = base_efficiency
            efficiency_source = "network_zone_carrier"
        else:
            efficiency_source = "powerplant_source"
        if efficiency_value is None or pd.isna(efficiency_value):
            msg = (
                f"Powerplant {plant_id!r} has no efficiency in its source "
                "record or composed zone/carrier fleet."
            )
            raise ValueError(msg)
        efficiency = _numeric(
            efficiency_value,
            column="efficiency",
            plant_id=plant_id,
            positive=True,
        )

        name = make_generator_name(
            bidding_zone,
            carrier,
            INDIVIDUAL_MODE_LABEL,
            plant_id,
        )
        if name in names:
            msg = f"Individual generator names are duplicated: {name!r}."
            raise ValueError(msg)
        names.add(name)
        if marginal_cost_source == "supplement" and common_marginal_cost is not None:
            marginal_cost_profiles[name] = pd.Series(
                marginal_cost,
                index=source_availability.index,
                dtype=float,
            )
        elif common_marginal_cost is not None:
            marginal_cost_profiles[name] = common_marginal_cost

        p_min_value = plant.get("p_min_pu", pd.NA)
        if pd.isna(p_min_value):
            p_min_value = base_p_min_pu if base_p_min_pu is not None else 0.0
            if p_min_value != 0.0:
                msg = (
                    f"Powerplant {plant_id!r} requires an explicit p_min_pu "
                    "supplement because the composed fleet has a non-zero "
                    "minimum output."
                )
                raise ValueError(msg)
        p_min_pu = _numeric(
            p_min_value,
            column="p_min_pu",
            plant_id=plant_id,
        )

        p_max_value = plant.get("p_max_pu", pd.NA)
        if not pd.isna(p_max_value):
            static_p_max_pu = _numeric(
                p_max_value,
                column="p_max_pu",
                plant_id=plant_id,
            )
            if not 0.0 <= static_p_max_pu <= 1.0:
                msg = f"Powerplant {plant_id!r} p_max_pu must be in [0, 1]."
                raise ValueError(msg)
            profile = pd.Series(
                static_p_max_pu,
                index=source_availability.index,
                dtype=float,
            )
            availability_source = "supplement"
        else:
            if common_availability is None:
                msg = (
                    f"Powerplant {plant_id!r} has no p_max_pu supplement "
                    "and no composed zone/carrier availability profile."
                )
                raise ValueError(msg)
            profile = common_availability
            static_p_max_pu = (
                base_p_max_pu if base_p_max_pu is not None else float(profile.iloc[0])
            )
            availability_source = "network_zone_carrier_common"

        if p_min_pu > 1.0 or p_min_pu < 0.0:
            msg = f"Powerplant {plant_id!r} p_min_pu must be in [0, 1]."
            raise ValueError(msg)
        if p_min_pu > static_p_max_pu:
            msg = f"Powerplant {plant_id!r} p_min_pu cannot exceed p_max_pu."
            raise ValueError(msg)

        build_year, lifetime = _plant_build_year_and_lifetime(plant, plant_id)

        row = {
            "name": name,
            "plant_id": plant_id,
            "plant_name": str(plant["name"]),
            "plant_source": plant.get("source", pd.NA),
            "plant_source_path": plant.get("source_path", pd.NA),
            "plant_source_row": plant.get("source_row", pd.NA),
            "bidding_zone": bidding_zone,
            "bus": bidding_zone,
            "carrier": carrier,
            "source_carrier": carrier,
            "p_nom": capacity,
            "p_nom_extendable": False,
            "build_year": build_year,
            "lifetime": lifetime,
            "marginal_cost": marginal_cost,
            "marginal_cost_source": marginal_cost_source,
            "efficiency": efficiency,
            "efficiency_source": efficiency_source,
            "p_min_pu": p_min_pu,
            "p_max_pu": static_p_max_pu,
            "committable": False,
            "market_model_kind": (
                "individual_residual" if plant_id == RESIDUAL_PLANT_ID else "individual"
            ),
            "source_generator_count": _plant_count(plant),
            "source_capacity": capacity,
            "availability_source": availability_source,
        }
        rows.append(row)
        profiles[name] = profile

    extendable = _source_extendable_mask(
        source_generators,
        bidding_zone=bidding_zone,
        carrier=carrier,
    )
    if extendable.any():
        expansion_name = make_generator_name(
            bidding_zone,
            carrier,
            INDIVIDUAL_MODE_LABEL,
            EXPANSION_LABEL,
        )
        if expansion_name in names:
            msg = f"Individual generator names are duplicated: {expansion_name!r}."
            raise ValueError(msg)
        expansion = _build_expansion_row(
            expansion_name,
            source_generators,
            existing_capacity=float(sum(row["p_nom"] for row in rows)),
            marginal_cost=base_marginal_cost,
            efficiency=base_efficiency,
            p_min_pu=base_p_min_pu,
            p_max_pu=base_p_max_pu,
            availability=common_availability,
            bidding_zone=bidding_zone,
            carrier=carrier,
        )
        rows.append(expansion)
        assert common_availability is not None
        profiles[expansion_name] = common_availability
        if common_marginal_cost is not None:
            marginal_cost_profiles[expansion_name] = common_marginal_cost

    generators = pd.DataFrame(rows).set_index("name")
    availability = pd.DataFrame(profiles, index=source_availability.index)
    marginal_costs = pd.DataFrame(
        marginal_cost_profiles,
        index=source_availability.index,
    )
    return generators, availability, marginal_costs


INDIVIDUAL_MODE_LABEL = "individual"
RESIDUAL_PLANT_ID = "residual"
