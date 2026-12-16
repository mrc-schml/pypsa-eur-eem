# SPDX-FileCopyrightText: Contributors to PyPSA-Eur
#
# SPDX-License-Identifier: MIT

"""End-to-end tests for the directional NTC workflow entry point."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pypsa

sys.path.append("./scripts")

import apply_directional_ntcs


class OutputPaths(dict):
    """Named output paths with Snakemake-like attribute and iteration access."""

    def __getattr__(self, name):
        return self[name]

    def __iter__(self):
        return iter(self.values())


def _network(path: Path) -> pypsa.Network:
    network = pypsa.Network()
    network.add("Carrier", "AC")
    network.add("Carrier", "H2")
    network.add("Bus", "DE00AC", carrier="AC")
    network.add("Bus", "FR00AC", carrier="AC")
    network.add("Bus", "DE00H2", carrier="H2")
    network.add("Line", "existing-border", bus0="DE00AC", bus1="FR00AC", s_nom=100)
    network.add(
        "Link",
        "sector-coupling",
        bus0="DE00AC",
        bus1="DE00H2",
        carrier="H2",
        p_nom=20,
    )
    network.export_to_netcdf(path)
    return network


def _snakemake_context(input_network, ntc_config, output_dir):
    return SimpleNamespace(
        input=SimpleNamespace(network=input_network),
        params=SimpleNamespace(market_model={"ntc": ntc_config}),
        output=OutputPaths(
            network=output_dir / "networks" / "market_ntc.nc",
            links=output_dir / "audits" / "links.csv",
            reconciliation=output_dir / "audits" / "reconciliation.csv",
            replaced_branches=output_dir / "audits" / "replaced_branches.csv",
        ),
    )


def test_disabled_entrypoint_passes_through_network_and_writes_empty_audits(
    tmp_path,
    monkeypatch,
):
    input_path = tmp_path / "input.nc"
    original = _network(input_path)
    context = _snakemake_context(
        input_path,
        {"enabled": False},
        tmp_path / "output",
    )
    monkeypatch.setattr(apply_directional_ntcs, "snakemake", context, raising=False)

    apply_directional_ntcs.main()

    transformed = pypsa.Network(context.output.network)
    assert transformed.lines.index.tolist() == original.lines.index.tolist()
    assert transformed.links.index.tolist() == original.links.index.tolist()
    assert pd.read_csv(context.output.links).empty
    assert pd.read_csv(context.output.reconciliation).empty
    assert pd.read_csv(context.output.replaced_branches).empty


def test_enabled_entrypoint_applies_mapped_ntcs_and_preserves_sector_links(
    tmp_path,
    monkeypatch,
):
    input_path = tmp_path / "input.nc"
    original = _network(input_path)
    definitions_path = tmp_path / "ntc.csv"
    definitions_path.write_text(
        "from_zone,to_zone,capacity_mw\nDE-LU,FR,40\nFR,DE-LU,30\n",
        encoding="utf-8",
    )
    mapping_path = tmp_path / "zone_bus_mapping.csv"
    mapping_path.write_text(
        "bidding_zone,bus\nDE-LU,DE00AC\nFR,FR00AC\n",
        encoding="utf-8",
    )
    manifest_path = tmp_path / "replacements.csv"
    manifest_path.write_text(
        "component,name,reason\nLine,existing-border,approved for test\n",
        encoding="utf-8",
    )
    context = _snakemake_context(
        input_path,
        {
            "enabled": True,
            "definitions": {"path": str(definitions_path)},
            "zone_bus_mapping": str(mapping_path),
            "replacement_mode": "explicit",
            "replacement_manifest": str(manifest_path),
        },
        tmp_path / "output",
    )
    monkeypatch.setattr(apply_directional_ntcs, "snakemake", context, raising=False)

    apply_directional_ntcs.main()

    transformed = pypsa.Network(context.output.network)
    assert transformed.lines.empty
    assert set(transformed.links.index) == {
        "sector-coupling",
        "NTC::DE-LU->FR",
        "NTC::FR->DE-LU",
    }
    assert transformed.links.at["NTC::DE-LU->FR", "p_nom"] == 40
    assert transformed.links.at["NTC::FR->DE-LU", "p_nom"] == 30
    assert transformed.links.at["sector-coupling", "bus1"] == "DE00H2"
    assert pd.read_csv(context.output.replaced_branches)["name"].tolist() == [
        "existing-border"
    ]
    assert pd.read_csv(context.output.links)["status"].tolist() == ["added", "added"]
    assert original.lines.index.tolist() == ["existing-border"]
