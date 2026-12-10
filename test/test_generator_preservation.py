# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Integration tests for individual generator preservation policies."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa
import pytest

sys.path.append("./scripts")

from generator_resolution.powerplants import normalize_native_powerplants
from transform_market_generators import (
    get_generator_availability,
    transform_generators,
)

TEST_DATA = Path(__file__).parent / "test_data" / "market_model"


@pytest.fixture
def preservation_network():
    """Create a two-zone network with matched native CCGT units."""
    network = pypsa.Network()
    snapshots = pd.date_range("2023-01-01", periods=3, freq="h")
    network.set_snapshots(snapshots)
    network.add("Bus", "DE-LU")
    network.add("Bus", "FR")
    network.add("Carrier", "CCGT")
    network.add("Carrier", "OCGT")

    network.add(
        "Generator",
        "DE_CCGT",
        bus="DE-LU",
        carrier="CCGT",
        p_nom=1000.0,
        p_nom_extendable=False,
        marginal_cost=80.0,
        efficiency=0.6,
    )
    network.add(
        "Generator",
        "FR_CCGT",
        bus="FR",
        carrier="CCGT",
        p_nom=700.0,
        p_nom_extendable=False,
        marginal_cost=90.0,
        efficiency=0.58,
    )
    network.add(
        "Generator",
        "DE_OCGT",
        bus="DE-LU",
        carrier="OCGT",
        p_nom=200.0,
        p_nom_extendable=False,
        marginal_cost=140.0,
        efficiency=0.4,
    )
    network.generators_t.p_max_pu = pd.DataFrame(
        {
            "DE_CCGT": [0.2, 0.5, 0.8],
            "FR_CCGT": [0.4, 0.6, 0.3],
            "DE_OCGT": [1.0, 0.9, 0.8],
        },
        index=snapshots,
    )
    return network


@pytest.fixture
def native_powerplants():
    """Load native source plants for both bidding zones."""
    path = TEST_DATA / "native_powerplants_multizone.csv"
    return normalize_native_powerplants(
        pd.read_csv(path, index_col=0, dtype={"bus": "string"}),
        source_path=path,
    )


@pytest.fixture
def bus_to_zone():
    return pd.DataFrame(
        {
            "bus": ["DE0 0", "FR0 0"],
            "bidding_zone": ["DE-LU", "FR"],
        }
    )


@pytest.fixture
def preservation_config():
    return {
        "generator_resolution": {
            "enabled": True,
            "default_mode": "aggregate",
            "segment": {
                "enabled": False,
                "carriers": [],
                "bidding_zones": [],
                "all_bidding_zones": False,
                "cost_mode": "absolute",
            },
            "individual": {
                "enabled": True,
                "carriers": ["CCGT"],
                "bidding_zones": ["DE-LU"],
                "all_bidding_zones": False,
            },
        }
    }


def test_selected_zone_preserves_units_and_aggregates_other_zone(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """Preserve DE-LU units while aggregating FR and leaving OCGT untouched."""
    network = preservation_network
    before_ocgt = network.generators.loc["DE_OCGT"].copy()
    before_ocgt_availability = network.generators_t.p_max_pu["DE_OCGT"].copy()
    before_capacity: dict[str, pd.Series] = {}
    for zone in ("DE-LU", "FR"):
        names = network.generators.index[
            network.generators["bus"].eq(zone)
            & network.generators["carrier"].eq("CCGT")
        ]
        before_capacity[zone] = (
            get_generator_availability(network, names)
            .mul(network.generators.loc[names, "p_nom"], axis="columns")
            .sum(axis="columns")
        )

    transform_generators(
        network,
        preservation_config,
        pd.DataFrame(),
        native_powerplants=native_powerplants,
        bus_to_zone=bus_to_zone,
    )

    expected = pd.read_csv(TEST_DATA / "expected_transformation.csv")
    expected = expected.loc[expected["scenario"].eq("selected-zone")].set_index(
        "name",
    )
    actual = network.generators.loc[expected.index]
    for column in ("p_nom", "marginal_cost"):
        np.testing.assert_allclose(actual[column], expected[column])
    for column in ("bidding_zone", "carrier", "market_model_kind"):
        pd.testing.assert_series_equal(
            actual[column].astype(str),
            expected[column].astype(str),
            check_names=False,
            check_index_type=False,
        )

    assert network.generators.at["DE_OCGT", "p_nom"] == before_ocgt["p_nom"]
    assert (
        network.generators.at["DE_OCGT", "marginal_cost"]
        == before_ocgt["marginal_cost"]
    )
    pd.testing.assert_series_equal(
        network.generators_t.p_max_pu["DE_OCGT"],
        before_ocgt_availability,
    )
    for zone in ("DE-LU", "FR"):
        names = network.generators.index[
            network.generators["bidding_zone"].eq(zone)
            & network.generators["carrier"].eq("CCGT")
        ]
        after_capacity = (
            get_generator_availability(network, names)
            .mul(network.generators.loc[names, "p_nom"], axis="columns")
            .sum(axis="columns")
        )
        np.testing.assert_allclose(
            before_capacity[zone].to_numpy(),
            after_capacity.to_numpy(),
        )


def test_all_bidding_zones_preserves_all_matching_units(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """An all-zone policy preserves every matching native plant."""
    network = preservation_network
    config = preservation_config
    config["generator_resolution"]["individual"]["all_bidding_zones"] = True
    config["generator_resolution"]["individual"]["bidding_zones"] = []

    transform_generators(
        network,
        config,
        pd.DataFrame(),
        native_powerplants=native_powerplants,
        bus_to_zone=bus_to_zone,
    )

    individual = network.generators.loc[
        network.generators["market_model_kind"].eq("individual")
    ]
    assert set(individual["plant_id"]) == set(native_powerplants["plant_id"])
    assert set(individual["bidding_zone"]) == {"DE-LU", "FR"}
    assert individual.groupby("bidding_zone")["p_nom"].sum().to_dict() == {
        "DE-LU": 1000.0,
        "FR": 700.0,
    }
    assert "DE_OCGT" in network.generators.index


def test_individual_and_segment_modes_can_apply_in_different_zones(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """Individual DE-LU and segmented FR CCGT policies are compatible."""
    config = preservation_config
    segment = config["generator_resolution"]["segment"]
    segment.update(
        enabled=True,
        carriers=["CCGT"],
        bidding_zones=["FR"],
    )
    definitions = pd.read_csv(TEST_DATA / "generator_segments_valid.csv")
    definitions = definitions.loc[definitions["carrier"].eq("CCGT")].copy()
    definitions["bidding_zone"] = "FR"

    transform_generators(
        preservation_network,
        config,
        definitions,
        native_powerplants=native_powerplants,
        bus_to_zone=bus_to_zone,
    )

    generators = preservation_network.generators
    assert generators["market_model_kind"].eq("individual").sum() == 2
    fr_segments = generators.loc[
        generators["market_model_kind"].eq("segment")
        & generators["bidding_zone"].eq("FR")
    ]
    assert len(fr_segments) == 3
    assert fr_segments["p_nom"].sum() == pytest.approx(700.0)
    assert "DE_OCGT" in generators.index


def test_same_zone_carrier_segment_and_individual_conflict_fails_before_mutation(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """Reject overlapping policies without mutating the source network."""
    network = preservation_network
    config = preservation_config
    config["generator_resolution"]["segment"].update(
        enabled=True,
        carriers=["CCGT"],
        bidding_zones=["DE-LU"],
    )
    original_generators = network.generators.copy()
    original_availability = network.generators_t.p_max_pu.copy()

    with pytest.raises(ValueError, match="both segment and individual"):
        transform_generators(
            network,
            config,
            pd.read_csv(TEST_DATA / "generator_segments_valid.csv"),
            native_powerplants=native_powerplants,
            bus_to_zone=bus_to_zone,
        )

    pd.testing.assert_frame_equal(network.generators, original_generators)
    pd.testing.assert_frame_equal(
        network.generators_t.p_max_pu,
        original_availability,
    )


def test_extendable_fleet_is_split_into_fixed_plants_and_expansion(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """Preserve existing units as fixed and keep an extendable expansion unit."""
    network = preservation_network
    network.generators.loc["DE_CCGT", "p_nom_extendable"] = True
    network.generators.loc["DE_CCGT", "p_nom_min"] = 1000.0
    network.generators.loc["DE_CCGT", "p_nom_max"] = 1600.0
    network.generators.loc["DE_CCGT", "capital_cost"] = 55000.0

    transform_generators(
        network,
        preservation_config,
        pd.DataFrame(),
        native_powerplants=native_powerplants,
        bus_to_zone=bus_to_zone,
    )

    generators = network.generators
    de_ccgt = generators.loc[
        generators["bidding_zone"].eq("DE-LU") & generators["carrier"].eq("CCGT")
    ]
    fixed = de_ccgt.loc[de_ccgt["market_model_kind"].eq("individual")]
    expansion = de_ccgt.loc[de_ccgt["market_model_kind"].eq("individual_expansion")]

    assert not fixed["p_nom_extendable"].any()
    assert fixed["p_nom"].sum() == pytest.approx(1000.0)
    assert len(expansion) == 1
    row = expansion.iloc[0]
    assert bool(row["p_nom_extendable"])
    assert row["p_nom"] == 0.0
    assert row["p_nom_max"] == pytest.approx(600.0)
    assert row["capital_cost"] == pytest.approx(55000.0)
    assert row["marginal_cost"] == pytest.approx(80.0)
    pd.testing.assert_series_equal(
        network.generators_t.p_max_pu[expansion.index[0]],
        pd.Series([0.2, 0.5, 0.8], index=network.snapshots),
        check_names=False,
    )


def test_extendable_generators_outside_preserved_zones_rejected(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """Extendable fleets in aggregated zones remain unsupported."""
    preservation_network.generators.loc["FR_CCGT", "p_nom_extendable"] = True

    with pytest.raises(ValueError, match="fixed installed capacities"):
        transform_generators(
            preservation_network,
            preservation_config,
            pd.DataFrame(),
            native_powerplants=native_powerplants,
            bus_to_zone=bus_to_zone,
        )


def test_preserved_pair_without_network_or_plants_is_skipped(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """A configured carrier absent from network and plants is ignored."""
    preservation_config["generator_resolution"]["individual"]["carriers"].append(
        "nuclear"
    )
    transform_generators(
        preservation_network,
        preservation_config,
        pd.DataFrame(),
        native_powerplants=native_powerplants,
        bus_to_zone=bus_to_zone,
    )
    assert not preservation_network.generators["carrier"].eq("nuclear").any()


def test_min_capacity_merges_small_plants_into_residual_generator(
    preservation_network,
    preservation_config,
    native_powerplants,
    bus_to_zone,
):
    """Plants below the threshold become one residual generator."""
    preservation_config["generator_resolution"]["individual"]["min_capacity_mw"] = 500.0

    transform_generators(
        preservation_network,
        preservation_config,
        pd.DataFrame(),
        native_powerplants=native_powerplants,
        bus_to_zone=bus_to_zone,
    )

    generators = preservation_network.generators
    de_ccgt = generators.loc[
        generators["bidding_zone"].eq("DE-LU") & generators["carrier"].eq("CCGT")
    ]
    residual = de_ccgt.loc[de_ccgt["market_model_kind"].eq("individual_residual")]
    individual = de_ccgt.loc[de_ccgt["market_model_kind"].eq("individual")]

    assert len(residual) == 1
    assert residual["p_nom"].iloc[0] == pytest.approx(400.0)
    assert residual["source_generator_count"].iloc[0] == 1
    assert individual["p_nom"].tolist() == [600.0]
    assert de_ccgt["p_nom"].sum() == pytest.approx(1000.0)
