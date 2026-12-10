# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Tests for validated powerplant update and append supplements."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.append("./scripts")

from generator_resolution.supplements import apply_powerplant_supplements

TEST_DATA = Path(__file__).parent / "test_data" / "market_model"


def _base_plants() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "plant_id": "plant-a",
                "name": "Original CCGT",
                "bidding_zone": "DE-LU",
                "carrier": "CCGT",
                "capacity_mw": 500.0,
                "efficiency": 0.58,
                "source": "pypsa_eur",
                "source_path": "resources/powerplants.csv",
                "source_row": 14,
            },
        ]
    )


def _config(path: Path, mode: str, match_on: str = "plant_id") -> dict:
    return {
        "path": str(path),
        "mode": mode,
        "match_on": match_on,
    }


def test_supplements_apply_in_order_and_keep_source_provenance():
    powerplants, audit = apply_powerplant_supplements(
        _base_plants(),
        [
            _config(
                TEST_DATA / "powerplant_update_capacity.csv",
                "update",
            ),
            _config(
                TEST_DATA / "powerplant_update_efficiency.csv",
                "update",
            ),
            _config(TEST_DATA / "powerplant_append.csv", "append"),
        ],
        available_zones={"DE-LU", "FR"},
    )

    original = powerplants.set_index("plant_id").loc["plant-a"]
    appended = powerplants.set_index("plant_id").loc["plant-new"]
    assert original["capacity_mw"] == 550.0
    assert original["efficiency"] == 0.59
    assert original["source"] == "pypsa_eur"
    assert original["source_path"] == "resources/powerplants.csv"
    assert appended["capacity_mw"] == 250.0
    assert appended["bidding_zone"] == "DE-LU"
    assert appended["source"] == "supplement"
    assert appended["source_path"] == str(TEST_DATA / "powerplant_append.csv")
    assert audit["action"].tolist() == ["update", "update", "append"]
    assert audit.loc[0, "plant_source_path"] == "resources/powerplants.csv"
    assert audit.loc[2, "plant_source"] == "supplement"
    assert audit.loc[0, "changed_columns"] == '["capacity_mw"]'
    assert audit.loc[1, "changed_columns"] == '["efficiency"]'


def test_update_rejects_unknown_plant_id(tmp_path):
    update_path = tmp_path / "unknown.csv"
    pd.DataFrame([{"plant_id": "not-in-source", "capacity_mw": 600.0}]).to_csv(
        update_path, index=False
    )

    with pytest.raises(ValueError, match="unknown"):
        apply_powerplant_supplements(
            _base_plants(),
            [_config(update_path, "update")],
            available_zones={"DE-LU"},
        )


def test_update_rejects_duplicate_match_keys(tmp_path):
    update_path = tmp_path / "duplicates.csv"
    pd.DataFrame(
        [
            {"plant_id": "plant-a", "capacity_mw": 600.0},
            {"plant_id": "plant-a", "capacity_mw": 700.0},
        ]
    ).to_csv(update_path, index=False)

    with pytest.raises(ValueError, match="duplicate"):
        apply_powerplant_supplements(
            _base_plants(),
            [_config(update_path, "update")],
            available_zones={"DE-LU"},
        )


def test_update_supports_a_configured_match_column(tmp_path):
    update_path = tmp_path / "match-by-name.csv"
    pd.DataFrame([{"name": "Original CCGT", "efficiency": 0.6}]).to_csv(
        update_path, index=False
    )

    plants, _ = apply_powerplant_supplements(
        _base_plants(),
        [_config(update_path, "update", match_on="name")],
        available_zones={"DE-LU"},
    )

    assert plants.loc[0, "plant_id"] == "plant-a"
    assert plants.loc[0, "efficiency"] == 0.6


@pytest.mark.parametrize(
    ("row", "match"),
    [
        (
            {
                "plant_id": "plant-new",
                "name": "New",
                "bidding_zone": "UNKNOWN",
                "carrier": "CCGT",
                "capacity_mw": 100.0,
            },
            "unavailable bidding zone",
        ),
        (
            {
                "plant_id": "plant-new",
                "name": "New",
                "bidding_zone": "DE-LU",
                "carrier": "CCGT",
                "capacity_mw": "100 MW",
            },
            "must be numeric",
        ),
        (
            {
                "plant_id": "plant-a",
                "name": "Duplicate",
                "bidding_zone": "DE-LU",
                "carrier": "CCGT",
                "capacity_mw": 100.0,
            },
            "duplicates existing",
        ),
    ],
    ids=["unknown-zone", "invalid-capacity-unit", "duplicate-plant-id"],
)
def test_append_rejects_invalid_zone_capacity_or_duplicate_id(
    row,
    match,
    tmp_path,
):
    append_path = tmp_path / "append.csv"
    pd.DataFrame([row]).to_csv(append_path, index=False)

    with pytest.raises(ValueError, match=match):
        apply_powerplant_supplements(
            _base_plants(),
            [_config(append_path, "append")],
            available_zones={"DE-LU"},
        )


def test_append_requires_name_zone_carrier_and_mw_capacity(tmp_path):
    append_path = tmp_path / "missing-zone.csv"
    pd.DataFrame(
        [
            {
                "plant_id": "plant-new",
                "name": "New",
                "carrier": "CCGT",
                "capacity_mw": 100.0,
            },
        ]
    ).to_csv(append_path, index=False)

    with pytest.raises(ValueError, match="bidding_zone"):
        apply_powerplant_supplements(
            _base_plants(),
            [_config(append_path, "append")],
            available_zones={"DE-LU"},
        )


def test_append_rejects_duplicate_ids_within_the_supplement(tmp_path):
    append_path = tmp_path / "duplicate-appends.csv"
    pd.DataFrame(
        [
            {
                "plant_id": "plant-new",
                "name": "New A",
                "bidding_zone": "DE-LU",
                "carrier": "CCGT",
                "capacity_mw": 100.0,
            },
            {
                "plant_id": "plant-new",
                "name": "New B",
                "bidding_zone": "DE-LU",
                "carrier": "CCGT",
                "capacity_mw": 200.0,
            },
        ]
    ).to_csv(append_path, index=False)

    with pytest.raises(ValueError, match="duplicate"):
        apply_powerplant_supplements(
            _base_plants(),
            [_config(append_path, "append")],
            available_zones={"DE-LU"},
        )


def test_append_requires_plant_id_as_match_column():
    with pytest.raises(ValueError, match="match_on='plant_id'"):
        apply_powerplant_supplements(
            _base_plants(),
            [
                _config(
                    TEST_DATA / "powerplant_append.csv",
                    "append",
                    match_on="name",
                ),
            ],
            available_zones={"DE-LU"},
        )


def test_empty_supplement_is_rejected(tmp_path):
    update_path = tmp_path / "empty.csv"
    update_path.write_text("plant_id,capacity_mw\n", encoding="utf-8")

    with pytest.raises(ValueError, match="must not be empty"):
        apply_powerplant_supplements(
            _base_plants(),
            [_config(update_path, "update")],
            available_zones={"DE-LU"},
        )


def test_source_match_keys_must_be_unique(tmp_path):
    update_path = tmp_path / "update.csv"
    pd.DataFrame([{"plant_id": "plant-a", "efficiency": 0.6}]).to_csv(
        update_path,
        index=False,
    )
    plants = pd.concat([_base_plants(), _base_plants()], ignore_index=True)

    with pytest.raises(ValueError, match="duplicate"):
        apply_powerplant_supplements(
            plants,
            [_config(update_path, "update")],
            available_zones={"DE-LU"},
        )
