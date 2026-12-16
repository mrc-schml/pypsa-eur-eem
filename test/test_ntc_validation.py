# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Tests for static NTC input validation and branch inventory."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.append("./scripts")

from market_ntc.inventory import inventory_cross_zonal_branches
from market_ntc.validation import (
    load_ntc_definitions,
    load_zone_bus_mapping,
    validate_ntc_definitions,
    validate_zone_bus_mapping,
)

DATA_DIR = Path(__file__).parent / "test_data" / "market_model"
KNOWN_ZONES = {"DE-LU", "FR", "NL"}


def test_loads_valid_directional_ntcs():
    definitions = load_ntc_definitions(
        DATA_DIR / "ntc_valid.csv",
        known_zones=KNOWN_ZONES,
    )

    assert definitions[["from_zone", "to_zone"]].values.tolist() == [
        ["DE-LU", "FR"],
        ["FR", "DE-LU"],
        ["DE-LU", "NL"],
        ["NL", "DE-LU"],
    ]
    assert definitions["capacity_mw"].tolist() == [3000.0, 2800.0, 4000.0, 3500.0]
    assert definitions["efficiency"].tolist() == [1.0, 1.0, 0.98, 1.0]
    assert definitions["source"].tolist() == ["unspecified"] * 4


def test_preserves_nonempty_source_provenance():
    definitions = validate_ntc_definitions(
        pd.DataFrame(
            {
                "from_zone": ["DE-LU", "FR"],
                "to_zone": ["FR", "DE-LU"],
                "capacity_mw": [3000, 2800],
                "source": [" Ember 2024 ", "PyPSA-Eur TYNDP"],
            }
        ),
        known_zones=KNOWN_ZONES,
    )

    assert definitions["source"].tolist() == ["Ember 2024", "PyPSA-Eur TYNDP"]


def test_rejects_empty_source_provenance():
    with pytest.raises(ValueError, match="source.*empty"):
        validate_ntc_definitions(
            pd.DataFrame(
                {
                    "from_zone": ["DE-LU", "FR"],
                    "to_zone": ["FR", "DE-LU"],
                    "capacity_mw": [3000, 2800],
                    "source": ["Ember 2024", ""],
                }
            ),
            known_zones=KNOWN_ZONES,
        )


def test_uses_default_efficiency_when_column_is_missing():
    definitions = validate_ntc_definitions(
        pd.DataFrame(
            {
                "from_zone": ["DE-LU", "FR"],
                "to_zone": ["FR", "DE-LU"],
                "capacity_mw": [3000, 2800],
            }
        ),
        known_zones=KNOWN_ZONES,
        default_efficiency=0.97,
    )

    assert definitions["efficiency"].tolist() == [0.97, 0.97]


@pytest.mark.parametrize(
    ("filename", "message"),
    [
        ("ntc_invalid_capacity.csv", "non-negative"),
        ("ntc_invalid_efficiency.csv", "interval"),
        ("ntc_invalid_nonfinite_efficiency.csv", "numeric"),
        ("ntc_invalid_duplicate.csv", "duplicate ordered zone pairs"),
        ("ntc_invalid_zone.csv", "unknown bidding zones"),
    ],
)
def test_rejects_invalid_ntc_fixtures(filename, message):
    with pytest.raises(ValueError, match=message):
        load_ntc_definitions(
            DATA_DIR / filename,
            known_zones=KNOWN_ZONES,
        )


def test_rejects_missing_columns_and_self_links():
    with pytest.raises(ValueError, match="missing required columns"):
        validate_ntc_definitions(
            pd.DataFrame({"from_zone": ["DE-LU"], "capacity_mw": [100]}),
            known_zones=KNOWN_ZONES,
        )

    with pytest.raises(ValueError, match="self-links"):
        validate_ntc_definitions(
            pd.DataFrame(
                {
                    "from_zone": ["DE-LU"],
                    "to_zone": ["DE-LU"],
                    "capacity_mw": [100],
                }
            ),
            known_zones=KNOWN_ZONES,
        )


@pytest.mark.parametrize("capacity", [float("nan"), float("inf"), "not-a-number"])
def test_rejects_missing_non_finite_or_non_numeric_capacity(capacity):
    with pytest.raises(ValueError, match="capacity_mw"):
        validate_ntc_definitions(
            pd.DataFrame(
                {
                    "from_zone": ["DE-LU", "FR"],
                    "to_zone": ["FR", "DE-LU"],
                    "capacity_mw": [capacity, 2800],
                }
            ),
            known_zones=KNOWN_ZONES,
        )


def test_reports_missing_reverse_direction_and_never_mirrors():
    definitions = pd.DataFrame(
        {
            "from_zone": ["DE-LU"],
            "to_zone": ["FR"],
            "capacity_mw": [3000],
        }
    )

    with pytest.warns(UserWarning, match="missing reverse-direction"):
        validated = validate_ntc_definitions(
            definitions,
            known_zones=KNOWN_ZONES,
        )

    assert len(validated) == 1
    with pytest.raises(ValueError, match="missing reverse-direction"):
        validate_ntc_definitions(
            definitions,
            known_zones=KNOWN_ZONES,
            require_reverse_direction=True,
        )


def test_zone_bus_mapping_requires_one_to_one_electric_buses():
    buses = pd.DataFrame(
        {"carrier": ["AC", "AC", "H2"]},
        index=["DE00AC", "FR00AC", "DE00H2"],
    )
    mapping = pd.DataFrame(
        {
            "bidding_zone": ["DE-LU", "FR"],
            "bus": ["DE00AC", "FR00AC"],
        }
    )

    assert validate_zone_bus_mapping(mapping, buses) == {
        "DE-LU": "DE00AC",
        "FR": "FR00AC",
    }

    with pytest.raises(ValueError, match="one-to-one"):
        validate_zone_bus_mapping(
            pd.DataFrame(
                {
                    "bidding_zone": ["DE-LU", "FR"],
                    "bus": ["DE00AC", "DE00AC"],
                }
            ),
            buses,
        )
    with pytest.raises(ValueError, match="electricity buses"):
        validate_zone_bus_mapping(
            pd.DataFrame({"bidding_zone": ["DE-H2"], "bus": ["DE00H2"]}),
            buses,
        )


def test_exact_zone_bus_names_can_be_used_without_a_mapping_file():
    buses = pd.DataFrame({"carrier": ["AC", "AC"]}, index=["DE-LU", "FR"])

    assert validate_zone_bus_mapping(None, buses, zones={"DE-LU", "FR"}) == {
        "DE-LU": "DE-LU",
        "FR": "FR",
    }
    with pytest.raises(ValueError, match="unknown network buses"):
        validate_zone_bus_mapping(None, buses, zones={"DE-LU", "UNKNOWN"})


def test_loads_explicit_zone_bus_mapping(tmp_path):
    path = tmp_path / "zone_bus.csv"
    path.write_text(
        "bidding_zone,bus\nDE-LU,DE00AC\nFR,FR00AC\n",
        encoding="utf-8",
    )
    buses = pd.DataFrame({"carrier": ["AC", "AC"]}, index=["DE00AC", "FR00AC"])

    assert load_zone_bus_mapping(path, buses) == {
        "DE-LU": "DE00AC",
        "FR": "FR00AC",
    }


def test_inventories_cross_zonal_electricity_branches_without_mutating_network():
    buses = pd.DataFrame(
        {"carrier": ["AC", "AC", "AC", "AC", "H2"]},
        index=["A", "B", "C", "D", "H2"],
    )
    network = SimpleNamespace(
        buses=buses,
        lines=pd.DataFrame(
            {
                "bus0": ["A", "B", "A"],
                "bus1": ["B", "B", "D"],
            },
            index=["line-ab", "line-bb", "line-unmapped"],
        ),
        transformers=pd.DataFrame(
            {"bus0": ["B"], "bus1": ["C"]},
            index=["transformer-bc"],
        ),
        links=pd.DataFrame(
            {
                "bus0": ["A", "A", "C"],
                "bus1": ["C", "H2", "B"],
                "carrier": ["DC", "H2", "DC"],
            },
            index=["link-ac", "sector-coupling", "link-cb"],
        ),
    )
    zone_to_bus = {"DE-LU": "A", "FR": "B", "NL": "C"}
    original_lines = network.lines.copy(deep=True)
    original_links = network.links.copy(deep=True)

    inventory = inventory_cross_zonal_branches(network, zone_to_bus)

    assert inventory[["component", "name", "classification"]].values.tolist() == [
        ["Line", "line-ab", "cross_zonal"],
        ["Line", "line-unmapped", "unmapped"],
        ["Transformer", "transformer-bc", "cross_zonal"],
        ["Link", "link-ac", "cross_zonal"],
        ["Link", "link-cb", "cross_zonal"],
    ]
    assert "sector-coupling" not in inventory["name"].tolist()
    pd.testing.assert_frame_equal(network.lines, original_lines)
    pd.testing.assert_frame_equal(network.links, original_links)
