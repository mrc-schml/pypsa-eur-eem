# Market Model Release Notes

These notes track changes on the `market-model` branch and are separate from the PyPSA-Eur project release notes.

## Configurable generator segmentation ([PR #1](https://github.com/mrc-schml/pypsa-eur-eem/pull/1))

Generator fleets can be represented as configurable offer segments for selected carriers and bidding zones. Each segment has a capacity share and offer price; prices can be specified as absolute values or markups. Other zone/carrier pairs retain their aggregate representation.

The market-model workflow now creates a transformed network for these representations, with configuration validation for segment definitions. The standard composed and solved networks remain unchanged. See the [market generator resolution guide](../market_generator_resolution.md) for configuration details.

## Generator preservation ([PR #2](https://github.com/mrc-schml/pypsa-eur-eem/pull/2))

Selected power generators can now be preserved as individual units in configured bidding zones and carriers, instead of being represented only through aggregate generators. The feature uses stable plant identifiers, supports plant-data updates and additions, and includes an explicit bus-to-bidding-zone mapping.

Preserved generators can be extendable. To limit the number of small units, `individual.min_capacity_mw` can merge plants below the configured threshold into a residual generator; its default is 10 MW.

The feature is opt-in and disabled by default. Configuration validation, example scenarios, tests, and usage guidance are included. See the [market generator resolution guide](../market_generator_resolution.md) for configuration details.

## Directional NTC transfer limits ([PR #3](https://github.com/mrc-schml/pypsa-eur-eem/pull/3))

Cross-border exchange in the zonal market network can now be limited by static, directional net transfer capacities (NTCs). Each CSV row creates one fixed-capacity, unidirectional `Link`; capacities may be asymmetric and are never mirrored. Existing cross-zonal electricity branches are replaced only through an explicit manifest, and the separate `apply_directional_ntcs` rule writes a transformed network plus link, reconciliation and replaced-branch audits. The standard composed and solved networks remain unchanged.

Opposing directions are independent constraints, so gross flows can run in both directions at once. No anti-counterflow constraint is added; interpret net exchange as the difference between gross opposing flows. The feature is opt-in and disabled by default. See the [directional NTC guide](../market_directional_ntc.md) for configuration details.
