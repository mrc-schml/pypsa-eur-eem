# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Resolve generator representation by bidding zone and carrier."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

AGGREGATE_MODE = "aggregate"
SEGMENT_MODE = "segment"
INDIVIDUAL_MODE = "individual"

SUPPORTED_MODES = {
    AGGREGATE_MODE,
    SEGMENT_MODE,
    INDIVIDUAL_MODE,
}
SUPPORTED_DEFAULT_MODES = {
    AGGREGATE_MODE,
    SEGMENT_MODE,
}


def _as_string_set(values: Iterable[str] | None) -> set[str]:
    """Return configured values as a set of non-empty strings."""
    if values is None:
        return set()

    result = {str(value).strip() for value in values}
    return {value for value in result if value}


def _get_resolution_config(
    market_model_config: dict[str, Any],
) -> dict[str, Any]:
    """Return and minimally validate the generator-resolution section."""
    resolution = market_model_config.get("generator_resolution", {})

    default_mode = resolution.get("default_mode", AGGREGATE_MODE)
    if default_mode not in SUPPORTED_DEFAULT_MODES:
        msg = (
            f"Unsupported default generator-resolution mode "
            f"{default_mode!r}. Supported modes: "
            f"{sorted(SUPPORTED_DEFAULT_MODES)}."
        )
        raise ValueError(msg)

    return resolution


def get_segmentation_zones(
    market_model_config: dict[str, Any],
    available_zones: Iterable[str],
) -> set[str]:
    """Return zones in which segmentation is requested."""
    resolution = _get_resolution_config(market_model_config)

    if not resolution.get("enabled", False):
        return set()

    segment = resolution.get("segment", {})
    if not segment.get("enabled", False):
        return set()

    available = _as_string_set(available_zones)

    if segment.get("all_bidding_zones", False):
        return available

    configured = _as_string_set(segment.get("bidding_zones", []))
    missing = configured - available

    if missing:
        msg = (
            "Generator segmentation references bidding zones that are "
            f"not available in the input data: {sorted(missing)}."
        )
        raise ValueError(msg)

    return configured


def get_individual_zones(
    market_model_config: dict[str, Any],
    available_zones: Iterable[str],
) -> set[str]:
    """Return zones in which individual generators are requested."""
    resolution = _get_resolution_config(market_model_config)

    if not resolution.get("enabled", False):
        return set()

    individual = resolution.get("individual", {})
    if not individual.get("enabled", False):
        return set()

    available = _as_string_set(available_zones)

    if individual.get("all_bidding_zones", False):
        return available

    configured = _as_string_set(individual.get("bidding_zones", []))
    missing = configured - available

    if missing:
        msg = (
            "Individual generator preservation references bidding zones "
            f"that are not available in the input data: {sorted(missing)}."
        )
        raise ValueError(msg)

    return configured


def resolve_generator_mode(
    bidding_zone: str,
    carrier: str,
    market_model_config: dict[str, Any],
    available_zones: Iterable[str],
) -> str:
    """Resolve the representation mode for one zone/carrier pair."""
    resolution = _get_resolution_config(market_model_config)
    default_mode = resolution.get("default_mode", AGGREGATE_MODE)

    if not resolution.get("enabled", False):
        return default_mode

    segment = resolution.get("segment", {})
    individual = resolution.get("individual", {})
    segment_carriers = (
        _as_string_set(segment.get("carriers", []))
        if segment.get("enabled", False)
        else set()
    )
    individual_carriers = (
        _as_string_set(individual.get("carriers", []))
        if individual.get("enabled", False)
        else set()
    )
    segment_zones = get_segmentation_zones(
        market_model_config=market_model_config,
        available_zones=available_zones,
    )
    individual_zones = get_individual_zones(
        market_model_config=market_model_config,
        available_zones=available_zones,
    )

    segment_selected = carrier in segment_carriers and bidding_zone in segment_zones
    individual_selected = (
        carrier in individual_carriers and bidding_zone in individual_zones
    )

    if segment_selected and individual_selected:
        msg = (
            "Generator-resolution policies conflict for "
            f"{bidding_zone}/{carrier}: both segment and individual are "
            "explicitly selected."
        )
        raise ValueError(msg)

    if individual_selected:
        return INDIVIDUAL_MODE

    if segment_selected:
        return SEGMENT_MODE

    return default_mode


def build_resolution_policy(
    bidding_zones: Iterable[str],
    carriers: Iterable[str],
    market_model_config: dict[str, Any],
) -> dict[tuple[str, str], str]:
    """Build the complete zone/carrier resolution-policy mapping."""
    zones = sorted(_as_string_set(bidding_zones))
    carrier_names = sorted(_as_string_set(carriers))

    if not zones:
        raise ValueError("No bidding zones are available.")

    if not carrier_names:
        raise ValueError("No generator carriers are available.")

    return {
        (zone, carrier): resolve_generator_mode(
            bidding_zone=zone,
            carrier=carrier,
            market_model_config=market_model_config,
            available_zones=zones,
        )
        for zone in zones
        for carrier in carrier_names
    }
