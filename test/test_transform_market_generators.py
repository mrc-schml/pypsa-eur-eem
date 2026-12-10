# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Integration tests for market-generator transformations."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa
import pytest

sys.path.append("./scripts")

from generator_resolution.powerplants import normalize_native_powerplants
from generator_resolution.segment import load_segment_definitions
from transform_market_generators import (
    get_generator_availability,
    transform_generators,
)

TEST_DATA = Path(__file__).parent / "test_data" / "market_model"


@pytest.fixture
def market_config():
    """Return the generator-segmentation test configuration."""
    return {
        "generator_resolution": {
            "enabled": True,
            "default_mode": "aggregate",
            "segment": {
                "enabled": True,
                "carriers": ["solar", "onwind"],
                "bidding_zones": ["DE-LU"],
                "all_bidding_zones": False,
                "cost_mode": "absolute",
                "validation": {
                    "share_tolerance": 1.0e-8,
                    "require_positive_shares": True,
                    "require_monotonic_prices": True,
                },
            },
        }
    }


@pytest.fixture
def segment_definitions():
    """Load valid segment definitions."""
    return load_segment_definitions(TEST_DATA / "generator_segments_valid.csv")


@pytest.fixture
def market_network():
    """Create a small two-zone PyPSA network."""
    n = pypsa.Network()

    snapshots = pd.date_range(
        "2023-01-01",
        periods=3,
        freq="h",
    )

    n.set_snapshots(snapshots)

    n.add("Bus", "DE-LU")
    n.add("Bus", "FR")

    generators = [
        ("DE_SOLAR_1", "DE-LU", "solar", 300.0, 0.0),
        ("DE_SOLAR_2", "DE-LU", "solar", 200.0, 0.0),
        ("DE_ONWIND_1", "DE-LU", "onwind", 700.0, 0.0),
        ("DE_OCGT_1", "DE-LU", "OCGT", 200.0, 140.0),
        ("FR_SOLAR_1", "FR", "solar", 400.0, 0.0),
    ]

    for name, bus, carrier, capacity, marginal_cost in generators:
        if carrier not in n.carriers.index:
            n.add("Carrier", carrier)

        n.add(
            "Generator",
            name,
            bus=bus,
            carrier=carrier,
            p_nom=capacity,
            marginal_cost=marginal_cost,
            p_nom_extendable=False,
        )

    n.generators_t.p_max_pu = pd.DataFrame(
        {
            "DE_SOLAR_1": [0.0, 0.5, 0.8],
            "DE_SOLAR_2": [0.0, 0.5, 0.8],
            "DE_ONWIND_1": [0.7, 0.9, 0.4],
            "DE_OCGT_1": [1.0, 1.0, 1.0],
            "FR_SOLAR_1": [0.0, 0.6, 0.9],
        },
        index=snapshots,
    )

    return n


def test_generator_segmentation(
    market_network,
    market_config,
    segment_definitions,
):
    """Verify segmentation and aggregation by bidding zone."""
    n = market_network

    audit, reconciliation = transform_generators(
        network=n,
        market_model_config=market_config,
        segment_definitions=segment_definitions,
    )

    expected_de_solar = {
        "DE-LU::solar::segment::01-negative",
        "DE-LU::solar::segment::02-zero",
        "DE-LU::solar::segment::03-positive",
    }

    expected_de_wind = {
        "DE-LU::onwind::segment::01-negative",
        "DE-LU::onwind::segment::02-zero",
        "DE-LU::onwind::segment::03-positive",
    }

    assert expected_de_solar.issubset(n.generators.index)
    assert expected_de_wind.issubset(n.generators.index)

    assert "FR::solar::aggregate" in n.generators.index

    # Unconfigured carriers remain unchanged.
    assert "DE_OCGT_1" in n.generators.index

    # Original generators have been replaced.
    assert "DE_SOLAR_1" not in n.generators.index
    assert "DE_SOLAR_2" not in n.generators.index
    assert "DE_ONWIND_1" not in n.generators.index

    assert len(n.generators) == 8

    assert not audit.empty
    assert not reconciliation.empty

    np.testing.assert_allclose(
        reconciliation["difference_mw"],
        0.0,
    )


def test_expected_transformation(
    market_network,
    market_config,
    segment_definitions,
):
    """Compare resulting generators against the expected fixture."""
    n = market_network

    transform_generators(
        network=n,
        market_model_config=market_config,
        segment_definitions=segment_definitions,
    )

    expected = pd.read_csv(
        TEST_DATA / "expected_transformation.csv",
    )
    expected = expected.loc[expected["scenario"].eq("segmentation")].drop(
        columns="scenario",
    )
    expected = expected.set_index("name")

    actual = n.generators.loc[expected.index]

    assert set(expected.index).issubset(n.generators.index)

    for column in ["p_nom", "marginal_cost"]:
        np.testing.assert_allclose(
            actual[column].astype(float),
            expected[column].astype(float),
        )

    for column in ["carrier", "bus"]:
        expected_values = (
            expected["bidding_zone"] if column == "bus" else expected[column]
        )

        pd.testing.assert_series_equal(
            actual[column].astype(str),
            expected_values.astype(str),
            check_names=False,
            check_index_type=False,
        )


def test_installed_capacity_conservation(
    market_network,
    market_config,
    segment_definitions,
):
    """Verify installed capacity before and after transformation."""
    n = market_network

    before = n.generators.groupby(["bus", "carrier"])["p_nom"].sum().sort_index()

    transform_generators(
        network=n,
        market_model_config=market_config,
        segment_definitions=segment_definitions,
    )

    after = n.generators.groupby(["bus", "carrier"])["p_nom"].sum().sort_index()

    pd.testing.assert_series_equal(
        before,
        after,
        check_names=False,
    )


def test_hourly_available_capacity_conservation(
    market_network,
    market_config,
    segment_definitions,
):
    """Verify available solar capacity for every snapshot."""
    n = market_network

    before = (
        n.generators_t.p_max_pu["DE_SOLAR_1"] * 300.0
        + n.generators_t.p_max_pu["DE_SOLAR_2"] * 200.0
    )

    transform_generators(
        network=n,
        market_model_config=market_config,
        segment_definitions=segment_definitions,
    )

    solar_segments = n.generators.index[
        n.generators.index.str.startswith("DE-LU::solar::segment::")
    ]

    after = (
        n.generators_t.p_max_pu[solar_segments]
        .mul(
            n.generators.loc[solar_segments, "p_nom"],
            axis="columns",
        )
        .sum(axis="columns")
    )

    np.testing.assert_allclose(
        before.to_numpy(),
        after.to_numpy(),
    )

    np.testing.assert_allclose(
        before.to_numpy(),
        [0.0, 250.0, 400.0],
    )


def test_unconfigured_generator_unchanged(
    market_network,
    market_config,
    segment_definitions,
):
    """Verify that unconfigured generators remain unchanged."""
    n = market_network

    original = n.generators.loc["DE_OCGT_1"].copy()
    original_availability = n.generators_t.p_max_pu["DE_OCGT_1"].copy()

    transform_generators(
        network=n,
        market_model_config=market_config,
        segment_definitions=segment_definitions,
    )

    pd.testing.assert_series_equal(
        original,
        n.generators.loc["DE_OCGT_1"][original.index],
    )

    pd.testing.assert_series_equal(
        original_availability,
        n.generators_t.p_max_pu["DE_OCGT_1"],
    )


def test_disabled_feature_leaves_network_unchanged(
    market_network,
    market_config,
    segment_definitions,
):
    """Verify that disabling the feature leaves the network unchanged."""
    n = market_network

    market_config["generator_resolution"]["enabled"] = False

    original_generators = n.generators.copy()
    original_availability = n.generators_t.p_max_pu.copy()

    audit, reconciliation = transform_generators(
        network=n,
        market_model_config=market_config,
        segment_definitions=segment_definitions,
    )

    pd.testing.assert_frame_equal(
        original_generators,
        n.generators,
    )

    pd.testing.assert_frame_equal(
        original_availability,
        n.generators_t.p_max_pu,
    )

    assert audit.empty
    assert reconciliation.empty


def test_extendable_generators_rejected(
    market_network,
    market_config,
    segment_definitions,
):
    """Reject segmentation of extendable generators."""
    n = market_network

    n.generators.loc[
        "DE_SOLAR_1",
        "p_nom_extendable",
    ] = True

    with pytest.raises(
        ValueError,
        match="fixed installed capacities",
    ):
        transform_generators(
            network=n,
            market_model_config=market_config,
            segment_definitions=segment_definitions,
        )


def test_netcdf_roundtrip(
    market_network,
    market_config,
    segment_definitions,
    tmp_path,
):
    """Verify that the transformed network survives NetCDF export."""
    n = market_network

    transform_generators(
        network=n,
        market_model_config=market_config,
        segment_definitions=segment_definitions,
    )

    output = tmp_path / "market_generators.nc"

    n.export_to_netcdf(output)

    restored = pypsa.Network(output)

    assert set(restored.generators.index) == set(n.generators.index)

    pd.testing.assert_series_equal(
        restored.generators["p_nom"].sort_index(),
        n.generators["p_nom"].sort_index(),
        check_names=False,
    )

    pd.testing.assert_series_equal(
        restored.generators["marginal_cost"].sort_index(),
        n.generators["marginal_cost"].sort_index(),
        check_names=False,
    )

    generator_names = n.generators.index

    original_availability = get_generator_availability(
        network=n,
        generator_names=generator_names,
    )

    restored_availability = get_generator_availability(
        network=restored,
        generator_names=generator_names,
    )

    pd.testing.assert_frame_equal(
        original_availability,
        restored_availability,
        check_dtype=False,
        check_index_type=False,
        check_freq=False,
    )


def test_individual_generator_preservation_with_append(
    market_network,
    market_config,
    tmp_path,
):
    """Preserve native plant IDs and report explicitly appended capacity."""
    network = market_network
    network.add("Carrier", "CCGT")
    network.add(
        "Generator",
        "DE_CCGT",
        bus="DE-LU",
        carrier="CCGT",
        p_nom=1000.0,
        p_nom_extendable=False,
        marginal_cost=75.0,
        efficiency=0.6,
    )
    network.generators_t.p_max_pu["DE_CCGT"] = [0.25, 0.5, 0.75]
    network.generators_t.marginal_cost["DE_CCGT"] = [70.0, 80.0, 90.0]
    original_availability = (
        get_generator_availability(network, pd.Index(["DE_CCGT"]))["DE_CCGT"] * 1000.0
    )
    original_marginal_cost = network.generators_t.marginal_cost["DE_CCGT"].copy()

    market_config["generator_resolution"]["segment"]["enabled"] = False
    market_config["generator_resolution"]["segment"]["carriers"] = []
    market_config["generator_resolution"]["individual"] = {
        "enabled": True,
        "carriers": ["CCGT"],
        "bidding_zones": ["DE-LU"],
        "all_bidding_zones": False,
    }

    native_path = TEST_DATA / "native_powerplants.csv"
    native = normalize_native_powerplants(
        pd.read_csv(native_path, index_col=0, dtype={"bus": "string"}),
        source_path=native_path,
    )
    bus_to_zone = pd.DataFrame({"bus": ["cluster-DE"], "bidding_zone": ["DE-LU"]})
    busmap = pd.Series({"DE0 0": "cluster-DE"})
    supplement_path = TEST_DATA / "powerplant_append.csv"
    update_path = tmp_path / "capacity_update.csv"
    first_native_id = native.loc[native["carrier"].eq("CCGT"), "plant_id"].iloc[0]
    pd.DataFrame([{"plant_id": first_native_id, "capacity_mw": 450.0}]).to_csv(
        update_path,
        index=False,
    )

    audit, reconciliation = transform_generators(
        network=network,
        market_model_config=market_config,
        segment_definitions=pd.DataFrame(),
        native_powerplants=native,
        bus_to_zone=bus_to_zone,
        busmap=busmap,
        powerplant_supplements=[
            {
                "path": str(update_path),
                "mode": "update",
                "match_on": "plant_id",
            },
            {
                "path": str(supplement_path),
                "mode": "append",
                "match_on": "plant_id",
            },
        ],
    )

    expected_ids = set(native.loc[native["carrier"].eq("CCGT"), "plant_id"])
    expected_ids.add("plant-new")
    individual = network.generators.loc[
        network.generators["market_model_kind"].eq("individual")
    ]

    assert set(individual["plant_id"]) == expected_ids
    assert individual["bus"].eq("DE-LU").all()
    assert individual["p_nom"].sum() == pytest.approx(1300.0)
    assert individual["marginal_cost"].notna().all()
    native_generator_names = individual.index[
        individual["plant_source"].eq("pypsa_eur")
    ]
    native_individual = individual.loc[native_generator_names].set_index("plant_name")
    assert native_individual.loc["Example CCGT A", "build_year"] == 2001
    assert native_individual.loc["Example CCGT B", "build_year"] == 2005
    expected_dynamic_cost = pd.DataFrame(
        dict.fromkeys(native_generator_names, original_marginal_cost),
        index=original_marginal_cost.index,
    )
    pd.testing.assert_frame_equal(
        network.generators_t.marginal_cost.loc[:, native_generator_names],
        expected_dynamic_cost,
        check_names=False,
    )
    appended_name = individual.index[individual["plant_id"].eq("plant-new")][0]
    np.testing.assert_allclose(
        network.generators_t.marginal_cost[appended_name].to_numpy(),
        82.0,
    )
    assert "DE_CCGT" not in network.generators.index

    individual_names = individual.index
    current_availability = (
        get_generator_availability(
            network,
            individual_names,
        )
        .mul(individual["p_nom"], axis="columns")
        .sum(axis="columns")
    )
    np.testing.assert_allclose(
        current_availability.to_numpy(),
        original_availability.to_numpy() * 1.3,
    )

    capacity_row = reconciliation.loc[
        reconciliation["bidding_zone"].eq("DE-LU")
        & reconciliation["carrier"].eq("CCGT")
    ].iloc[0]
    assert capacity_row["difference_mw"] == pytest.approx(300.0)
    assert capacity_row["appended_mw"] == pytest.approx(250.0)
    assert capacity_row["supplement_adjustment"]
    assert (audit["action"] == "update").any()
    assert (audit["action"] == "append").any()

    output = tmp_path / "market_generators_individual.nc"
    network.export_to_netcdf(output)
    restored = pypsa.Network(output)
    restored_individual = restored.generators.loc[
        restored.generators["market_model_kind"].eq("individual")
    ]
    assert set(restored_individual["plant_id"]) == expected_ids
    attributes = [
        "p_nom",
        "build_year",
        "lifetime",
        "marginal_cost",
        "efficiency",
        "plant_id",
    ]
    pd.testing.assert_frame_equal(
        restored_individual[attributes].sort_index(),
        individual[attributes].sort_index(),
        check_dtype=False,
        check_index_type=False,
    )
    np.testing.assert_allclose(
        restored.generators_t.marginal_cost.loc[:, individual_names].to_numpy(),
        network.generators_t.marginal_cost.loc[:, individual_names].to_numpy(),
    )
    restored_availability = (
        get_generator_availability(
            restored,
            individual_names,
        )
        .mul(restored_individual["p_nom"], axis="columns")
        .sum(axis="columns")
    )
    current_availability = (
        get_generator_availability(
            network,
            individual_names,
        )
        .mul(individual["p_nom"], axis="columns")
        .sum(axis="columns")
    )
    np.testing.assert_allclose(
        restored_availability.to_numpy(),
        current_availability.to_numpy(),
    )


def test_individual_generator_capacity_mismatch_does_not_mutate_network(
    market_network,
    market_config,
):
    """Reject unexplained native/composed capacity mismatches before mutation."""
    network = market_network
    network.add("Carrier", "CCGT")
    network.add(
        "Generator",
        "DE_CCGT",
        bus="DE-LU",
        carrier="CCGT",
        p_nom=900.0,
        p_nom_extendable=False,
        marginal_cost=75.0,
        efficiency=0.6,
    )
    market_config["generator_resolution"]["segment"]["enabled"] = False
    market_config["generator_resolution"]["segment"]["carriers"] = []
    market_config["generator_resolution"]["individual"] = {
        "enabled": True,
        "carriers": ["CCGT"],
        "bidding_zones": ["DE-LU"],
        "all_bidding_zones": False,
    }

    native_path = TEST_DATA / "native_powerplants.csv"
    native = normalize_native_powerplants(
        pd.read_csv(native_path, index_col=0, dtype={"bus": "string"}),
        source_path=native_path,
    )
    bus_to_zone = pd.DataFrame({"bus": ["cluster-DE"], "bidding_zone": ["DE-LU"]})
    busmap = pd.Series({"DE0 0": "cluster-DE"})
    original_generators = network.generators.copy()

    with pytest.raises(ValueError, match="does not reconcile"):
        transform_generators(
            network=network,
            market_model_config=market_config,
            segment_definitions=pd.DataFrame(),
            native_powerplants=native,
            bus_to_zone=bus_to_zone,
            busmap=busmap,
        )

    pd.testing.assert_frame_equal(network.generators, original_generators)


def test_individual_generator_requires_non_default_marginal_cost(
    market_network,
    market_config,
):
    """Reject missing economics instead of assigning a zero-cost fallback."""
    network = market_network
    network.add("Carrier", "CCGT")
    network.add(
        "Generator",
        "DE_CCGT",
        bus="DE-LU",
        carrier="CCGT",
        p_nom=1000.0,
        p_nom_extendable=False,
        marginal_cost=75.0,
        efficiency=0.6,
    )
    network.generators.loc["DE_CCGT", "marginal_cost"] = np.nan
    market_config["generator_resolution"]["segment"]["enabled"] = False
    market_config["generator_resolution"]["segment"]["carriers"] = []
    market_config["generator_resolution"]["individual"] = {
        "enabled": True,
        "carriers": ["CCGT"],
        "bidding_zones": ["DE-LU"],
        "all_bidding_zones": False,
    }

    native_path = TEST_DATA / "native_powerplants.csv"
    native = normalize_native_powerplants(
        pd.read_csv(native_path, index_col=0, dtype={"bus": "string"}),
        source_path=native_path,
    )
    bus_to_zone = pd.DataFrame({"bus": ["cluster-DE"], "bidding_zone": ["DE-LU"]})
    busmap = pd.Series({"DE0 0": "cluster-DE"})

    with pytest.raises(ValueError, match="no marginal_cost"):
        transform_generators(
            network=network,
            market_model_config=market_config,
            segment_definitions=pd.DataFrame(),
            native_powerplants=native,
            bus_to_zone=bus_to_zone,
            busmap=busmap,
        )


def test_individual_append_can_create_a_new_zone_carrier_pair(
    market_network,
    market_config,
    tmp_path,
):
    """Allow a fully specified appended unit when no composed fleet exists."""
    market_config["generator_resolution"]["segment"]["enabled"] = False
    market_config["generator_resolution"]["segment"]["carriers"] = []
    market_config["generator_resolution"]["individual"] = {
        "enabled": True,
        "carriers": ["CCGT"],
        "bidding_zones": ["DE-LU"],
        "all_bidding_zones": False,
    }

    native_path = TEST_DATA / "native_powerplants.csv"
    native = normalize_native_powerplants(
        pd.read_csv(native_path, index_col=0, dtype={"bus": "string"}),
        source_path=native_path,
    ).iloc[:0]
    supplement_path = tmp_path / "new_plant.csv"
    pd.DataFrame(
        [
            {
                "plant_id": "new-ccgt",
                "name": "New CCGT",
                "bidding_zone": "DE-LU",
                "carrier": "CCGT",
                "capacity_mw": 250.0,
                "efficiency": 0.6,
                "marginal_cost": 82.0,
                "p_max_pu": 0.7,
            }
        ]
    ).to_csv(supplement_path, index=False)

    audit, reconciliation = transform_generators(
        network=market_network,
        market_model_config=market_config,
        segment_definitions=pd.DataFrame(),
        native_powerplants=native,
        bus_to_zone=pd.DataFrame(columns=["bus", "bidding_zone"]),
        powerplant_supplements=[
            {
                "path": str(supplement_path),
                "mode": "append",
                "match_on": "plant_id",
            }
        ],
    )

    name = "DE-LU::CCGT::individual::new-ccgt"
    assert name in market_network.generators.index
    assert market_network.generators.at[name, "marginal_cost"] == pytest.approx(82.0)
    row = reconciliation.loc[
        reconciliation["bidding_zone"].eq("DE-LU")
        & reconciliation["carrier"].eq("CCGT")
    ].iloc[0]
    assert row["before_mw"] == pytest.approx(0.0)
    assert row["after_mw"] == pytest.approx(250.0)
    assert (audit["action"] == "append").any()
