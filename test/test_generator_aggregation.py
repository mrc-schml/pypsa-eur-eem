# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Tests for zonal generator aggregation utilities."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.append("./scripts")

from generator_resolution.aggregate import (
    aggregate_generator_group,
    aggregate_generator_timeseries,
)
from generator_resolution.common import (
    aggregate_available_capacity,
    capacity_weighted_average,
    validate_available_capacity_conservation,
    validate_capacity_conservation,
)

TEST_DATA = Path(__file__).parent / "test_data" / "market_model"


def load_generators():
    return pd.read_csv(
        TEST_DATA / "toy_generators.csv",
        index_col="name",
    )


def test_capacity_weighted_average():
    values = pd.Series(
        [70.0, 90.0],
        index=["DE_CCGT_1", "DE_CCGT_2"],
    )
    capacities = pd.Series(
        [400.0, 600.0],
        index=values.index,
    )

    result = capacity_weighted_average(
        values=values,
        capacities=capacities,
    )

    assert np.isclose(result, 82.0)


def test_aggregate_generator_group():
    generators = load_generators()
    group = generators.query(
        "bidding_zone == 'DE-LU' and carrier == 'CCGT'"
    )

    result = aggregate_generator_group(
        group,
        bidding_zone="DE-LU",
        carrier="CCGT",
    )

    assert result.name == "DE-LU::CCGT::aggregate"
    assert np.isclose(result["p_nom"], 1000.0)
    assert np.isclose(result["marginal_cost"], 82.0)
    assert np.isclose(result["efficiency"], 0.604)
    assert result["market_model_kind"] == "aggregate"
    assert result["source_generator_count"] == 2


def test_aggregate_availability_conserves_available_capacity():
    generators = load_generators()
    group = generators.query(
        "bidding_zone == 'DE-LU' and carrier == 'CCGT'"
    )

    snapshots = pd.date_range(
        "2023-01-01",
        periods=3,
        freq="h",
    )

    availability = pd.DataFrame(
        {
            "DE_CCGT_1": [1.0, 0.5, 0.0],
            "DE_CCGT_2": [0.5, 1.0, 0.8],
        },
        index=snapshots,
    )

    aggregate = aggregate_generator_timeseries(
        generators=group,
        availability=availability,
        bidding_zone="DE-LU",
        carrier="CCGT",
    )

    before = aggregate_available_capacity(
        capacities=group["p_nom"],
        availability=availability,
    )

    after = (
        aggregate["DE-LU::CCGT::aggregate"]
        * group["p_nom"].sum()
    )

    validate_available_capacity_conservation(
        before=before,
        after=after,
    )


def test_capacity_reconciliation():
    index = pd.MultiIndex.from_tuples(
        [
            ("DE-LU", "CCGT"),
            ("FR", "CCGT"),
        ],
        names=[
            "bidding_zone",
            "carrier",
        ],
    )

    before = pd.Series(
        [1000.0, 800.0],
        index=index,
    )
    after = pd.Series(
        [1000.0, 800.0],
        index=index,
    )

    validate_capacity_conservation(
        before=before,
        after=after,
    )