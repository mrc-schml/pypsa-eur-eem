# Directional NTCs for Zonal Market Networks

## Overview

This extension adds static, directional cross-border transfer limits to the
bidding-zone market network. Each configured direction is represented by a
fixed-capacity, unidirectional PyPSA `Link`. The feature is disabled by default
and runs as a separate step after [market generator
resolution](market_generator_resolution.md).

The NTC transformation does not change the standard PyPSA-Eur solve workflow.
To use the transformed network in another workflow, target or consume its
`composed_{horizon}_market_ntc.nc` output explicitly.

## Configuration

The configuration is defined under `market_model.ntc` in
`config/config.default.yaml`:

```yaml
market_model:
  ntc:
    enabled: false
    definitions:
      path: data/market_model/ntc.csv
    zone_bus_mapping: null
    carrier: NTC
    replacement_mode: fail_if_existing
    replacement_manifest: null
    require_reverse_direction: false
    default_efficiency: 1.0
    marginal_cost: 0.0
    validation:
      reject_duplicate_directions: true
      require_known_zones: true
      reject_negative_capacities: true
      capacity_tolerance_mw: 1.0e-6
```

The example input files are
[`ntc.csv.example`](../data/market_model/ntc.csv.example) and
[`ntc_zone_bus_mapping.csv.example`](../data/market_model/ntc_zone_bus_mapping.csv.example).
Their capacity values and bus names are illustrative; replace them with
scenario-appropriate data before enabling the feature.

### Input files

The NTC definitions CSV requires these columns:

| Column | Meaning |
|---|---|
| `from_zone` | Sending bidding-zone label. |
| `to_zone` | Receiving bidding-zone label. |
| `capacity_mw` | Maximum sending-end transfer capacity in MW. |
| `efficiency` | Optional fraction delivered at the receiving bus; defaults to `default_efficiency`. |
| `source` | Optional non-empty provenance label, preserved in link and reconciliation audits. |

Each row defines exactly one direction. For a bidirectional border, provide
both ordered pairs; capacities may be asymmetric. The validator warns if a
reverse row is absent, or errors when `require_reverse_direction` is enabled.
Capacities are never mirrored automatically. Zero-capacity rows are retained
in the audit and omitted from the network.

Zone labels must resolve to electricity buses. If the labels exactly match
network bus names, `zone_bus_mapping` may be left unset. Otherwise, provide a
CSV with `bidding_zone,bus` columns. The mapping must be one-to-one and point
to existing electricity buses. Zone identity is not inferred from country
codes.

### Replacing existing branches

The safe default, `replacement_mode: fail_if_existing`, stops if the network
contains any existing cross-zonal electricity `Line`, `Transformer`, or
electricity `Link`. It also stops when such branches have endpoints that
cannot be mapped to bidding zones. This prevents accidental parallel physical
and commercial transfer capacity.

To explicitly replace existing corridors, set
`replacement_mode: explicit` and provide `replacement_manifest`. The manifest
must list **every** cross-zonal electricity branch in the input network,
with no duplicates or unrelated entries:

| Column | Required | Meaning |
|---|---:|---|
| `component` | Yes | `Line`, `Transformer`, or `Link`. |
| `name` | Yes | Exact component name in the input network. |
| `reason` | No | Human-readable replacement rationale, copied to the audit. |

Intra-zonal branches and non-electricity links, including sector-coupling
links, are not removed. Explicit replacement is based on the exact component
and name pairs in the manifest; the manifest is not a general-purpose filter.

### Validation

The transformation rejects missing required columns, duplicate ordered pairs,
self-links, invalid or non-finite capacities, efficiencies outside `(0, 1]`,
and unknown zone labels. Negative capacities are rejected by default. Use
`require_reverse_direction` to require both directions. The transformation
always rejects negative capacities because they cannot be represented by
fixed-capacity NTC links; disabling `reject_negative_capacities` does not make
negative link capacities valid.

`capacity_tolerance_mw` is part of the current configuration schema but is not
used by this transformation. CSV capacities are installed directly; they are
not compared with physical branch ratings.

## Link direction and interpretation

For a row `A,B,capacity,efficiency`, the generated link is named
`NTC::A->B`, with `bus0` mapped from A, `bus1` mapped from B, fixed `p_nom`,
`p_min_pu=0`, and `p_max_pu=1`. By default, links use carrier `NTC`, efficiency
1.0, and marginal cost 0.0.

Under PyPSA's Link sign convention, positive `p0` withdraws power from the
sending bus, while `p1` is negative for delivery to the receiving bus. Thus
`-p1 = efficiency * p0`. With efficiency 0.98, 100 MW sent from A delivers
98 MW to B.

Opposing directional links are independent constraints. If both directions
are present, the model can dispatch them simultaneously. This feature does
not add binary anti-counterflow constraints; interpret **net** exchange as
the difference between gross opposing flows.

## Snakemake workflow

The separate rule `apply_directional_ntcs` follows
`transform_market_generators`. It uses scenario-resolved configuration and
only declares the NTC CSV, optional zone mapping, and optional replacement
manifest as inputs when the feature is enabled. When disabled, it copies the
input network and writes empty, schema-correct audits.

For example, to inspect the DAG for a 2050 network:

```shell
snakemake --dry-run resources/networks/composed_2050_market_ntc.nc
```

The rule produces:

| Output | Description |
|---|---|
| `networks/composed_{horizon}_market_ntc.nc` | Network after approved branch replacement and directional link creation. |
| `market_model/ntc_links_{horizon}.csv` | One row per input direction, including zero-capacity rows and their status. |
| `market_model/ntc_reconciliation_{horizon}.csv` | Input versus installed capacity for every direction. |
| `market_model/ntc_replaced_branches_{horizon}.csv` | Existing branches removed by explicit approval, including endpoints and reason. |

Paths are resolved through PyPSA-Eur's `resources()` helper. The composed
network and generator-transformed network are not overwritten. The standard
`solve_network` rule is not redirected to this output.

## Limitations

- NTC capacities and efficiencies are static across snapshots; hourly or
  seasonal profiles are not implemented.
- NTC capacities are commercial transfer limits, not sums of physical line
  ratings. The `source` column can record the provenance used for each
  directional capacity.
- The default replacement mode requires all cross-zonal electricity branches
  to be handled explicitly; it does not guess which physical assets correspond
  to a commercial border.
- Two directional links can create simultaneous opposing flows. Review gross
  and net exchanges and prices when interpreting results.
- The included example capacities are synthetic and must not be used as
  empirical values.

## Tests

The focused validation, transformation, workflow-entrypoint, and dispatch
tests can be run with:

```shell
pixi run -e dev pytest test/test_ntc_validation.py test/test_ntc_transformation.py test/test_ntc_integration.py -q
```
