# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Shared utilities for transforming and validating generators."""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import pandas as pd


def capacity_weighted_average(
    values: pd.Series,
    capacities: pd.Series,
    *,
    default: float = 0.0,
) -> float:
    """Calculate a capacity-weighted average.

    Missing values are replaced with ``default``. Capacities must be
    finite and non-negative.

    Parameters
    ----------
    values:
        Values indexed by generator.
    capacities:
        Nominal capacities indexed by generator.
    default:
        Value used for missing entries and zero total capacity.

    Returns
    -------
    float
        Capacity-weighted average.
    """
    values, capacities = values.align(capacities, join="right")

    values = pd.to_numeric(values, errors="coerce").fillna(default)
    capacities = pd.to_numeric(capacities, errors="coerce")

    if capacities.isna().any():
        msg = "Generator capacities contain missing or non-numeric values."
        raise ValueError(msg)

    if not np.isfinite(capacities).all():
        msg = "Generator capacities must be finite."
        raise ValueError(msg)

    if (capacities < 0.0).any():
        msg = "Generator capacities must be non-negative."
        raise ValueError(msg)

    total_capacity = float(capacities.sum())

    if np.isclose(total_capacity, 0.0):
        return float(default)

    return float(np.average(values, weights=capacities))


def make_generator_name(
    bidding_zone: str,
    carrier: str,
    representation: str,
    label: str | None = None,
) -> str:
    """Create a deterministic name for a transformed generator.

    Parameters
    ----------
    bidding_zone:
        Bidding-zone identifier.
    carrier:
        PyPSA carrier name.
    representation:
        Resolution mode, such as ``aggregate`` or ``segment``.
    label:
        Optional label, such as a segment identifier.

    Returns
    -------
    str
        Deterministic generator name.
    """
    parts = [
        str(bidding_zone).strip(),
        str(carrier).strip(),
        str(representation).strip(),
    ]

    if label is not None:
        parts.append(str(label).strip())

    if any(not part for part in parts):
        msg = "Generator name components must be non-empty strings."
        raise ValueError(msg)

    return "::".join(parts)


def aggregate_available_capacity(
    capacities: pd.Series,
    availability: pd.DataFrame,
) -> pd.Series:
    """Calculate total available capacity for every snapshot.

    Parameters
    ----------
    capacities:
        Nominal capacities indexed by generator.
    availability:
        Per-unit availability with snapshots as rows and generators as
        columns.

    Returns
    -------
    pandas.Series
        Total available capacity in MW for every snapshot.
    """
    missing_generators = capacities.index.difference(
        availability.columns
    )

    if not missing_generators.empty:
        msg = (
            "Availability profiles are missing generators: "
            f"{missing_generators.tolist()}."
        )
        raise ValueError(msg)

    capacities = pd.to_numeric(capacities, errors="coerce")

    if capacities.isna().any():
        msg = "Generator capacities contain missing or non-numeric values."
        raise ValueError(msg)

    if (capacities < 0.0).any():
        msg = "Generator capacities must be non-negative."
        raise ValueError(msg)

    aligned_availability = availability.loc[
        :,
        capacities.index,
    ].astype(float)

    if aligned_availability.isna().any().any():
        msg = "Availability profiles contain missing values."
        raise ValueError(msg)

    if not np.isfinite(aligned_availability.to_numpy()).all():
        msg = "Availability profiles must be finite."
        raise ValueError(msg)

    return aligned_availability.mul(
        capacities,
        axis="columns",
    ).sum(axis="columns")


def validate_capacity_conservation(
    before: pd.Series,
    after: pd.Series,
    *,
    relative_tolerance: float = 1.0e-9,
    absolute_tolerance: float = 1.0e-6,
) -> None:
    """Validate installed capacity by bidding zone and carrier.

    Parameters
    ----------
    before:
        Installed capacity before transformation.
    after:
        Installed capacity after transformation.
    relative_tolerance:
        Relative comparison tolerance.
    absolute_tolerance:
        Absolute comparison tolerance in MW.
    """
    before_aligned, after_aligned = before.align(
        after,
        join="outer",
        fill_value=0.0,
    )

    differences = after_aligned - before_aligned
    allowed_differences = (
        absolute_tolerance
        + relative_tolerance * before_aligned.abs()
    )

    invalid = differences.abs() > allowed_differences

    if invalid.any():
        details = pd.DataFrame(
            {
                "before_mw": before_aligned.loc[invalid],
                "after_mw": after_aligned.loc[invalid],
                "difference_mw": differences.loc[invalid],
            }
        )

        msg = (
            "Installed generator capacity is not conserved:\n"
            f"{details}"
        )
        raise ValueError(msg)


def validate_available_capacity_conservation(
    before: pd.Series,
    after: pd.Series,
    *,
    relative_tolerance: float = 1.0e-9,
    absolute_tolerance: float = 1.0e-6,
) -> None:
    """Validate available capacity for every snapshot.

    Parameters
    ----------
    before:
        Available capacity before transformation in MW.
    after:
        Available capacity after transformation in MW.
    relative_tolerance:
        Relative comparison tolerance.
    absolute_tolerance:
        Absolute comparison tolerance in MW.
    """
    before_aligned, after_aligned = before.align(
        after,
        join="outer",
    )

    if before_aligned.isna().any() or after_aligned.isna().any():
        msg = (
            "Available-capacity series do not contain the same "
            "snapshots."
        )
        raise ValueError(msg)

    differences = after_aligned - before_aligned
    allowed_differences = (
        absolute_tolerance
        + relative_tolerance * before_aligned.abs()
    )

    invalid = differences.abs() > allowed_differences

    if invalid.any():
        details = pd.DataFrame(
            {
                "before_mw": before_aligned.loc[invalid],
                "after_mw": after_aligned.loc[invalid],
                "difference_mw": differences.loc[invalid],
            }
        ).head(20)

        msg = (
            "Hourly available generator capacity is not conserved. "
            f"First mismatches:\n{details}"
        )
        raise ValueError(msg)


def validate_required_columns(
    table: pd.DataFrame,
    required_columns: Iterable[str],
    *,
    table_name: str,
) -> None:
    """Validate that a table contains all required columns."""
    required = set(required_columns)
    missing = required.difference(table.columns)

    if missing:
        msg = (
            f"{table_name} is missing required columns: "
            f"{sorted(missing)}."
        )
        raise ValueError(msg)