# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Create configurable generator offer segments."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from generator_resolution.common import (
    aggregate_available_capacity,
    capacity_weighted_average,
    make_generator_name,
    validate_required_columns,
)

REQUIRED_SEGMENT_COLUMNS = {
    "bidding_zone",
    "carrier",
    "segment",
    "capacity_share",
    "offer_price",
}

ABSOLUTE_COST_MODE = "absolute"
MARKUP_COST_MODE = "markup"

SUPPORTED_COST_MODES = {
    ABSOLUTE_COST_MODE,
    MARKUP_COST_MODE,
}


def load_segment_definitions(
    path: str | Path,
    *,
    share_tolerance: float = 1.0e-8,
    require_positive_shares: bool = True,
    require_monotonic_prices: bool = True,
) -> pd.DataFrame:
    """Load and validate generator segment definitions.

    Parameters
    ----------
    path:
        Path to the segment-definition CSV.
    share_tolerance:
        Absolute tolerance for checking that shares sum to one.
    require_positive_shares:
        Whether all capacity shares must be strictly positive.
    require_monotonic_prices:
        Whether offer prices must be non-decreasing in CSV order within
        every bidding-zone and carrier group.

    Returns
    -------
    pandas.DataFrame
        Validated segment definitions.
    """
    definitions_path = Path(path)

    if not definitions_path.exists():
        msg = (
            "Generator segment-definition file does not exist: "
            f"{definitions_path}"
        )
        raise FileNotFoundError(msg)

    definitions = pd.read_csv(definitions_path)

    validate_segment_definitions(
        definitions,
        share_tolerance=share_tolerance,
        require_positive_shares=require_positive_shares,
        require_monotonic_prices=require_monotonic_prices,
    )

    return definitions


def validate_segment_definitions(
    definitions: pd.DataFrame,
    *,
    share_tolerance: float = 1.0e-8,
    require_positive_shares: bool = True,
    require_monotonic_prices: bool = True,
) -> None:
    """Validate generator segment definitions."""
    validate_required_columns(
        definitions,
        REQUIRED_SEGMENT_COLUMNS,
        table_name="Generator segment-definition table",
    )

    if definitions.empty:
        msg = "Generator segment-definition table must not be empty."
        raise ValueError(msg)

    if share_tolerance <= 0.0:
        msg = "Segment share tolerance must be positive."
        raise ValueError(msg)

    duplicate_columns = [
        "bidding_zone",
        "carrier",
        "segment",
    ]
    duplicate_rows = definitions.duplicated(
        subset=duplicate_columns,
        keep=False,
    )

    if duplicate_rows.any():
        duplicates = definitions.loc[
            duplicate_rows,
            duplicate_columns,
        ]

        msg = (
            "Generator segment definitions contain duplicate "
            "bidding-zone/carrier/segment combinations:\n"
            f"{duplicates}"
        )
        raise ValueError(msg)

    capacity_shares = pd.to_numeric(
        definitions["capacity_share"],
        errors="coerce",
    )
    offer_prices = pd.to_numeric(
        definitions["offer_price"],
        errors="coerce",
    )

    if capacity_shares.isna().any():
        msg = "Generator segment capacity shares must be numeric."
        raise ValueError(msg)

    if offer_prices.isna().any():
        msg = "Generator segment offer prices must be numeric."
        raise ValueError(msg)

    if not np.isfinite(capacity_shares).all():
        msg = "Generator segment capacity shares must be finite."
        raise ValueError(msg)

    if not np.isfinite(offer_prices).all():
        msg = "Generator segment offer prices must be finite."
        raise ValueError(msg)

    if require_positive_shares:
        invalid_shares = capacity_shares <= 0.0
    else:
        invalid_shares = capacity_shares < 0.0

    if invalid_shares.any():
        invalid = definitions.loc[
            invalid_shares,
            [
                "bidding_zone",
                "carrier",
                "segment",
                "capacity_share",
            ],
        ]

        qualifier = "positive" if require_positive_shares else "non-negative"
        msg = (
            f"Generator segment capacity shares must be {qualifier}:\n"
            f"{invalid}"
        )
        raise ValueError(msg)

    definitions["capacity_share"] = capacity_shares
    definitions["offer_price"] = offer_prices

    grouped = definitions.groupby(
        [
            "bidding_zone",
            "carrier",
        ],
        sort=False,
        observed=True,
    )

    share_sums = grouped["capacity_share"].sum()
    invalid_share_sums = ~np.isclose(
        share_sums,
        1.0,
        atol=share_tolerance,
        rtol=0.0,
    )

    if invalid_share_sums.any():
        invalid = share_sums.loc[invalid_share_sums].rename(
            "capacity_share_sum"
        )

        msg = (
            "Generator segment capacity shares must sum to one for "
            "every bidding-zone/carrier combination:\n"
            f"{invalid}"
        )
        raise ValueError(msg)

    if require_monotonic_prices:
        for (bidding_zone, carrier), group in grouped:
            prices = group["offer_price"]

            if not prices.is_monotonic_increasing:
                details = group[
                    [
                        "segment",
                        "offer_price",
                    ]
                ]

                msg = (
                    "Generator segment offer prices must be "
                    "non-decreasing in CSV order for "
                    f"{bidding_zone}/{carrier}:\n{details}"
                )
                raise ValueError(msg)


def get_segment_definitions(
    definitions: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
) -> pd.DataFrame:
    """Select segment definitions for one bidding-zone/carrier pair."""
    selected = definitions.loc[
        definitions["bidding_zone"].eq(bidding_zone)
        & definitions["carrier"].eq(carrier)
    ].copy()

    if selected.empty:
        msg = (
            "No generator segment definitions are available for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    return selected


def build_segment_generators(
    generators: pd.DataFrame,
    definitions: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
    cost_mode: str,
) -> pd.DataFrame:
    """Create bidding segments for one bidding-zone/carrier fleet.

    Parameters
    ----------
    generators:
        Source generator attributes.
    definitions:
        Validated segment definitions.
    bidding_zone:
        Target bidding-zone bus.
    carrier:
        Source and resulting PyPSA carrier.
    cost_mode:
        Either ``absolute`` or ``markup``.

    Returns
    -------
    pandas.DataFrame
        Static attributes of the generated bidding segments.
    """
    validate_required_columns(
        generators,
        {
            "p_nom",
            "marginal_cost",
            "efficiency",
        },
        table_name="Source generator table",
    )

    if generators.empty:
        msg = (
            "Cannot create segments from an empty generator group for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    if cost_mode not in SUPPORTED_COST_MODES:
        msg = (
            f"Unsupported segment cost mode {cost_mode!r}. "
            f"Supported modes: {sorted(SUPPORTED_COST_MODES)}."
        )
        raise ValueError(msg)

    segment_definitions = get_segment_definitions(
        definitions,
        bidding_zone=bidding_zone,
        carrier=carrier,
    )

    capacities = pd.to_numeric(
        generators["p_nom"],
        errors="coerce",
    )

    if capacities.isna().any():
        msg = (
            "Source generator capacities contain missing or "
            f"non-numeric values for {bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    if (capacities < 0.0).any():
        msg = "Source generator capacities must be non-negative."
        raise ValueError(msg)

    total_capacity = float(capacities.sum())

    if total_capacity <= 0.0:
        msg = (
            f"Total source capacity must be positive for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    base_marginal_cost = capacity_weighted_average(
        generators["marginal_cost"],
        capacities,
        default=0.0,
    )
    efficiency = capacity_weighted_average(
        generators["efficiency"],
        capacities,
        default=1.0,
    )

    segment_rows: list[dict[str, Any]] = []

    for definition in segment_definitions.itertuples(index=False):
        segment_label = str(definition.segment)
        capacity_share = float(definition.capacity_share)
        offer_price = float(definition.offer_price)

        if cost_mode == ABSOLUTE_COST_MODE:
            marginal_cost = offer_price
        else:
            marginal_cost = base_marginal_cost + offer_price

        generator_name = make_generator_name(
            bidding_zone=bidding_zone,
            carrier=carrier,
            representation="segment",
            label=segment_label,
        )

        segment_rows.append(
            {
                "name": generator_name,
                "bus": bidding_zone,
                "bidding_zone": bidding_zone,
                "carrier": carrier,
                "p_nom": total_capacity * capacity_share,
                "marginal_cost": marginal_cost,
                "efficiency": efficiency,
                "p_min_pu": 0.0,
                "p_max_pu": 1.0,
                "committable": False,
                "p_nom_extendable": False,
                "market_model_kind": "segment",
                "source_carrier": carrier,
                "segment": segment_label,
                "capacity_share": capacity_share,
                "offer_price": offer_price,
                "cost_mode": cost_mode,
                "source_generator_count": int(len(generators)),
                "source_capacity": total_capacity,
            }
        )

    segments = pd.DataFrame(segment_rows).set_index(
        "name",
        drop=False,
    )

    resulting_capacity = float(segments["p_nom"].sum())

    if not np.isclose(
        resulting_capacity,
        total_capacity,
        atol=1.0e-6,
        rtol=1.0e-9,
    ):
        msg = (
            "Segment construction does not conserve installed capacity "
            f"for {bidding_zone}/{carrier}: source={total_capacity}, "
            f"segments={resulting_capacity}."
        )
        raise ValueError(msg)

    return segments


def build_segment_availability_profiles(
    generators: pd.DataFrame,
    availability: pd.DataFrame,
    segments: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
) -> pd.DataFrame:
    """Create capacity-conserving availability profiles for segments.

    Every segment receives the capacity-weighted aggregate availability
    factor of the source fleet. This conserves the total available
    capacity in every snapshot.
    """
    validate_required_columns(
        generators,
        {"p_nom"},
        table_name="Source generator table",
    )
    validate_required_columns(
        segments,
        {"p_nom"},
        table_name="Segment generator table",
    )

    if generators.empty:
        msg = (
            "Cannot create segment availability from an empty source "
            f"group for {bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    if segments.empty:
        msg = (
            "Cannot create availability profiles for an empty segment "
            f"group for {bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    capacities = pd.to_numeric(
        generators["p_nom"],
        errors="coerce",
    )

    if capacities.isna().any():
        msg = "Source generator capacities must be numeric."
        raise ValueError(msg)

    total_capacity = float(capacities.sum())

    if total_capacity <= 0.0:
        msg = (
            f"Total source capacity must be positive for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    source_available_capacity = aggregate_available_capacity(
        capacities=capacities,
        availability=availability,
    )
    aggregate_availability = source_available_capacity / total_capacity

    profiles = pd.DataFrame(
        {
            segment_name: aggregate_availability
            for segment_name in segments.index
        },
        index=availability.index,
    )

    segment_available_capacity = profiles.mul(
        segments["p_nom"],
        axis="columns",
    ).sum(axis="columns")

    if not np.allclose(
        segment_available_capacity,
        source_available_capacity,
        atol=1.0e-6,
        rtol=1.0e-9,
    ):
        msg = (
            "Segment availability profiles do not conserve available "
            f"capacity for {bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    return profiles