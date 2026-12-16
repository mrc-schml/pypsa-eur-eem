# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Tests for safe directional NTC network transformation."""

import sys
from pathlib import Path

import pandas as pd
import pypsa
import pytest

sys.path.append("./scripts")

from market_ntc.transform import (
    load_replacement_manifest,
    transform_directional_ntcs,
)

TEST_DATA = Path(__file__).parent / "test_data" / "market_model"
ZONE_TO_BUS = {"A": "A", "B": "B", "C": "C"}


@pytest.fixture
def network():
    """Create a small zonal network with electric and sector-coupling links."""
    n = pypsa.Network()
    for carrier in ("AC", "H2", "DC"):
        n.add("Carrier", carrier)
    for name, carrier in (("A", "AC"), ("B", "AC"), ("C", "AC"), ("H2", "H2")):
        n.add("Bus", name, carrier=carrier)

    n.add("Line", "physical-ab", bus0="A", bus1="B", s_nom=100)
    n.add("Transformer", "transformer-bc", bus0="B", bus1="C", s_nom=100)
    n.add(
        "Link",
        "dc-ca",
        bus0="C",
        bus1="A",
        carrier="DC",
        p_nom=100,
    )
    n.add(
        "Link",
        "sector-coupling",
        bus0="A",
        bus1="H2",
        carrier="H2",
        p_nom=50,
    )
    return n


@pytest.fixture
def definitions():
    return pd.read_csv(TEST_DATA / "ntc_transform.csv")


@pytest.fixture
def replacement_manifest():
    return load_replacement_manifest(TEST_DATA / "ntc_replacements.csv")


def test_replaces_approved_branches_and_adds_fixed_directional_links(
    network,
    definitions,
    replacement_manifest,
):
    original_lines = network.lines.copy(deep=True)
    original_links = network.links.copy(deep=True)

    result = transform_directional_ntcs(
        network,
        definitions,
        zone_to_bus=ZONE_TO_BUS,
        replacement_mode="explicit",
        replacement_manifest=replacement_manifest,
    )

    expected_audit = pd.read_csv(TEST_DATA / "ntc_links_expected.csv")
    pd.testing.assert_frame_equal(
        result.link_audit,
        expected_audit,
        check_dtype=False,
    )
    assert result.network.lines.empty
    assert result.network.transformers.empty
    assert set(result.network.links.index) == {
        "sector-coupling",
        "NTC::A->B",
        "NTC::B->A",
    }
    assert result.network.links.at["NTC::A->B", "p_nom"] == 100
    assert not bool(result.network.links.at["NTC::A->B", "p_nom_extendable"])
    assert result.network.links.at["NTC::A->B", "p_min_pu"] == 0
    assert result.network.links.at["NTC::A->B", "p_max_pu"] == 1
    assert result.network.links.at["NTC::A->B", "efficiency"] == pytest.approx(0.9)
    assert result.reconciliation["status"].tolist() == [
        "added",
        "added",
        "omitted_zero_capacity",
        "omitted_zero_capacity",
    ]
    assert result.reconciliation["source"].tolist() == ["test fixture"] * 4
    assert len(result.replaced_branches) == 3
    pd.testing.assert_frame_equal(network.lines, original_lines)
    pd.testing.assert_frame_equal(network.links, original_links)


def test_fail_if_existing_rejects_cross_zonal_branches_without_mutating(
    network,
    definitions,
):
    original_lines = network.lines.copy(deep=True)

    with pytest.raises(ValueError, match="fail_if_existing"):
        transform_directional_ntcs(
            network,
            definitions,
            zone_to_bus=ZONE_TO_BUS,
        )

    pd.testing.assert_frame_equal(network.lines, original_lines)


def test_explicit_replacement_manifest_must_cover_all_existing_branches(
    network,
    definitions,
    replacement_manifest,
):
    incomplete = replacement_manifest.iloc[:-1].copy()

    with pytest.raises(ValueError, match="leaves unmanaged"):
        transform_directional_ntcs(
            network,
            definitions,
            zone_to_bus=ZONE_TO_BUS,
            replacement_mode="explicit",
            replacement_manifest=incomplete,
        )


def test_replacement_manifest_cannot_remove_non_electricity_links(
    network,
    definitions,
    replacement_manifest,
):
    manifest = pd.concat(
        [
            replacement_manifest,
            pd.DataFrame(
                [{"component": "Link", "name": "sector-coupling", "reason": "unsafe"}]
            ),
        ],
        ignore_index=True,
    )

    with pytest.raises(ValueError, match="not cross-zonal electricity branches"):
        transform_directional_ntcs(
            network,
            definitions,
            zone_to_bus=ZONE_TO_BUS,
            replacement_mode="explicit",
            replacement_manifest=manifest,
        )


def test_generated_name_collision_with_retained_link_fails_safely(
    network,
    definitions,
    replacement_manifest,
):
    network.add(
        "Link",
        "NTC::A->B",
        bus0="A",
        bus1="H2",
        carrier="H2",
        p_nom=10,
    )
    original_links = network.links.copy(deep=True)

    with pytest.raises(ValueError, match="already exist"):
        transform_directional_ntcs(
            network,
            definitions,
            zone_to_bus=ZONE_TO_BUS,
            replacement_mode="explicit",
            replacement_manifest=replacement_manifest,
        )

    pd.testing.assert_frame_equal(network.links, original_links)


def test_directional_link_attributes_survive_netcdf_roundtrip(
    network,
    definitions,
    replacement_manifest,
    tmp_path,
):
    result = transform_directional_ntcs(
        network,
        definitions,
        zone_to_bus=ZONE_TO_BUS,
        replacement_mode="explicit",
        replacement_manifest=replacement_manifest,
    )
    output = tmp_path / "market_ntc.nc"
    result.network.export_to_netcdf(output)
    reloaded = pypsa.Network(output)

    link = reloaded.links.loc["NTC::A->B"]
    assert link["bus0"] == "A"
    assert link["bus1"] == "B"
    assert link["p_nom"] == 100
    assert not bool(link["p_nom_extendable"])
    assert link["p_min_pu"] == 0
    assert link["p_max_pu"] == 1
    assert link["efficiency"] == pytest.approx(0.9)


@pytest.mark.parametrize(
    ("from_zone", "to_zone", "capacity_mw"),
    [
        ("A", "B", 50),
        ("B", "A", 30),
    ],
)
def test_directional_dispatch_observes_capacity_sign_and_efficiency(
    from_zone,
    to_zone,
    capacity_mw,
):
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2023-01-01", periods=1, freq="h"))
    n.add("Carrier", "AC")
    for bus in ("A", "B"):
        n.add("Bus", bus, carrier="AC")
    n.add(
        "Generator",
        "cheap",
        bus=from_zone,
        carrier="AC",
        p_nom=100,
        marginal_cost=10,
    )
    n.add(
        "Generator",
        "expensive",
        bus=to_zone,
        carrier="AC",
        p_nom=100,
        marginal_cost=100,
    )
    n.add("Load", "demand", bus=to_zone, p_set=100)
    definitions = pd.DataFrame(
        {
            "from_zone": [from_zone],
            "to_zone": [to_zone],
            "capacity_mw": [capacity_mw],
            "efficiency": [0.9],
        }
    )
    with pytest.warns(UserWarning, match="missing reverse-direction"):
        result = transform_directional_ntcs(
            n,
            definitions,
            zone_to_bus={"A": "A", "B": "B"},
        )

    status, termination = result.network.optimize(
        solver_name="highs",
        include_objective_constant=False,
    )

    assert status == "ok"
    assert termination == "optimal"
    link_name = f"NTC::{from_zone}->{to_zone}"
    assert result.network.links_t.p0.at[n.snapshots[0], link_name] == pytest.approx(
        capacity_mw
    )
    assert result.network.links_t.p1.at[n.snapshots[0], link_name] == pytest.approx(
        -capacity_mw * 0.9
    )
    assert result.network.generators_t.p.at[n.snapshots[0], "expensive"] == pytest.approx(
        100 - capacity_mw * 0.9
    )
