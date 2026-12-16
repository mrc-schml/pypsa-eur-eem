# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Snakemake entry point for the directional NTC transformation."""

from __future__ import annotations

from pathlib import Path

import pypsa
from market_ntc.transform import (
    empty_ntc_transformation_result,
    load_replacement_manifest,
    transform_directional_ntcs,
)
from market_ntc.validation import (
    load_zone_bus_mapping,
    read_ntc_definitions,
    validate_zone_bus_mapping,
)

_ELECTRICITY_BUS_CARRIERS = {"AC", "DC", "electricity"}


def _zone_to_bus(network: pypsa.Network, ntc_config: dict) -> dict[str, str]:
    mapping_path = ntc_config.get("zone_bus_mapping")
    if mapping_path:
        return load_zone_bus_mapping(mapping_path, network.buses)

    carriers = network.buses["carrier"].astype("string")
    zones = network.buses.index[
        carriers.isin(_ELECTRICITY_BUS_CARRIERS)
    ]
    return validate_zone_bus_mapping(None, network.buses, zones=zones)


def main() -> None:
    """Load the zonal network, apply NTCs, and write network and audits."""
    snakemake_context = globals().get("snakemake")
    if snakemake_context is None:
        from scripts._helpers import mock_snakemake

        snakemake_context = mock_snakemake("apply_directional_ntcs")

    network = pypsa.Network(snakemake_context.input.network)
    ntc_config = snakemake_context.params.market_model.get("ntc", {})
    if not ntc_config.get("enabled", False):
        result = empty_ntc_transformation_result(network)
    else:
        zone_to_bus = _zone_to_bus(network, ntc_config)
        validation = ntc_config.get("validation", {})
        definitions = read_ntc_definitions(ntc_config["definitions"]["path"])
        replacement_path = ntc_config.get("replacement_manifest")
        replacement_manifest = (
            load_replacement_manifest(replacement_path) if replacement_path else None
        )
        result = transform_directional_ntcs(
            network,
            definitions,
            zone_to_bus=zone_to_bus,
            carrier=ntc_config.get("carrier", "NTC"),
            marginal_cost=ntc_config.get("marginal_cost", 0.0),
            default_efficiency=ntc_config.get("default_efficiency", 1.0),
            replacement_mode=ntc_config.get(
                "replacement_mode",
                "fail_if_existing",
            ),
            replacement_manifest=replacement_manifest,
            require_reverse_direction=ntc_config.get(
                "require_reverse_direction",
                False,
            ),
            reject_duplicate_directions=validation.get(
                "reject_duplicate_directions",
                True,
            ),
            require_known_zones=validation.get("require_known_zones", True),
            reject_negative_capacities=validation.get(
                "reject_negative_capacities",
                True,
            ),
        )

    for output_path in snakemake_context.output:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    result.network.export_to_netcdf(snakemake_context.output.network)
    result.link_audit.to_csv(snakemake_context.output.links, index=False)
    result.reconciliation.to_csv(
        snakemake_context.output.reconciliation,
        index=False,
    )
    result.replaced_branches.to_csv(
        snakemake_context.output.replaced_branches,
        index=False,
    )


if __name__ == "__main__":
    main()
