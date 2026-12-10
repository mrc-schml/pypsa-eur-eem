# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Tests for zone/carrier generator-resolution policies."""

import sys

import pytest

sys.path.append("./scripts")

from generator_resolution.policy import (
    AGGREGATE_MODE,
    INDIVIDUAL_MODE,
    SEGMENT_MODE,
    build_resolution_policy,
    resolve_generator_mode,
)


@pytest.fixture
def base_config():
    return {
        "generator_resolution": {
            "enabled": True,
            "default_mode": "aggregate",
            "segment": {
                "enabled": True,
                "carriers": [
                    "solar",
                    "onwind",
                ],
                "bidding_zones": [
                    "DE-LU",
                ],
                "all_bidding_zones": False,
            },
        }
    }


def test_disabled_resolution_returns_default_mode(base_config):
    base_config["generator_resolution"]["enabled"] = False

    mode = resolve_generator_mode(
        bidding_zone="DE-LU",
        carrier="solar",
        market_model_config=base_config,
        available_zones={"DE-LU", "FR"},
    )

    assert mode == AGGREGATE_MODE


def test_selected_zone_and_carrier_are_segmented(base_config):
    mode = resolve_generator_mode(
        bidding_zone="DE-LU",
        carrier="solar",
        market_model_config=base_config,
        available_zones={"DE-LU", "FR"},
    )

    assert mode == SEGMENT_MODE


def test_unselected_zone_is_aggregated(base_config):
    mode = resolve_generator_mode(
        bidding_zone="FR",
        carrier="solar",
        market_model_config=base_config,
        available_zones={"DE-LU", "FR"},
    )

    assert mode == AGGREGATE_MODE


def test_unselected_carrier_is_aggregated(base_config):
    mode = resolve_generator_mode(
        bidding_zone="DE-LU",
        carrier="OCGT",
        market_model_config=base_config,
        available_zones={"DE-LU", "FR"},
    )

    assert mode == AGGREGATE_MODE


def test_all_bidding_zones_segments_selected_carrier(base_config):
    segment = base_config["generator_resolution"]["segment"]
    segment["all_bidding_zones"] = True
    segment["bidding_zones"] = []

    mode = resolve_generator_mode(
        bidding_zone="FR",
        carrier="onwind",
        market_model_config=base_config,
        available_zones={"DE-LU", "FR"},
    )

    assert mode == SEGMENT_MODE


def test_missing_configured_zone_raises(base_config):
    base_config["generator_resolution"]["segment"]["bidding_zones"] = ["UNKNOWN"]

    with pytest.raises(
        ValueError,
        match="not available",
    ):
        build_resolution_policy(
            bidding_zones={"DE-LU", "FR"},
            carriers={"solar", "onwind"},
            market_model_config=base_config,
        )


def test_individual_mode_selected_for_configured_zone_and_carrier(base_config):
    base_config["generator_resolution"]["individual"] = {
        "enabled": True,
        "carriers": ["CCGT"],
        "bidding_zones": ["DE-LU"],
        "all_bidding_zones": False,
    }

    policy = build_resolution_policy(
        bidding_zones={"DE-LU", "FR"},
        carriers={"solar", "CCGT"},
        market_model_config=base_config,
    )

    assert policy[("DE-LU", "CCGT")] == INDIVIDUAL_MODE
    assert policy[("FR", "CCGT")] == AGGREGATE_MODE
    assert policy[("DE-LU", "solar")] == SEGMENT_MODE


def test_segment_and_individual_conflict_raises(base_config):
    base_config["generator_resolution"]["individual"] = {
        "enabled": True,
        "carriers": ["solar"],
        "bidding_zones": ["DE-LU"],
        "all_bidding_zones": False,
    }

    with pytest.raises(ValueError, match="both segment and individual"):
        build_resolution_policy(
            bidding_zones={"DE-LU", "FR"},
            carriers={"solar"},
            market_model_config=base_config,
        )
