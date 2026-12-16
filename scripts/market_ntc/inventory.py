# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""Inventory existing cross-zonal electricity branches without mutation."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd
from generator_resolution.common import validate_required_columns
from market_ntc.validation import validate_zone_bus_mapping

_ELECTRICITY_BUS_CARRIERS = {"AC", "DC", "electricity"}
_INVENTORY_COLUMNS = [
    "component",
    "name",
    "bus0",
    "bus1",
    "carrier",
    "from_zone",
    "to_zone",
    "classification",
]


def inventory_cross_zonal_branches(
    network,
    zone_to_bus: Mapping[str, str],
) -> pd.DataFrame:
    """
    List cross-zonal and unmapped electricity branches without changing network.

    Lines and transformers are electricity branches by component type. Links are
    included only when both endpoint buses are electricity buses. Intra-zonal
    branches are omitted; electricity branches with an unmapped endpoint are
    retained as ``unmapped`` so callers can fail safely rather than overlook them.
    """
    mapping = pd.DataFrame(
        {
            "bidding_zone": list(zone_to_bus),
            "bus": list(zone_to_bus.values()),
        }
    )
    validated_mapping = validate_zone_bus_mapping(mapping, network.buses)
    bus_to_zone = {bus: zone for zone, bus in validated_mapping.items()}
    bus_names = pd.Index(network.buses.index.map(str))
    carrier_by_bus = dict(
        zip(
            bus_names,
            network.buses["carrier"].astype("string"),
            strict=True,
        )
    )

    records = []
    for component, attribute in (
        ("Line", "lines"),
        ("Transformer", "transformers"),
        ("Link", "links"),
    ):
        table = getattr(network, attribute)
        validate_required_columns(
            table,
            {"bus0", "bus1"},
            table_name=f"Network {component} table",
        )
        for name, row in table.iterrows():
            bus0 = str(row["bus0"]).strip()
            bus1 = str(row["bus1"]).strip()
            if bus0 not in carrier_by_bus or bus1 not in carrier_by_bus:
                msg = (
                    f"Network {component} {name!r} references an unknown bus: "
                    f"{bus0!r} -> {bus1!r}."
                )
                raise ValueError(msg)

            if component == "Link" and not all(
                carrier_by_bus[bus] in _ELECTRICITY_BUS_CARRIERS for bus in (bus0, bus1)
            ):
                continue

            from_zone = bus_to_zone.get(bus0)
            to_zone = bus_to_zone.get(bus1)
            if from_zone is not None and to_zone is not None:
                if from_zone == to_zone:
                    continue
                classification = "cross_zonal"
            else:
                classification = "unmapped"

            carrier = row.get("carrier")
            if pd.isna(carrier):
                carrier = None
            else:
                carrier = str(carrier).strip()

            records.append(
                {
                    "component": component,
                    "name": str(name),
                    "bus0": bus0,
                    "bus1": bus1,
                    "carrier": carrier,
                    "from_zone": from_zone,
                    "to_zone": to_zone,
                    "classification": classification,
                }
            )

    return pd.DataFrame.from_records(records, columns=_INVENTORY_COLUMNS)
