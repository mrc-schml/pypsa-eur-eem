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


def individual_powerplant_inputs(wildcards):
    """Return native plant and mapping inputs only when preservation is enabled."""
    market_config = get_config(wildcards).get("market_model", {})
    resolution = market_config.get("generator_resolution", {})
    individual = resolution.get("individual", {})
    if not resolution.get("enabled", False) or not individual.get("enabled", False):
        return {
            "native_powerplants": [],
            "bus_to_zone": [],
            "busmap": [],
            "supplements": [],
        }

    powerplants = resolution.get("powerplants", {})
    if not individual.get("carriers"):
        raise ValueError(
            "Individual generator preservation is enabled but has no carriers."
        )
    if not powerplants.get("use_pypsa_eur_output", True):
        raise ValueError(
            "Individual generator preservation currently requires "
            "powerplants.use_pypsa_eur_output=true."
        )

    native_powerplants = resources("powerplants.csv")
    supplements = [
        supplement["path"]
        for supplement in powerplants.get("supplements", [])
    ]
    return {
        "native_powerplants": native_powerplants,
        "bus_to_zone": powerplants.get(
            "bus_to_zone",
            "data/market_model/bus_to_bidding_zone.csv",
        ),
        "busmap": resources("busmap.csv"),
        "supplements": supplements,
    }


def directional_ntc_inputs(wildcards):
    """Return NTC data files only when the scenario enables the transformation."""
    market_config = get_config(wildcards).get("market_model", {})
    ntc = market_config.get("ntc", {})
    if not ntc.get("enabled", False):
        return {
            "ntc_definitions": [],
            "zone_bus_mapping": [],
            "replacement_manifest": [],
        }

    definitions = ntc.get("definitions", {}).get("path")
    if not definitions:
        raise ValueError(
            "Directional NTC transformation is enabled but no definitions path is set."
        )
    return {
        "ntc_definitions": definitions,
        "zone_bus_mapping": ntc.get("zone_bus_mapping") or [],
        "replacement_manifest": ntc.get("replacement_manifest") or [],
    }


rule transform_market_generators:
    """Transform generators into the configured bidding-zone market representation."""
    message:
        "Transforming generators for the bidding-zone market model"

    input:
        unpack(individual_powerplant_inputs),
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


rule apply_directional_ntcs:
    """Apply configured directional transfer capacities to the zonal network."""
    message:
        "Applying directional NTCs to the bidding-zone market network"

    input:
        unpack(directional_ntc_inputs),
        network=resources(
            "networks/composed_{horizon}_market_generators.nc"
        ),

    output:
        network=resources(
            "networks/composed_{horizon}_market_ntc.nc"
        ),
        links=resources(
            "market_model/ntc_links_{horizon}.csv"
        ),
        reconciliation=resources(
            "market_model/ntc_reconciliation_{horizon}.csv"
        ),
        replaced_branches=resources(
            "market_model/ntc_replaced_branches_{horizon}.csv"
        ),

    params:
        market_model=config_provider(
            "market_model",
            default={},
        ),

    log:
        logs(
            "apply_directional_ntcs_{horizon}.log"
        ),

    benchmark:
        benchmarks(
            "apply_directional_ntcs_{horizon}"
        ),

    script:
        scripts(
            "apply_directional_ntcs.py"
        )
