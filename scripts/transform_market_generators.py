# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Transform generators for the bidding-zone market model."""

import logging
from pathlib import Path
from typing import Any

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
    SEGMENT_MODE,
    build_resolution_policy,
)
from generator_resolution.segment import (
    build_segment_availability_profiles,
    build_segment_generators,
    load_segment_definitions,
)

logger = logging.getLogger(__name__)

GENERATOR_ATTRIBUTES = {
    "bus",
    "carrier",
    "p_nom",
    "p_nom_extendable",
    "marginal_cost",
    "efficiency",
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
    segment = resolution.get("segment", {})

    if not resolution.get("enabled", False):
        return set()

    if not segment.get("enabled", False):
        return set()

    return {
        str(carrier)
        for carrier in segment.get("carriers", [])
    }


def get_generator_zones(
    network: pypsa.Network,
) -> pd.Series:
    """Return the bidding zone assigned to each generator.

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
        network.generators.loc[generator_names, "p_max_pu"]
        .fillna(1.0)
        .astype(float)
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

    available_columns = generator_names.intersection(
        dynamic_availability.columns
    )

    if available_columns.empty:
        return availability

    availability.loc[:, available_columns] = (
        dynamic_availability.loc[
            snapshots,
            available_columns,
        ]
        .astype(float)
        .fillna(
            static_availability.loc[available_columns]
        )
    )

    return availability


def get_standard_generator_attributes(
    generator: pd.Series,
) -> dict[str, Any]:
    """Select supported PyPSA Generator attributes."""
    return {
        attribute: generator[attribute]
        for attribute in GENERATOR_ATTRIBUTES
        if attribute in generator.index
        and pd.notna(generator[attribute])
    }


def add_transformed_generator(
    network: pypsa.Network,
    name: str,
    generator: pd.Series,
    availability: pd.Series,
) -> None:
    """Add a transformed generator and its availability profile."""
    attributes = get_standard_generator_attributes(generator)

    network.add(
        "Generator",
        name,
        **attributes,
    )

    network.generators_t.p_max_pu.loc[
        network.snapshots,
        name,
    ] = availability.reindex(network.snapshots).astype(float)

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
    }

    for attribute, value in metadata.items():
        if value is not None and pd.notna(value):
            network.generators.loc[
                name,
                attribute,
            ] = value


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


def transform_generators(
    network: pypsa.Network,
    market_model_config: dict[str, Any],
    segment_definitions: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Transform configured generators and return audit tables."""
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

    if source_generators.empty:
        msg = (
            "None of the configured segmentation carriers "
            f"are present in the network: {sorted(carriers)}."
        )
        raise ValueError(msg)

    source_generators["bidding_zone"] = generator_zones.loc[
        source_generators.index
    ]

    if source_generators["p_nom_extendable"].any():
        msg = (
            "Generator segmentation currently requires fixed "
            "installed capacities. Extendable generators were found."
        )
        raise ValueError(msg)

    available_zones = sorted(
        source_generators["bidding_zone"].unique()
    )
    available_carriers = sorted(
        source_generators["carrier"].unique()
    )

    policy = build_resolution_policy(
        bidding_zones=available_zones,
        carriers=available_carriers,
        market_model_config=market_model_config,
    )

    availability = get_generator_availability(
        network=network,
        generator_names=source_generators.index,
    )

    capacity_before = build_capacity_summary(
        source_generators
    )

    transformed_static: list[pd.DataFrame] = []
    transformed_profiles: list[pd.DataFrame] = []

    segment_config = market_model_config[
        "generator_resolution"
    ]["segment"]

    cost_mode = segment_config.get(
        "cost_mode",
        "absolute",
    )

    grouped = source_generators.groupby(
        ["bidding_zone", "carrier"],
        sort=True,
        observed=True,
    )

    for (bidding_zone, carrier), group in grouped:
        mode = policy[
            (str(bidding_zone), str(carrier))
        ]

        group_availability = availability.loc[
            :,
            group.index,
        ]

        if mode == SEGMENT_MODE:
            transformed = build_segment_generators(
                generators=group,
                definitions=segment_definitions,
                bidding_zone=str(bidding_zone),
                carrier=str(carrier),
                cost_mode=cost_mode,
            )

            profiles = build_segment_availability_profiles(
                generators=group,
                availability=group_availability,
                segments=transformed,
                bidding_zone=str(bidding_zone),
                carrier=str(carrier),
            )

        elif mode == AGGREGATE_MODE:
            aggregate = aggregate_generator_group(
                generators=group,
                bidding_zone=str(bidding_zone),
                carrier=str(carrier),
            )

            transformed = aggregate.to_frame().T

            profiles = aggregate_generator_timeseries(
                generators=group,
                availability=group_availability,
                bidding_zone=str(bidding_zone),
                carrier=str(carrier),
            )

        else:
            msg = (
                f"Unsupported resolution mode {mode!r} "
                f"for {bidding_zone}/{carrier}."
            )
            raise ValueError(msg)

        transformed_static.append(transformed)
        transformed_profiles.append(profiles)

    transformed_generators = pd.concat(
        transformed_static,
        axis="index",
    )

    transformed_availability = pd.concat(
        transformed_profiles,
        axis="columns",
        sort=False,
    )

    if not transformed_generators.index.is_unique:
        msg = "Transformed generator names must be unique."
        raise ValueError(msg)

    capacity_after = build_capacity_summary(
        transformed_generators
    )

    validate_capacity_conservation(
        before=capacity_before,
        after=capacity_after,
    )

    for (bidding_zone, carrier), group in (
        transformed_generators.groupby(
            ["bidding_zone", "carrier"],
            observed=True,
        )
    ):
        source_group = source_generators.loc[
            source_generators["bidding_zone"].eq(
                bidding_zone
            )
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

        validate_available_capacity_conservation(
            before=before,
            after=after,
        )

    source_names = source_generators.index

    existing_names = network.generators.index.difference(
        source_names
    )

    collisions = transformed_generators.index.intersection(
        existing_names
    )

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
            availability=transformed_availability[
                str(name)
            ],
        )

    audit_columns = [
        "name",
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
    ]

    audit = (
        transformed_generators.reset_index(drop=True)
        .reindex(columns=audit_columns)
        .sort_values(
            ["bidding_zone", "carrier", "name"]
        )
    )

    reconciliation = pd.concat(
        {
            "before_mw": capacity_before,
            "after_mw": capacity_after,
        },
        axis="columns",
    )

    for column in ["before_mw", "after_mw"]:
        reconciliation[column] = pd.to_numeric(
            reconciliation[column],
            errors="raise",
        ).astype(float)

    reconciliation["difference_mw"] = (
        reconciliation["after_mw"]
        - reconciliation["before_mw"]
    )

    reconciliation = reconciliation.reset_index()

    return audit, reconciliation


def main() -> None:
    """Run the market-generator transformation."""
    market_model_config = snakemake.params.market_model

    network = pypsa.Network(
        snakemake.input.network
    )

    resolution = market_model_config.get(
        "generator_resolution",
        {},
    )
    segment_config = resolution.get(
        "segment",
        {},
    )

    if (
        resolution.get("enabled", False)
        and segment_config.get("enabled", False)
    ):
        validation_config = segment_config.get(
            "validation",
            {},
        )

        definitions = load_segment_definitions(
            snakemake.input.segment_definitions,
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

    audit, reconciliation = transform_generators(
        network=network,
        market_model_config=market_model_config,
        segment_definitions=definitions,
    )

    for output_path in snakemake.output:
        Path(output_path).parent.mkdir(
            parents=True,
            exist_ok=True,
        )

    network.export_to_netcdf(
        snakemake.output.network
    )

    audit.to_csv(
        snakemake.output.audit,
        index=False,
    )

    reconciliation.to_csv(
        snakemake.output.reconciliation,
        index=False,
    )


if __name__ == "__main__":
    main()