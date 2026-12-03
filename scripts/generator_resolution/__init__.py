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

__all__ = [
    "AGGREGATE_MODE",
    "SEGMENT_MODE",
    "aggregate_available_capacity",
    "aggregate_generator_group",
    "aggregate_generator_timeseries",
    "build_resolution_policy",
    "capacity_weighted_average",
    "make_generator_name",
    "resolve_generator_mode",
    "validate_available_capacity_conservation",
    "validate_capacity_conservation",
]