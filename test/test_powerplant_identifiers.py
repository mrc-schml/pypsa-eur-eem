# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Tests for stable physical powerplant identifiers."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.append("./scripts")

from generator_resolution.plant_ids import generate_plant_ids
from generator_resolution.powerplants import (
    load_native_powerplants,
    normalize_native_powerplants,
)

TEST_DATA = Path(__file__).parent / "test_data" / "market_model"


def _plant(**overrides):
    plant = {
        "Name": "Example CCGT",
        "Fueltype": "Natural Gas",
        "Technology": "CCGT",
        "Country": "DE",
        "Capacity": 500.0,
        "lat": 52.5,
        "lon": 13.4,
    }
    plant.update(overrides)
    return plant


def test_explicit_plant_id_takes_precedence_over_eic_and_project_id():
    plants = pd.DataFrame(
        [
            _plant(
                plant_id="  unit-01 ",
                EIC="EIC-01",
                projectID="PROJECT-01",
            ),
        ]
    )

    assert generate_plant_ids(plants).tolist() == ["plant:unit-01"]


def test_eic_collections_are_cleaned_deterministically():
    plants = pd.DataFrame(
        [
            _plant(EIC="{'EIC-B', 'EIC-A'}"),
            _plant(EIC="{'EIC-A', 'EIC-B'}"),
        ],
        index=["first", "second"],
    )
    plants.loc["second", "Capacity"] = 600.0

    ids = generate_plant_ids(plants)

    assert ids.iloc[0].startswith('eic:["EIC-A","EIC-B"]::sha256:')
    assert ids.iloc[0] != ids.iloc[1]


def test_project_id_mapping_is_serialized_independent_of_mapping_order():
    first = _plant(projectID="{'GEM': {'G-2', 'G-1'}, 'EESI': {'E-1'}}")
    second = _plant(projectID="{'EESI': {'E-1'}, 'GEM': {'G-1', 'G-2'}}")

    first_id = generate_plant_ids(pd.DataFrame([first])).iloc[0]
    second_id = generate_plant_ids(pd.DataFrame([second])).iloc[0]

    assert first_id == second_id
    assert first_id.startswith("project:")


def test_fallback_fingerprints_are_stable_across_row_order():
    plants = pd.DataFrame(
        [
            _plant(Name="Unit A", Capacity=400.0),
            _plant(Name="Unit B", Capacity=600.0),
        ],
        index=["a", "b"],
    )

    original = generate_plant_ids(plants)
    reordered = generate_plant_ids(plants.iloc[::-1])

    assert original.to_dict() == reordered.to_dict()
    assert all(value.startswith("sha256:") for value in original)


def test_duplicate_eic_uses_project_id_as_unit_discriminator():
    plants = pd.DataFrame(
        [
            _plant(EIC="EIC-PLANT", projectID="BLOCK-1"),
            _plant(EIC="EIC-PLANT", projectID="BLOCK-2"),
        ]
    )

    ids = generate_plant_ids(plants)

    assert ids.is_unique
    assert all(value.startswith('eic:"EIC-PLANT"::project:') for value in ids)


def test_duplicate_project_id_uses_fingerprint_as_unit_discriminator():
    plants = pd.DataFrame(
        [
            _plant(projectID="PLANT-RECORD", Capacity=400.0),
            _plant(projectID="PLANT-RECORD", Capacity=600.0),
        ]
    )

    ids = generate_plant_ids(plants)

    assert ids.is_unique
    assert all(value.startswith('project:"PLANT-RECORD"::sha256:') for value in ids)


@pytest.mark.parametrize(
    "plants",
    [
        pd.DataFrame(
            [
                _plant(plant_id="same"),
                _plant(plant_id="same", Capacity=600.0),
            ]
        ),
        pd.DataFrame(
            [
                _plant(EIC="EIC-PLANT", projectID="BLOCK-1"),
                _plant(EIC="EIC-PLANT", projectID="BLOCK-1"),
            ]
        ),
    ],
    ids=["duplicate-explicit-id", "ambiguous-eic-and-project-id"],
)
def test_unresolvable_duplicate_identifiers_raise(plants):
    with pytest.raises(ValueError, match="duplicate|discriminator"):
        generate_plant_ids(plants)


def test_fingerprint_requires_all_identity_fields():
    plants = pd.DataFrame(
        [
            _plant(Name="Unit A", EIC=None, projectID=None, lon=None),
        ]
    )

    with pytest.raises(ValueError, match="longitude"):
        generate_plant_ids(plants)


def test_native_adapter_reads_the_local_build_powerplants_csv_shape():
    plants = load_native_powerplants(TEST_DATA / "native_powerplants.csv")

    assert len(plants) == 4
    assert plants["plant_id"].is_unique
    assert plants["plant_id"].iloc[:2].str.startswith("eic:").all()
    assert plants["plant_id"].iloc[2].startswith("project:")
    assert plants["plant_id"].iloc[3].startswith("project:")
    assert plants["name"].tolist() == [
        "Example CCGT A",
        "Example CCGT B",
        "Hydrogen Storage Example",
        "Unclassified Example",
    ]
    assert plants["carrier"].iloc[:3].tolist() == [
        "CCGT",
        "CCGT",
        "hydrogen storage",
    ]
    assert pd.isna(plants["carrier"].iloc[3])
    assert plants["capacity_mw"].iloc[:2].tolist() == [400.0, 600.0]
    assert pd.isna(plants["capacity_mw"].iloc[2])
    assert plants["bus"].tolist() == ["DE0 0"] * 4
    assert plants["source__Set"].tolist() == ["PP", "PP", "Store", "PP"]
    assert plants["source"].eq("pypsa_eur").all()
    assert plants["source_row"].tolist() == [0, 1, 2, 3]


def test_native_adapter_rejects_non_numeric_capacity():
    plants = pd.DataFrame(
        [
            _plant(
                Capacity="unknown",
                EIC="EIC-1",
                bus="DE0 0",
            ),
        ]
    )

    with pytest.raises(ValueError, match="capacities must be numeric"):
        normalize_native_powerplants(plants)
