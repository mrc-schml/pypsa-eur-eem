# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Generator-resolution utilities for zonal market models."""

from generator_resolution.aggregate import (
    aggregate_generator_group,
    aggregate_generator_timeseries,
)
from generator_resolution.common import (
    aggregate_available_capacity,
    capacity_weighted_average,
    make_generator_name,
    validate_available_capacity_conservation,
    validate_capacity_conservation,
)
from generator_resolution.plant_ids import generate_plant_ids
from generator_resolution.policy import (
    AGGREGATE_MODE,
    INDIVIDUAL_MODE,
    SEGMENT_MODE,
    build_resolution_policy,
    get_individual_zones,
    resolve_generator_mode,
)
from generator_resolution.powerplants import (
    load_native_powerplants,
    normalize_native_powerplants,
)
from generator_resolution.preserve import (
    build_individual_generators,
    map_powerplant_zones,
)
from generator_resolution.segment import (
    ABSOLUTE_COST_MODE,
    MARKUP_COST_MODE,
    build_segment_availability_profiles,
    build_segment_generators,
    get_segment_definitions,
    load_segment_definitions,
    validate_segment_definitions,
)
from generator_resolution.supplements import apply_powerplant_supplements

__all__ = [
    "ABSOLUTE_COST_MODE",
    "AGGREGATE_MODE",
    "INDIVIDUAL_MODE",
    "MARKUP_COST_MODE",
    "SEGMENT_MODE",
    "aggregate_available_capacity",
    "aggregate_generator_group",
    "aggregate_generator_timeseries",
    "build_resolution_policy",
    "build_individual_generators",
    "build_segment_availability_profiles",
    "build_segment_generators",
    "capacity_weighted_average",
    "apply_powerplant_supplements",
    "generate_plant_ids",
    "get_individual_zones",
    "get_segment_definitions",
    "load_native_powerplants",
    "load_segment_definitions",
    "make_generator_name",
    "map_powerplant_zones",
    "normalize_native_powerplants",
    "resolve_generator_mode",
    "validate_available_capacity_conservation",
    "validate_capacity_conservation",
    "validate_segment_definitions",
]
