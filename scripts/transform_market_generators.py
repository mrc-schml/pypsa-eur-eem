# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Transform generators for the bidding-zone market model."""

import json
import logging
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pypsa
from generator_resolution.aggregate import (
    aggregate_generator_group,
    aggregate_generator_timeseries,
)
from generator_resolution.common import (
    aggregate_available_capacity,
    validate_available_capacity_conservation,
    validate_capacity_conservation,
)
from generator_resolution.policy import (
    AGGREGATE_MODE,
    INDIVIDUAL_MODE,
    SEGMENT_MODE,
    build_resolution_policy,
)
from generator_resolution.powerplants import load_native_powerplants
from generator_resolution.preserve import (
    build_individual_generators,
    map_powerplant_zones,
)
from generator_resolution.segment import (
    build_segment_availability_profiles,
    build_segment_generators,
    load_segment_definitions,
)
from generator_resolution.supplements import apply_powerplant_supplements

logger = logging.getLogger(__name__)

# Keep PyPSA's current object dtype for strings and silence the pandas 3 notice.
pypsa.options.api.legacy_string_dtype = True

GENERATOR_ATTRIBUTES = {
    "bus",
    "carrier",
    "p_nom",
    "p_nom_extendable",
    "p_nom_min",
    "p_nom_max",
    "capital_cost",
    "marginal_cost",
    "efficiency",
    "build_year",
    "lifetime",
    "p_min_pu",
    "p_max_pu",
    "committable",
}


def get_configured_carriers(
    market_model_config: dict[str, Any],
) -> set[str]:
    """Return carriers affected by the transformation."""
    resolution = market_model_config.get(
        "generator_resolution",
        {},
    )
    if not resolution.get("enabled", False):
        return set()

    configured = set()
    for mode in ("segment", "individual"):
        mode_config = resolution.get(mode, {})
        if mode_config.get("enabled", False):
            configured.update(
                str(carrier) for carrier in mode_config.get("carriers", [])
            )
    return configured


def get_generator_zones(
    network: pypsa.Network,
) -> pd.Series:
    """
    Return the bidding zone assigned to each generator.

    The input network must contain one electricity bus per
    bidding zone. Generator buses are interpreted as zone IDs.
    """
    generator_buses = network.generators["bus"].astype(str)
    available_buses = set(network.buses.index.astype(str))

    missing_buses = set(generator_buses) - available_buses

    if missing_buses:
        msg = (
            "Generators reference buses that are not present "
            f"in the network: {sorted(missing_buses)}."
        )
        raise ValueError(msg)

    return generator_buses.rename("bidding_zone")


def get_generator_availability(
    network: pypsa.Network,
    generator_names: pd.Index,
) -> pd.DataFrame:
    """Return dense per-unit availability for selected generators."""
    snapshots = network.snapshots

    static_availability = (
        network.generators.loc[generator_names, "p_max_pu"].fillna(1.0).astype(float)
    )

    availability = pd.DataFrame(
        {
            generator: static_availability.loc[generator]
            for generator in generator_names
        },
        index=snapshots,
        dtype=float,
    )

    dynamic_availability = network.generators_t.p_max_pu

    if dynamic_availability.empty:
        return availability

    available_columns = generator_names.intersection(dynamic_availability.columns)

    if available_columns.empty:
        return availability

    availability.loc[:, available_columns] = (
        dynamic_availability.loc[
            snapshots,
            available_columns,
        ]
        .astype(float)
        .fillna(static_availability.loc[available_columns])
    )

    return availability


def get_generator_marginal_cost_profiles(
    network: pypsa.Network,
    generator_names: pd.Index,
) -> pd.DataFrame:
    """Return dynamic marginal costs, filling gaps from static plant costs."""
    dynamic_costs = network.generators_t.marginal_cost
    available_columns = generator_names.intersection(dynamic_costs.columns)
    if dynamic_costs.empty or available_columns.empty:
        return pd.DataFrame(index=network.snapshots)

    profiles = dynamic_costs.reindex(
        index=network.snapshots,
        columns=generator_names,
    )
    static_costs = pd.to_numeric(
        network.generators.loc[generator_names, "marginal_cost"],
        errors="coerce",
    )
    profiles = profiles.fillna(static_costs)
    values = profiles.to_numpy(dtype=float)
    if np.isnan(values).any() or not np.isfinite(values).all():
        msg = "Generator marginal-cost profiles contain missing or invalid values."
        raise ValueError(msg)
    return profiles.astype(float)


def get_standard_generator_attributes(
    generator: pd.Series,
) -> dict[str, Any]:
    """Select supported PyPSA Generator attributes."""
    return {
        attribute: generator[attribute]
        for attribute in GENERATOR_ATTRIBUTES
        if attribute in generator.index and pd.notna(generator[attribute])
    }


def add_transformed_generator(
    network: pypsa.Network,
    name: str,
    generator: pd.Series,
) -> None:
    """Add a transformed generator's static attributes and metadata."""
    attributes = get_standard_generator_attributes(generator)

    network.add(
        "Generator",
        name,
        **attributes,
    )

    metadata = {
        "bidding_zone": generator.get(
            "bidding_zone",
            generator.get("bus"),
        ),
        "market_model_kind": generator.get(
            "market_model_kind",
        ),
        "source_generator_count": generator.get(
            "source_generator_count",
        ),
        "source_capacity": generator.get(
            "source_capacity",
        ),
        "source_carrier": generator.get("source_carrier"),
        "segment": generator.get("segment"),
        "capacity_share": generator.get("capacity_share"),
        "offer_price": generator.get("offer_price"),
        "cost_mode": generator.get("cost_mode"),
        "plant_id": generator.get("plant_id"),
        "plant_name": generator.get("plant_name"),
        "plant_source": generator.get("plant_source"),
        "plant_source_path": generator.get("plant_source_path"),
        "plant_source_row": generator.get("plant_source_row"),
        "marginal_cost_source": generator.get("marginal_cost_source"),
        "efficiency_source": generator.get("efficiency_source"),
        "availability_source": generator.get("availability_source"),
    }

    for attribute, value in metadata.items():
        if value is not None and pd.notna(value):
            network.generators.loc[
                name,
                attribute,
            ] = value


def add_transformed_profiles(
    network: pypsa.Network,
    availability: pd.DataFrame,
    marginal_cost: pd.DataFrame,
) -> None:
    """Attach availability and dynamic marginal-cost profiles in one step."""
    for attribute, profiles in (
        ("p_max_pu", availability),
        ("marginal_cost", marginal_cost),
    ):
        if profiles.empty:
            continue
        existing = getattr(network.generators_t, attribute)
        new_profiles = profiles.reindex(network.snapshots).astype(float)
        combined = pd.concat([existing, new_profiles], axis="columns", sort=False)
        setattr(network.generators_t, attribute, combined)


def build_capacity_summary(
    generators: pd.DataFrame,
) -> pd.Series:
    """Return installed capacity by bidding zone and carrier."""
    if generators.empty:
        return pd.Series(
            dtype=float,
            name="p_nom",
        )

    return (
        generators.groupby(
            ["bidding_zone", "carrier"],
            observed=True,
        )["p_nom"]
        .sum()
        .sort_index()
    )


def _plant_capacity_for_pair(
    powerplants: pd.DataFrame,
    pair: tuple[str, str],
) -> float:
    bidding_zone, carrier = pair
    selected = powerplants.loc[
        powerplants["bidding_zone"].eq(bidding_zone)
        & powerplants["carrier"].eq(carrier)
    ]
    capacities = pd.to_numeric(selected["capacity_mw"], errors="coerce")
    if capacities.isna().any() or not np.isfinite(capacities.to_numpy()).all():
        msg = (
            "Native powerplant capacity is missing or invalid for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)
    if (capacities < 0.0).any():
        msg = f"Native powerplant capacity is negative for {bidding_zone}/{carrier}."
        raise ValueError(msg)
    return float(capacities.sum())


def _capacity_close(left: float, right: float) -> bool:
    return bool(np.isclose(left, right, rtol=1.0e-9, atol=1.0e-6))


def transform_generators(
    network: pypsa.Network,
    market_model_config: dict[str, Any],
    segment_definitions: pd.DataFrame,
    *,
    native_powerplants: pd.DataFrame | None = None,
    bus_to_zone: pd.DataFrame | None = None,
    busmap: Mapping[str, str] | pd.Series | None = None,
    powerplant_supplements: Iterable[Mapping[str, Any]] = (),
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Transform configured generators and return audit tables."""
    resolution = market_model_config.get("generator_resolution", {})
    individual_config = resolution.get("individual", {})
    individual_carriers = {
        str(carrier).strip()
        for carrier in individual_config.get("carriers", [])
        if str(carrier).strip()
    }
    if (
        resolution.get("enabled", False)
        and individual_config.get("enabled", False)
        and not individual_carriers
    ):
        msg = "Individual generator preservation is enabled but has no carriers."
        raise ValueError(msg)

    carriers = get_configured_carriers(market_model_config)

    if not carriers:
        logger.info(
            "Generator resolution is disabled or no carriers "
            "are configured; leaving network unchanged."
        )
        return pd.DataFrame(), pd.DataFrame()

    generator_zones = get_generator_zones(network)
    source_generators = network.generators.loc[
        network.generators["carrier"].isin(carriers)
    ].copy()
    source_generators["bidding_zone"] = generator_zones.reindex(source_generators.index)

    available_zones = sorted(network.buses.index.astype(str))
    available_carriers = sorted(
        carriers | set(source_generators["carrier"].astype(str))
    )

    policy = build_resolution_policy(
        bidding_zones=available_zones,
        carriers=available_carriers,
        market_model_config=market_model_config,
    )

    # Only individual preservation can split extendable fleets into fixed
    # existing units plus an extendable expansion generator.
    extendable = source_generators.loc[
        source_generators["p_nom_extendable"].fillna(False).astype(bool)
    ]
    unsupported_extendable = [
        name
        for name, zone, carrier in extendable[["bidding_zone", "carrier"]]
        .reset_index()
        .itertuples(index=False, name=None)
        if policy[(str(zone), str(carrier))] != INDIVIDUAL_MODE
    ]
    if unsupported_extendable:
        msg = (
            "Generator transformation requires fixed installed capacities "
            "outside individually preserved zone/carrier pairs. Extendable "
            f"generators were found: {sorted(unsupported_extendable)}."
        )
        raise ValueError(msg)

    individual_pairs = {
        pair for pair, mode in policy.items() if mode == INDIVIDUAL_MODE
    }
    mapped_powerplants: pd.DataFrame | None = None
    supplemented_powerplants: pd.DataFrame | None = None
    supplement_audit = pd.DataFrame()
    if individual_pairs:
        if native_powerplants is None:
            msg = (
                "Individual generator preservation requires the native "
                "powerplant table."
            )
            raise ValueError(msg)
        if bus_to_zone is None:
            msg = (
                "Individual generator preservation requires an explicit "
                "bus-to-bidding-zone mapping."
            )
            raise ValueError(msg)

        mapped_powerplants = map_powerplant_zones(
            native_powerplants,
            bus_to_zone,
            busmap=busmap,
            available_zones=set(available_zones),
        )
        unresolved = mapped_powerplants.loc[
            mapped_powerplants["carrier"].isin(individual_carriers)
            & mapped_powerplants["bidding_zone"].isna()
        ]
        if not unresolved.empty:
            rows = unresolved["source_row"].tolist()
            msg = (
                "Individual powerplants have buses that cannot be mapped to "
                f"bidding zones (source rows: {rows})."
            )
            raise ValueError(msg)

        supplemented_powerplants, supplement_audit = apply_powerplant_supplements(
            mapped_powerplants,
            powerplant_supplements,
            available_zones=available_zones,
        )
        plants_before_by_id = mapped_powerplants.set_index("plant_id", drop=False)
        plants_after_by_id = supplemented_powerplants.set_index(
            "plant_id",
            drop=False,
        )
        for record in supplement_audit.to_dict(orient="records"):
            if record["action"] != "update":
                continue
            changed_columns = set(json.loads(record["changed_columns"]))
            if "bus" in changed_columns and "bidding_zone" not in changed_columns:
                msg = (
                    "A powerplant bus update must also set bidding_zone so "
                    "the source plant remains explicitly mapped."
                )
                raise ValueError(msg)
            plant_id = record["plant_id"]
            if (
                plant_id in plants_before_by_id.index
                and plant_id in plants_after_by_id.index
                and changed_columns.intersection({"bidding_zone", "carrier"})
            ):
                before_plant = plants_before_by_id.loc[plant_id]
                after_plant = plants_after_by_id.loc[plant_id]
                before_pair = (
                    str(before_plant["bidding_zone"]),
                    str(before_plant["carrier"]),
                )
                after_pair = (
                    str(after_plant["bidding_zone"]),
                    str(after_plant["carrier"]),
                )
                if before_pair != after_pair and (
                    before_pair[1] in individual_carriers
                    or after_pair[1] in individual_carriers
                ):
                    msg = (
                        "A supplement cannot move an individually preserved "
                        "plant between bidding zones or carriers; correct its "
                        "explicit bus-to-zone mapping instead."
                    )
                    raise ValueError(msg)
        unresolved = supplemented_powerplants.loc[
            supplemented_powerplants["carrier"].isin(individual_carriers)
            & supplemented_powerplants["bidding_zone"].isna()
        ]
        if not unresolved.empty:
            ids = unresolved["plant_id"].tolist()
            msg = (
                "Individual powerplants have no bidding-zone assignment "
                f"after supplements: {ids}."
            )
            raise ValueError(msg)
        invalid_zones = set(
            supplemented_powerplants.loc[
                supplemented_powerplants["carrier"].isin(individual_carriers),
                "bidding_zone",
            ]
            .dropna()
            .astype(str)
        ) - set(available_zones)
        if invalid_zones:
            msg = (
                "Individual powerplants map to unavailable bidding zones: "
                f"{sorted(invalid_zones)}."
            )
            raise ValueError(msg)

    availability = get_generator_availability(
        network=network,
        generator_names=source_generators.index,
    )

    capacity_before = build_capacity_summary(source_generators)

    transformed_static: list[pd.DataFrame] = []
    transformed_profiles: list[pd.DataFrame] = []
    transformed_marginal_costs: list[pd.DataFrame] = []

    segment_config = resolution.get("segment", {})
    cost_mode = segment_config.get("cost_mode", "absolute")
    network_pairs = {
        (str(zone), str(carrier))
        for zone, carrier in source_generators[["bidding_zone", "carrier"]].itertuples(
            index=False, name=None
        )
    }
    for bidding_zone, carrier in sorted(network_pairs | individual_pairs):
        pair = (bidding_zone, carrier)
        mode = policy[pair]
        group = source_generators.loc[
            source_generators["bidding_zone"].astype(str).eq(bidding_zone)
            & source_generators["carrier"].astype(str).eq(carrier)
        ]
        if mode != INDIVIDUAL_MODE and group.empty:
            continue

        group_availability = availability.loc[:, group.index]

        if mode == INDIVIDUAL_MODE:
            if supplemented_powerplants is None or mapped_powerplants is None:
                msg = (
                    "Individual generator preservation requires a loaded "
                    "and mapped powerplant source."
                )
                raise RuntimeError(msg)
            plant_group = supplemented_powerplants.loc[
                supplemented_powerplants["bidding_zone"].astype(str).eq(bidding_zone)
                & supplemented_powerplants["carrier"].astype(str).eq(carrier)
            ]
            if group.empty and plant_group.empty:
                logger.warning(
                    "Skipping individual preservation for %s/%s: no network "
                    "generators and no powerplants exist.",
                    bidding_zone,
                    carrier,
                )
                continue
            group_marginal_cost = get_generator_marginal_cost_profiles(
                network,
                group.index,
            )
            (
                transformed,
                profiles,
                marginal_cost_profiles,
            ) = build_individual_generators(
                powerplants=plant_group,
                source_generators=group,
                source_availability=group_availability,
                source_marginal_cost=group_marginal_cost,
                bidding_zone=bidding_zone,
                carrier=carrier,
                min_capacity_mw=float(individual_config.get("min_capacity_mw", 0.0)),
            )

        elif mode == SEGMENT_MODE:
            transformed = build_segment_generators(
                generators=group,
                definitions=segment_definitions,
                bidding_zone=bidding_zone,
                carrier=carrier,
                cost_mode=cost_mode,
            )
            marginal_cost_profiles = pd.DataFrame(index=availability.index)
            profiles = build_segment_availability_profiles(
                generators=group,
                availability=group_availability,
                segments=transformed,
                bidding_zone=bidding_zone,
                carrier=carrier,
            )

        elif mode == AGGREGATE_MODE:
            aggregate = aggregate_generator_group(
                generators=group,
                bidding_zone=bidding_zone,
                carrier=carrier,
            )
            transformed = aggregate.to_frame().T
            marginal_cost_profiles = pd.DataFrame(index=availability.index)
            profiles = aggregate_generator_timeseries(
                generators=group,
                availability=group_availability,
                bidding_zone=bidding_zone,
                carrier=carrier,
            )

        else:
            msg = f"Unsupported resolution mode {mode!r} for {bidding_zone}/{carrier}."
            raise ValueError(msg)

        transformed_static.append(transformed)
        transformed_profiles.append(profiles)
        transformed_marginal_costs.append(marginal_cost_profiles)

    if not transformed_static:
        msg = (
            "No configured generator groups are available for transformation "
            f"with carriers {sorted(carriers)}."
        )
        raise ValueError(msg)

    transformed_generators = pd.concat(
        transformed_static,
        axis="index",
    )

    transformed_availability = pd.concat(
        transformed_profiles,
        axis="columns",
        sort=False,
    )
    transformed_marginal_cost_profiles = pd.concat(
        transformed_marginal_costs,
        axis="columns",
        sort=False,
    )

    if not transformed_generators.index.is_unique:
        msg = "Transformed generator names must be unique."
        raise ValueError(msg)

    capacity_after = build_capacity_summary(transformed_generators)

    strict_pairs = sorted(network_pairs - individual_pairs)
    if strict_pairs:
        pair_index = pd.MultiIndex.from_tuples(
            strict_pairs,
            names=["bidding_zone", "carrier"],
        )
        validate_capacity_conservation(
            before=capacity_before.reindex(pair_index).dropna(),
            after=capacity_after.reindex(pair_index).dropna(),
        )

    if individual_pairs:
        assert mapped_powerplants is not None
        assert supplemented_powerplants is not None

    adjustment_pairs: set[tuple[str, str]] = set()
    if individual_pairs:
        if mapped_powerplants is None or supplemented_powerplants is None:
            msg = (
                "Individual generator preservation requires a loaded "
                "and mapped powerplant source."
            )
            raise RuntimeError(msg)
        plants_before_by_id = mapped_powerplants.set_index("plant_id", drop=False)
        plants_after_by_id = supplemented_powerplants.set_index("plant_id", drop=False)
        for record in supplement_audit.to_dict(orient="records"):
            if record["action"] != "update":
                continue
            changed_columns = set(json.loads(record["changed_columns"]))
            if "capacity_mw" not in changed_columns:
                continue
            plant_id = record["plant_id"]
            if plant_id in plants_before_by_id.index:
                before_plant = plants_before_by_id.loc[plant_id]
                adjustment_pairs.add(
                    (
                        str(before_plant["bidding_zone"]),
                        str(before_plant["carrier"]),
                    )
                )
            if plant_id in plants_after_by_id.index:
                after_plant = plants_after_by_id.loc[plant_id]
                adjustment_pairs.add(
                    (
                        str(after_plant["bidding_zone"]),
                        str(after_plant["carrier"]),
                    )
                )

    reconciliation = pd.concat(
        {
            "before_mw": capacity_before,
            "after_mw": capacity_after,
        },
        axis="columns",
    )
    if isinstance(reconciliation.index, pd.MultiIndex):
        reconciliation.index = reconciliation.index.set_names(
            ["bidding_zone", "carrier"]
        )
    for column in ["before_mw", "after_mw"]:
        reconciliation[column] = pd.to_numeric(
            reconciliation[column],
            errors="raise",
        ).astype(float)
    reconciliation["difference_mw"] = (
        reconciliation["after_mw"] - reconciliation["before_mw"]
    )
    reconciliation["native_before_mw"] = pd.NA
    reconciliation["native_after_mw"] = pd.NA
    reconciliation["appended_mw"] = 0.0
    reconciliation["supplement_adjustment"] = False

    for pair in sorted(individual_pairs):
        before_mw = float(capacity_before.get(pair, 0.0))
        after_mw = float(capacity_after.get(pair, 0.0))
        native_before_mw = _plant_capacity_for_pair(mapped_powerplants, pair)
        native_after_mw = _plant_capacity_for_pair(
            supplemented_powerplants,
            pair,
        )
        appended_ids = set(supplemented_powerplants["plant_id"]) - set(
            mapped_powerplants["plant_id"]
        )
        appended_mw = _plant_capacity_for_pair(
            supplemented_powerplants.loc[
                supplemented_powerplants["plant_id"].isin(appended_ids)
            ],
            pair,
        )
        has_adjustment = pair in adjustment_pairs

        if not _capacity_close(before_mw, native_before_mw) and not has_adjustment:
            msg = (
                "Native plant capacity does not reconcile with the composed "
                f"network for {pair[0]}/{pair[1]}: network={before_mw} MW, "
                f"native={native_before_mw} MW."
            )
            raise ValueError(msg)
        if not has_adjustment and not _capacity_close(
            after_mw,
            before_mw + appended_mw,
        ):
            msg = (
                "Individual generator capacity differs from the composed "
                f"capacity and declared additions for {pair[0]}/{pair[1]}: "
                f"network={before_mw} MW, after={after_mw} MW, "
                f"appended={appended_mw} MW."
            )
            raise ValueError(msg)
        if not _capacity_close(after_mw, native_after_mw):
            msg = (
                "Individual generator capacity does not match the corrected "
                f"plant table for {pair[0]}/{pair[1]}."
            )
            raise ValueError(msg)

        reconciliation.loc[pair, "before_mw"] = before_mw
        reconciliation.loc[pair, "after_mw"] = after_mw
        reconciliation.loc[pair, "difference_mw"] = after_mw - before_mw
        reconciliation.loc[pair, "native_before_mw"] = native_before_mw
        reconciliation.loc[pair, "native_after_mw"] = native_after_mw
        reconciliation.loc[pair, "appended_mw"] = appended_mw
        reconciliation.loc[pair, "supplement_adjustment"] = has_adjustment

    for (bidding_zone, carrier), group in transformed_generators.groupby(
        ["bidding_zone", "carrier"],
        observed=True,
    ):
        source_group = source_generators.loc[
            source_generators["bidding_zone"].eq(bidding_zone)
            & source_generators["carrier"].eq(carrier)
        ]

        before = aggregate_available_capacity(
            capacities=source_group["p_nom"],
            availability=availability.loc[
                :,
                source_group.index,
            ],
        )

        after = aggregate_available_capacity(
            capacities=group["p_nom"],
            availability=transformed_availability.loc[
                :,
                group.index,
            ],
        )

        pair = (str(bidding_zone), str(carrier))
        if pair not in individual_pairs:
            validate_available_capacity_conservation(
                before=before,
                after=after,
            )
        elif (
            not source_group.empty
            and not group.get("availability_source", pd.Series(dtype=str))
            .eq("supplement")
            .any()
        ):
            before_capacity = float(source_group["p_nom"].sum())
            after_capacity = float(group["p_nom"].sum())
            if before_capacity > 0.0:
                expected = before * (after_capacity / before_capacity)
                validate_available_capacity_conservation(
                    before=expected,
                    after=after,
                )

    source_names = source_generators.index

    existing_names = network.generators.index.difference(source_names)

    collisions = transformed_generators.index.intersection(existing_names)

    if not collisions.empty:
        msg = (
            "Transformed generator names conflict with "
            f"existing generators: {collisions.tolist()}."
        )
        raise ValueError(msg)

    for name in source_names:
        network.remove("Generator", name)

    for name, generator in transformed_generators.iterrows():
        add_transformed_generator(
            network=network,
            name=str(name),
            generator=generator,
        )

    add_transformed_profiles(
        network=network,
        availability=transformed_availability,
        marginal_cost=transformed_marginal_cost_profiles,
    )

    audit_columns = [
        "action",
        "mode",
        "name",
        "plant_id",
        "plant_name",
        "bidding_zone",
        "carrier",
        "market_model_kind",
        "segment",
        "p_nom",
        "capacity_share",
        "marginal_cost",
        "offer_price",
        "cost_mode",
        "source_generator_count",
        "source_capacity",
        "plant_source",
        "plant_source_path",
        "plant_source_row",
        "supplement_path",
        "match_on",
        "match_value",
        "changed_columns",
        "marginal_cost_source",
        "efficiency_source",
        "availability_source",
    ]

    generator_audit = transformed_generators.reset_index(drop=True).copy()
    generator_audit["action"] = "generator"
    generator_audit["mode"] = generator_audit["market_model_kind"]
    generator_audit = generator_audit.reindex(columns=audit_columns)
    if not supplement_audit.empty:
        supplement_rows = supplement_audit.copy()
        supplement_rows["mode"] = "supplement"
        supplement_rows["name"] = supplement_rows.get("plant_name", pd.NA)
        supplement_rows["p_nom"] = supplement_rows.get("capacity_mw", pd.NA)
        generator_audit = pd.concat(
            [
                generator_audit,
                supplement_rows.reindex(columns=audit_columns),
            ],
            ignore_index=True,
            sort=False,
        )
    audit = generator_audit.sort_values(
        ["action", "bidding_zone", "carrier", "name"],
        na_position="last",
    )

    reconciliation = reconciliation.reset_index()

    return audit, reconciliation


def main() -> None:
    """Run the market-generator transformation."""
    snakemake_context = globals().get("snakemake")
    if snakemake_context is None:
        from scripts._helpers import mock_snakemake

        snakemake_context = mock_snakemake("transform_market_generators")

    market_model_config = snakemake_context.params.market_model
    network = pypsa.Network(snakemake_context.input.network)

    resolution = market_model_config.get(
        "generator_resolution",
        {},
    )
    segment_config = resolution.get(
        "segment",
        {},
    )

    if resolution.get("enabled", False) and segment_config.get("enabled", False):
        validation_config = segment_config.get(
            "validation",
            {},
        )

        definitions = load_segment_definitions(
            snakemake_context.input.segment_definitions,
            share_tolerance=validation_config.get(
                "share_tolerance",
                1.0e-8,
            ),
            require_positive_shares=validation_config.get(
                "require_positive_shares",
                True,
            ),
            require_monotonic_prices=validation_config.get(
                "require_monotonic_prices",
                True,
            ),
        )

    else:
        definitions = pd.DataFrame()

    native_powerplants = None
    bus_to_zone = None
    busmap = None
    powerplant_supplements: Iterable[Mapping[str, Any]] = ()
    individual_config = resolution.get("individual", {})
    powerplants_config = resolution.get("powerplants", {})
    if resolution.get("enabled", False) and individual_config.get(
        "enabled",
        False,
    ):
        if not powerplants_config.get("use_pypsa_eur_output", True):
            msg = (
                "Individual generator preservation currently requires "
                "market_model.generator_resolution.powerplants."
                "use_pypsa_eur_output=true."
            )
            raise ValueError(msg)

        native_powerplants = load_native_powerplants(
            snakemake_context.input.native_powerplants
        )
        bus_to_zone = pd.read_csv(
            snakemake_context.input.bus_to_zone,
            dtype={"bus": "string", "bidding_zone": "string"},
        )
        busmap_frame = pd.read_csv(
            snakemake_context.input.busmap,
            index_col=0,
        )
        if busmap_frame.shape[1] != 1:
            msg = "The network busmap must contain exactly one mapped-bus column."
            raise ValueError(msg)
        busmap = busmap_frame.iloc[:, 0]
        busmap.index = busmap.index.astype("string")
        busmap = busmap.astype("string")
        powerplant_supplements = powerplants_config.get("supplements", [])

    audit, reconciliation = transform_generators(
        network=network,
        market_model_config=market_model_config,
        segment_definitions=definitions,
        native_powerplants=native_powerplants,
        bus_to_zone=bus_to_zone,
        busmap=busmap,
        powerplant_supplements=powerplant_supplements,
    )

    for output_path in snakemake_context.output:
        Path(output_path).parent.mkdir(
            parents=True,
            exist_ok=True,
        )

    network.export_to_netcdf(snakemake_context.output.network)

    audit.to_csv(
        snakemake_context.output.audit,
        index=False,
    )

    reconciliation.to_csv(
        snakemake_context.output.reconciliation,
        index=False,
    )


if __name__ == "__main__":
    main()
