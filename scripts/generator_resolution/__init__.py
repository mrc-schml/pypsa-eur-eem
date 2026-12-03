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
from generator_resolution.policy import (
    AGGREGATE_MODE,
    SEGMENT_MODE,
    build_resolution_policy,
    resolve_generator_mode,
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

__all__ = [
    "ABSOLUTE_COST_MODE",
    "AGGREGATE_MODE",
    "MARKUP_COST_MODE",
    "SEGMENT_MODE",
    "aggregate_available_capacity",
    "aggregate_generator_group",
    "aggregate_generator_timeseries",
    "build_resolution_policy",
    "build_segment_availability_profiles",
    "build_segment_generators",
    "capacity_weighted_average",
    "get_segment_definitions",
    "load_segment_definitions",
    "make_generator_name",
    "resolve_generator_mode",
    "validate_available_capacity_conservation",
    "validate_capacity_conservation",
    "validate_segment_definitions",
]