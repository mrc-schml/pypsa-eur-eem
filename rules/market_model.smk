# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Snakemake rules for bidding-zone market models."""


def segment_definition_input(wildcards):
    """Return the segment-definition input if enabled."""
    market_config = get_config(wildcards).get(
        "market_model",
        {},
    )

    resolution = market_config.get(
        "generator_resolution",
        {},
    )

    segment = resolution.get(
        "segment",
        {},
    )

    if not resolution.get("enabled", False):
        return []

    if not segment.get("enabled", False):
        return []

    return segment["definitions"]["path"]


rule transform_market_generators:
    message:
        "Transforming generators for the bidding-zone market model"

    input:
        network=resources(
            "networks/composed_{horizon}.nc"
        ),
        segment_definitions=segment_definition_input,

    output:
        network=resources(
            "networks/composed_{horizon}_market_generators.nc"
        ),
        audit=resources(
            "market_model/generator_transformation_{horizon}.csv"
        ),
        reconciliation=resources(
            "market_model/generator_reconciliation_{horizon}.csv"
        ),

    params:
        market_model=config_provider(
            "market_model",
            default={},
        ),

    log:
        logs(
            "transform_market_generators_{horizon}.log"
        ),

    benchmark:
        benchmarks(
            "transform_market_generators_{horizon}"
        ),

    script:
        scripts(
            "transform_market_generators.py"
        )