# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Aggregate generators by bidding zone and carrier."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from generator_resolution.common import (
    aggregate_available_capacity,
    capacity_weighted_average,
    make_generator_name,
    validate_required_columns,
)


def _get_aggregation_weights(
    generators: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
) -> pd.Series:
    """Return robust weights for aggregating generator attributes and profiles.

    Installed capacity is preferred. If the group has zero installed capacity,
    finite positive ``p_nom_max`` is used as a proxy for expansion potential.
    If neither provides positive weights, equal weighting is used.
    """
    capacities = pd.to_numeric(
        generators["p_nom"],
        errors="coerce",
    )

    if capacities.isna().any():
        msg = (
            "Generator capacities contain missing or non-numeric "
            f"values for {bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    if (capacities < 0.0).any():
        msg = (
            "Generator capacities must be non-negative for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    if capacities.sum() > 0.0:
        return capacities.astype(float)

    if "p_nom_max" in generators.columns:
        expansion_weights = pd.to_numeric(
            generators["p_nom_max"],
            errors="coerce",
        )

        expansion_weights = (
            expansion_weights
            .replace([np.inf, -np.inf], np.nan)
            .fillna(0.0)
            .clip(lower=0.0)
        )

        if expansion_weights.sum() > 0.0:
            return expansion_weights.astype(float)

    return pd.Series(
        1.0,
        index=generators.index,
        dtype=float,
    )


def aggregate_generator_group(
    generators: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
) -> pd.Series:
    """Aggregate one bidding-zone and carrier generator group.

    Parameters
    ----------
    generators:
        Static generator attributes. The index must contain the source
        generator names.
    bidding_zone:
        Target bidding-zone bus.
    carrier:
        PyPSA carrier name.

    Returns
    -------
    pandas.Series
        Static attributes of the aggregated generator.
    """
    validate_required_columns(
        generators,
        {
            "p_nom",
            "marginal_cost",
            "efficiency",
        },
        table_name="Generator table",
    )

    if generators.empty:
        msg = (
            "Cannot aggregate an empty generator group for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    capacities = pd.to_numeric(
        generators["p_nom"],
        errors="coerce",
    )

    if capacities.isna().any():
        msg = (
            "Generator capacities contain missing or non-numeric "
            f"values for {bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    if (capacities < 0.0).any():
        msg = (
            "Generator capacities must be non-negative for "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    total_capacity = float(capacities.sum())

    weights = _get_aggregation_weights(
        generators,
        bidding_zone=bidding_zone,
        carrier=carrier,
    )

    generator_name = make_generator_name(
        bidding_zone=bidding_zone,
        carrier=carrier,
        representation="aggregate",
    )

    p_min_pu = generators.get(
        "p_min_pu",
        pd.Series(
            0.0,
            index=generators.index,
            dtype=float,
        ),
    )
    p_max_pu = generators.get(
        "p_max_pu",
        pd.Series(
            1.0,
            index=generators.index,
            dtype=float,
        ),
    )

    attributes: dict[str, Any] = {
        "name": generator_name,
        "bus": bidding_zone,
        "bidding_zone": bidding_zone,
        "carrier": carrier,
        "p_nom": total_capacity,
        "marginal_cost": capacity_weighted_average(
            generators["marginal_cost"],
            weights,
            default=0.0,
        ),
        "efficiency": capacity_weighted_average(
            generators["efficiency"],
            weights,
            default=1.0,
        ),
        "p_min_pu": capacity_weighted_average(
            p_min_pu,
            weights,
            default=0.0,
        ),
        "p_max_pu": capacity_weighted_average(
            p_max_pu,
            weights,
            default=1.0,
        ),
        "committable": False,
        "p_nom_extendable": False,
        "market_model_kind": "aggregate",
        "source_generator_count": int(len(generators)),
        "source_capacity": total_capacity,
    }

    return pd.Series(
        attributes,
        name=generator_name,
    )


def aggregate_generator_timeseries(
    generators: pd.DataFrame,
    availability: pd.DataFrame,
    *,
    bidding_zone: str,
    carrier: str,
) -> pd.DataFrame:
    """Aggregate generator availability into one per-unit profile.

    Parameters
    ----------
    generators:
        Static generator attributes containing ``p_nom``.
    availability:
        Per-unit availability with snapshots as rows and source
        generators as columns.
    bidding_zone:
        Target bidding-zone bus.
    carrier:
        PyPSA carrier name.

    Returns
    -------
    pandas.DataFrame
        One-column per-unit availability profile for the aggregated
        generator.
    """
    validate_required_columns(
        generators,
        {"p_nom"},
        table_name="Generator table",
    )

    if generators.empty:
        msg = (
            "Cannot aggregate time series for an empty generator group "
            f"for {bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    weights = _get_aggregation_weights(
        generators,
        bidding_zone=bidding_zone,
        carrier=carrier,
    )

    missing_generators = generators.index.difference(
        availability.columns
    )

    if not missing_generators.empty:
        msg = (
            "Availability data are missing for generators "
            f"{missing_generators.tolist()} in "
            f"{bidding_zone}/{carrier}."
        )
        raise ValueError(msg)

    available_capacity = aggregate_available_capacity(
        capacities=weights,
        availability=availability,
    )

    total_weight = float(weights.sum())

    generator_name = make_generator_name(
        bidding_zone=bidding_zone,
        carrier=carrier,
        representation="aggregate",
    )

    per_unit_availability = available_capacity / total_weight

    return pd.DataFrame(
        {
            generator_name: per_unit_availability,
        },
        index=availability.index,
    )