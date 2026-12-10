# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Configuration models for bidding-zone market-model extensions."""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from scripts.lib.validation.config._base import ConfigModel

_NonEmptyString = Annotated[str, Field(min_length=1)]


class _MarketModelConfig(ConfigModel):
    model_config = ConfigDict(extra="forbid")


class _SegmentValidationConfig(_MarketModelConfig):
    share_tolerance: float = Field(
        1e-8,
        gt=0,
        description="Absolute tolerance for checking that capacity shares sum to one.",
    )
    require_positive_shares: bool = Field(
        True,
        description="Reject zero or negative capacity shares.",
    )
    require_monotonic_prices: bool = Field(
        True,
        description="Require offer prices to be non-decreasing in segment order.",
    )


class _SegmentDefinitionsConfig(_MarketModelConfig):
    path: _NonEmptyString = Field(
        "data/market_model/generator_segments.csv",
        description="Repository-relative path to the segment-definition CSV.",
    )


class _SegmentConfig(_MarketModelConfig):
    enabled: bool = Field(False, description="Enable generator segmentation.")
    carriers: list[_NonEmptyString] = Field(
        default_factory=list,
        description="PyPSA carrier names to segment.",
    )
    bidding_zones: list[_NonEmptyString] = Field(
        default_factory=list,
        description="Bidding zones in which the configured carriers are segmented.",
    )
    all_bidding_zones: bool = Field(
        False,
        description="Segment the configured carriers in all bidding zones and ignore bidding_zones.",
    )
    definitions: _SegmentDefinitionsConfig = Field(
        default_factory=_SegmentDefinitionsConfig,
        description="Segment-definition input.",
    )
    cost_mode: Literal["absolute", "markup"] = Field(
        "absolute",
        description="Interpret offer_price as the final marginal cost or as a markup over the source fleet marginal cost.",
    )
    validation: _SegmentValidationConfig = Field(
        default_factory=_SegmentValidationConfig,
        description="Validation settings for segment definitions.",
    )


class _IndividualConfig(_MarketModelConfig):
    enabled: bool = Field(
        False,
        description="Enable preservation of selected physical generators.",
    )
    carriers: list[_NonEmptyString] = Field(
        default_factory=list,
        description="PyPSA carrier names to preserve as individual generators.",
    )
    bidding_zones: list[_NonEmptyString] = Field(
        default_factory=list,
        description="Bidding zones in which the configured carriers are preserved.",
    )
    all_bidding_zones: bool = Field(
        False,
        description="Preserve the configured carriers in all bidding zones and ignore bidding_zones.",
    )
    min_capacity_mw: float = Field(
        0.0,
        ge=0.0,
        description="Plants below this capacity are merged into one residual generator per zone and carrier. 0 keeps every plant individual.",
    )


class _PowerplantSupplementConfig(_MarketModelConfig):
    path: _NonEmptyString = Field(
        description="Repository-relative path to the supplement CSV.",
    )
    mode: Literal["update", "append"] = Field(
        description="Update a matching source plant or append a new plant.",
    )
    match_on: _NonEmptyString = Field(
        "plant_id",
        description="Plant identifier column used to match supplement rows.",
    )


class _PowerplantsConfig(_MarketModelConfig):
    use_pypsa_eur_output: bool = Field(
        True,
        description="Use the native build_powerplants output as the plant source.",
    )
    bus_to_zone: _NonEmptyString = Field(
        "data/market_model/bus_to_bidding_zone.csv",
        description="Repository-relative bus-to-bidding-zone mapping CSV.",
    )
    supplements: list[_PowerplantSupplementConfig] = Field(
        default_factory=list,
        description="Ordered parameter-update and additional-powerplant CSVs.",
    )


class _GeneratorResolutionConfig(_MarketModelConfig):
    enabled: bool = Field(
        False,
        description="Enable the custom generator-resolution transformation.",
    )
    default_mode: Literal["aggregate"] = Field(
        "aggregate",
        description="Generator representation used where no explicit resolution policy applies.",
    )
    segment: _SegmentConfig = Field(
        default_factory=_SegmentConfig,
        description="Configuration for zonal generator offer segments.",
    )
    individual: _IndividualConfig = Field(
        default_factory=_IndividualConfig,
        description="Configuration for preserving physical generators.",
    )
    powerplants: _PowerplantsConfig = Field(
        default_factory=_PowerplantsConfig,
        description="Native powerplant source and supplement configuration.",
    )


class MarketModelConfig(_MarketModelConfig):
    """Configuration for custom bidding-zone market-model extensions."""

    generator_resolution: _GeneratorResolutionConfig = Field(
        default_factory=_GeneratorResolutionConfig,
        description="Controls generator representation in the bidding-zone market model.",
    )
