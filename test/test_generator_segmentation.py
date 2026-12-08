# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Tests for configurable generator offer segments."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.append("./scripts")

from generator_resolution.segment import (
    ABSOLUTE_COST_MODE,
    MARKUP_COST_MODE,
    build_segment_availability_profiles,
    build_segment_generators,
    load_segment_definitions,
    validate_segment_definitions,
)

TEST_DATA = Path(__file__).parent / "test_data" / "market_model"


def load_generators() -> pd.DataFrame:
    """Load the generator test fixture."""
    return pd.read_csv(
        TEST_DATA / "toy_generators.csv",
        index_col="name",
    )


def load_valid_definitions() -> pd.DataFrame:
    """Load the valid segment-definition fixture."""
    return load_segment_definitions(
        TEST_DATA / "generator_segments_valid.csv"
    )


def test_load_valid_segment_definitions():
    definitions = load_valid_definitions()

    assert not definitions.empty
    assert set(definitions.columns) >= {
        "bidding_zone",
        "carrier",
        "segment",
        "capacity_share",
        "offer_price",
    }


def test_invalid_capacity_share_sum_raises():
    with pytest.raises(
        ValueError,
        match="must sum to one",
    ):
        load_segment_definitions(
            TEST_DATA / "generator_segments_invalid.csv"
        )


def test_duplicate_segment_definition_raises():
    definitions = pd.DataFrame(
        {
            "bidding_zone": [
                "DE-LU",
                "DE-LU",
            ],
            "carrier": [
                "solar",
                "solar",
            ],
            "segment": [
                "01-low",
                "01-low",
            ],
            "capacity_share": [
                0.5,
                0.5,
            ],
            "offer_price": [
                0.0,
                10.0,
            ],
        }
    )

    with pytest.raises(
        ValueError,
        match="duplicate",
    ):
        validate_segment_definitions(definitions)


def test_negative_capacity_share_raises():
    definitions = pd.DataFrame(
        {
            "bidding_zone": [
                "DE-LU",
                "DE-LU",
            ],
            "carrier": [
                "solar",
                "solar",
            ],
            "segment": [
                "01-low",
                "02-high",
            ],
            "capacity_share": [
                -0.2,
                1.2,
            ],
            "offer_price": [
                0.0,
                10.0,
            ],
        }
    )

    with pytest.raises(
        ValueError,
        match="must be positive",
    ):
        validate_segment_definitions(definitions)


def test_non_monotonic_offer_prices_raise():
    definitions = pd.DataFrame(
        {
            "bidding_zone": [
                "DE-LU",
                "DE-LU",
            ],
            "carrier": [
                "solar",
                "solar",
            ],
            "segment": [
                "01-low",
                "02-high",
            ],
            "capacity_share": [
                0.5,
                0.5,
            ],
            "offer_price": [
                10.0,
                0.0,
            ],
        }
    )

    with pytest.raises(
        ValueError,
        match="non-decreasing",
    ):
        validate_segment_definitions(definitions)


def test_build_segments_with_absolute_offer_prices():
    generators = load_generators()
    source = generators.query(
        "bidding_zone == 'DE-LU' and carrier == 'CCGT'"
    )
    definitions = load_valid_definitions()

    segments = build_segment_generators(
        generators=source,
        definitions=definitions,
        bidding_zone="DE-LU",
        carrier="CCGT",
        cost_mode=ABSOLUTE_COST_MODE,
    )

    expected_capacity = pd.Series(
        {
            "DE-LU::CCGT::segment::01-low": 300.0,
            "DE-LU::CCGT::segment::02-mid": 500.0,
            "DE-LU::CCGT::segment::03-high": 200.0,
        },
        name="p_nom",
    )
    expected_cost = pd.Series(
        {
            "DE-LU::CCGT::segment::01-low": 70.0,
            "DE-LU::CCGT::segment::02-mid": 90.0,
            "DE-LU::CCGT::segment::03-high": 130.0,
        },
        name="marginal_cost",
    )

    expected_capacity.index.name = "name"
    expected_cost.index.name = "name"

    pd.testing.assert_series_equal(
        segments["p_nom"],
        expected_capacity,
    )
    pd.testing.assert_series_equal(
        segments["marginal_cost"],
        expected_cost,
    )

    assert np.isclose(segments["p_nom"].sum(), 1000.0)
    assert not segments["committable"].any()
    assert (segments["p_min_pu"] == 0.0).all()
    assert (segments["market_model_kind"] == "segment").all()


def test_build_segments_with_markup_prices():
    generators = load_generators()
    source = generators.query(
        "bidding_zone == 'DE-LU' and carrier == 'CCGT'"
    )

    definitions = pd.DataFrame(
        {
            "bidding_zone": [
                "DE-LU",
                "DE-LU",
                "DE-LU",
            ],
            "carrier": [
                "CCGT",
                "CCGT",
                "CCGT",
            ],
            "segment": [
                "01-low",
                "02-mid",
                "03-high",
            ],
            "capacity_share": [
                0.3,
                0.5,
                0.2,
            ],
            "offer_price": [
                -12.0,
                8.0,
                48.0,
            ],
        }
    )

    validate_segment_definitions(definitions)

    segments = build_segment_generators(
        generators=source,
        definitions=definitions,
        bidding_zone="DE-LU",
        carrier="CCGT",
        cost_mode=MARKUP_COST_MODE,
    )

    expected_costs = pd.Series(
        [70.0, 90.0, 130.0],
        index=segments.index,
        name="marginal_cost",
    )

    pd.testing.assert_series_equal(
        segments["marginal_cost"],
        expected_costs,
    )


def test_segment_availability_conserves_available_capacity():
    generators = load_generators()
    source = generators.query(
        "bidding_zone == 'DE-LU' and carrier == 'CCGT'"
    )
    definitions = load_valid_definitions()

    segments = build_segment_generators(
        generators=source,
        definitions=definitions,
        bidding_zone="DE-LU",
        carrier="CCGT",
        cost_mode=ABSOLUTE_COST_MODE,
    )

    snapshots = pd.date_range(
        "2023-01-01",
        periods=3,
        freq="h",
    )

    availability = pd.DataFrame(
        {
            "DE_CCGT_1": [
                1.0,
                0.5,
                0.0,
            ],
            "DE_CCGT_2": [
                0.5,
                1.0,
                0.8,
            ],
        },
        index=snapshots,
    )

    profiles = build_segment_availability_profiles(
        generators=source,
        availability=availability,
        segments=segments,
        bidding_zone="DE-LU",
        carrier="CCGT",
    )

    source_available_capacity = availability.mul(
        source["p_nom"],
        axis="columns",
    ).sum(axis="columns")

    segment_available_capacity = profiles.mul(
        segments["p_nom"],
        axis="columns",
    ).sum(axis="columns")

    expected = pd.Series(
        [
            700.0,
            800.0,
            480.0,
        ],
        index=snapshots,
    )

    pd.testing.assert_series_equal(
        source_available_capacity,
        expected,
        check_names=False,
    )
    pd.testing.assert_series_equal(
        segment_available_capacity,
        expected,
        check_names=False,
    )