# Market Generator Resolution

## Overview

This extension introduces configurable generator resolution for bidding-zone electricity market simulations in PyPSA-Eur.

The implementation supports three representation modes:

- **Aggregate:** Represent a generation technology using one aggregated generator per bidding zone.
- **Segment:** Represent a generation technology using multiple bidding segments with configurable capacity shares and offer prices.
- **Individual:** Represent selected conventional plants as separate fixed-capacity generators using stable source plant IDs.

Generator transformations are implemented as a separate Snakemake workflow step. The standard PyPSA-Eur composed and solved networks remain unchanged.

Directional cross-border transfer limits are available as a subsequent
optional step; see [Directional NTCs for Zonal Market
Networks](market_directional_ntc.md).

## Motivation

Standard generator aggregation represents each generation technology using aggregated generation capacity and marginal costs. This limits the representation of heterogeneous bidding behaviour within a technology.

For example, solar and onshore wind generators may submit different electricity-market offers depending on:

- Renewable support schemes
- Power purchase agreements
- Curtailment opportunity costs
- Contractual obligations
- Other economic incentives

Generator segmentation allows such heterogeneity to be represented without modelling every physical power plant individually.

The resulting market model can represent a stepped supply curve for each configured technology and bidding zone.

## Configuration

The extension is configured through the `market_model.generator_resolution` section.

The default configuration is defined in `config/config.default.yaml`.

```yaml
market_model:
  generator_resolution:
    enabled: false
    default_mode: aggregate

    segment:
      enabled: false
      carriers: []
      bidding_zones: []
      all_bidding_zones: false

      definitions:
        path: data/market_model/generator_segments.csv
      cost_mode: absolute
      validation:
        share_tolerance: 1.0e-8
        require_positive_shares: true
        require_monotonic_prices: true

    individual:
      enabled: false
      carriers: []
      bidding_zones: []
      all_bidding_zones: false
      min_capacity_mw: 10.0

    powerplants:
      use_pypsa_eur_output: true
      bus_to_zone: data/market_model/bus_to_bidding_zone.csv
      supplements: []
```

The feature is disabled by default.

The default mode can be `aggregate` or `segment`; individual preservation is selected explicitly through the `individual` policy.

### Configuration Parameters

| Parameter | Description |
|---|---|
| `generator_resolution.enabled` | Enables the generator-resolution transformation. |
| `generator_resolution.default_mode` | Default representation for configured carriers outside zones explicitly selected for segmentation or individual preservation. Currently `aggregate`. |
| `segment.enabled` | Enables generator segmentation. |
| `segment.carriers` | List of PyPSA generator carriers to transform. |
| `segment.bidding_zones` | Bidding zones in which segmentation is applied. |
| `segment.all_bidding_zones` | Applies segmentation to all available bidding zones when enabled. |
| `segment.definitions.path` | Path to the segment-definition CSV. |
| `segment.cost_mode` | Determines how segment offer prices are interpreted. |
| `segment.validation.share_tolerance` | Numerical tolerance for capacity-share validation. |
| `segment.validation.require_positive_shares` | Requires strictly positive segment capacity shares. |
| `segment.validation.require_monotonic_prices` | Requires non-decreasing offer prices in CSV order. |
| `individual.enabled` | Enables individual physical-plant representation. |
| `individual.carriers` | PyPSA carriers to preserve as individual plants. |
| `individual.bidding_zones` | Bidding zones where individual plants are preserved. |
| `individual.all_bidding_zones` | Preserves the configured carriers in every available bidding zone. |
| `individual.min_capacity_mw` | Capacity threshold in MW for individual mode. Selected plants strictly below the threshold are merged into one `{zone}::{carrier}::individual::residual` generator (`market_model_kind=individual_residual`) per zone and carrier; capacity is summed and marginal cost and efficiency are capacity-weighted. Plants at or above the threshold remain individual. Default `10` MW; set to `0` to keep every plant individual. |
| `powerplants.use_pypsa_eur_output` | Uses the native `build_powerplants` CSV; currently required for individual mode. |
| `powerplants.bus_to_zone` | Explicit mapping from clustered/source buses to bidding-zone bus IDs. |
| `powerplants.supplements` | Ordered source-plant update and append CSVs. |

## Example Configuration

The following example segments solar and onshore wind generators in the Germany-Luxembourg (`DE-LU`) bidding zone.

```yaml
market_model:
  generator_resolution:
    enabled: true
    default_mode: aggregate

    segment:
      enabled: true

      carriers:
        - solar
        - onwind

      bidding_zones:
        - DE-LU

      all_bidding_zones: false

      definitions:
        path: data/market_model/generator_segments.csv

      cost_mode: absolute

      validation:
        share_tolerance: 1.0e-8
        require_positive_shares: true
        require_monotonic_prices: true
```

With this configuration:

- `solar` is segmented in `DE-LU`.
- `onwind` is segmented in `DE-LU`.
- Both carriers are aggregated in other bidding zones.
- Other generator carriers remain unchanged.

### Individual Plant Configuration

The following configuration preserves CCGT plants as individual generators in `DE-LU` and aggregates that carrier elsewhere:

```yaml
market_model:
  generator_resolution:
    enabled: true
    default_mode: aggregate
    individual:
      enabled: true
      carriers: [CCGT]
      bidding_zones: [DE-LU]
      all_bidding_zones: false
    powerplants:
      use_pypsa_eur_output: true
      bus_to_zone: data/market_model/bus_to_bidding_zone.csv
      supplements: []
```

#### Native Plant Source and Stable IDs

Individual mode reads the CSV produced by PyPSA-Eur's `build_powerplants` rule (`resources/powerplants.csv`). The adapter requires these source columns:

| Source column | Normalized field | Use |
|---|---|---|
| `Name` | `name` | Plant-record name. |
| `Fueltype` | `carrier` input | Used with `Technology` to map the source record to a PyPSA carrier. |
| `Technology` | `technology` | Technology classification and carrier mapping. |
| `Country` | `country` | Source identity and provenance; not used to infer a bidding zone. |
| `Capacity` | `capacity_mw` | Installed capacity in MW. A selected plant must have positive capacity. |
| `bus` | `bus` | Source/clustered network bus, mapped separately to a bidding zone. |

Optional source fields include `Efficiency`, `DateIn`, `DateOut`, `EIC`, `projectID`, latitude/longitude, and an explicit `plant_id`. Efficiency and source dates are retained where available. Build year uses `build_year` when supplied, otherwise `DateIn`; if neither is available, it is set to zero. Lifetime uses `lifetime` when supplied, otherwise the difference between `DateOut` and `DateIn` when both exist. Incomplete dates produce an unbounded lifetime.

The stable-ID hierarchy is:

1. An explicit `plant_id`.
2. `EIC`.
3. `projectID` when there is no EIC.
4. A SHA-256 fingerprint of country, name, fuel, technology, capacity, latitude, and longitude when neither identifier is available.

Identifiers are canonicalized so collection ordering does not affect the result. Repeated EICs use distinct project IDs where possible, then distinct fingerprints. Repeated project IDs use distinct fingerprints. If rows remain indistinguishable, or an explicit ID is duplicated, normalization fails rather than assigning row-order-dependent IDs. Changes to fingerprint fields can change a fallback ID; prefer a source-provided ID when available.

#### Unit and Block Ambiguity

One source row becomes one fixed-capacity market generator. A row is a source-record identity, not proof that the record represents exactly one physical turbine or unit: a source may report a multi-unit plant or a capacity block as one row. This transformation does not split blocks into physical units, infer unit counts, or create unit-specific operating constraints. Stable IDs preserve source-record identity and do not resolve that source-data ambiguity.

#### Bus-to-Zone Mapping

The mapping file is a CSV with `bus` and `bidding_zone` columns. Each source bus may appear only once, and neither field may be empty. Map original buses or clustered buses to bidding-zone bus names in the composed network. When a source bus is not directly listed, the chained `resources/busmap.csv` can resolve it to a clustered bus before applying the explicit mapping. A source bus that is itself a network bidding-zone bus can also be used directly.

An example mapping is provided at `data/market_model/bus_to_bidding_zone.csv.example`; copy or adapt it to the configured `bus_to_zone` path.

Every selected plant must resolve to exactly one available bidding-zone bus. Conflicting routes and unavailable zones fail validation. The implementation never infers a zone from country. Appended rows specify `bidding_zone` directly; it must match an electricity bus in the network.

#### Update and Append Supplements

Supplements are listed under `powerplants.supplements` and applied in order. Each entry has a `path`, a `mode` (`update` or `append`), and an optional `match_on` column (defaults to `plant_id`).

| Mode | Contract |
|---|---|
| `update` | Each `match_on` value must match exactly one source row. Only non-empty cells are applied. The source `plant_id` and provenance fields cannot be overwritten. A `bus` update must also set `bidding_zone`; updates cannot move an individually preserved plant between zones or carriers. |
| `append` | Requires unique `plant_id`, `name`, `bidding_zone`, `carrier`, and positive `capacity_mw`. `match_on` must be `plant_id`; IDs must not already exist. |

Updates and appends are audited with the action, match key, supplement path, changed fields, plant ID, source provenance, zone, carrier, and capacity. If an appended plant cannot inherit marginal cost, efficiency, or availability from an existing zone/carrier fleet, provide `marginal_cost`, `efficiency`, and static `p_max_pu` in its supplement. A supplied static marginal cost overrides an inherited dynamic marginal-cost profile; a supplied `p_max_pu` defines a constant availability profile.

For example:

```yaml
market_model:
  generator_resolution:
    powerplants:
      supplements:
        - path: data/market_model/powerplant_updates.csv
          mode: update
          match_on: plant_id
        - path: data/market_model/powerplant_additions.csv
          mode: append
          match_on: plant_id
```

An append CSV includes `plant_id,name,bidding_zone,carrier,capacity_mw`; it may also include plant-level fields such as `efficiency`, `marginal_cost`, `p_max_pu`, `build_year`, and `lifetime`. Updates must not change the stable ID or reserved provenance fields.

## Segment Definitions

Generator segments are defined in a CSV file.

The default location is:

`data/market_model/generator_segments.csv`

An example file is provided at:

`data/market_model/generator_segments.csv.example`

The example file must be copied or adapted to create the actual segment-definition CSV.

### Required Columns

| Column | Description |
|---|---|
| `bidding_zone` | Bidding zone in which the segment is created. |
| `carrier` | Original PyPSA generator carrier. |
| `segment` | Unique segment identifier within the bidding-zone/carrier combination. |
| `capacity_share` | Share of the total installed capacity assigned to the segment. |
| `offer_price` | Segment offer price in EUR/MWh or markup, depending on the cost mode. |

### Example Segment File

```csv
bidding_zone,carrier,segment,capacity_share,offer_price
DE-LU,solar,01-negative,0.30,-20.0
DE-LU,solar,02-zero,0.50,0.0
DE-LU,solar,03-positive,0.20,10.0
DE-LU,onwind,01-negative,0.25,-15.0
DE-LU,onwind,02-zero,0.50,0.0
DE-LU,onwind,03-positive,0.25,8.0
```

The number of rows determines the number of segments for each bidding-zone/carrier combination.

The capacity shares must sum to one:

```math
\sum_s \alpha_{z,c,s} = 1
```

where:

- $`z`$ denotes the bidding zone.
- $`c`$ denotes the generator carrier.
- $`s`$ denotes the segment.
- $`\alpha_{z,c,s}`$ denotes the segment capacity share.

Segment identifiers must be unique within each bidding-zone/carrier combination.

When monotonic price validation is enabled, offer prices must be non-decreasing in CSV row order.

The offer prices in this example are illustrative and are not calibrated to observed electricity-market bids.

## Segmentation Methodology

### Installed Capacity

For each bidding zone and carrier, the original installed capacity is calculated as:

```math
P_{z,c} = \sum_{g \in G_{z,c}} P_g
```

where $`G_{z,c}`$ is the set of generators belonging to bidding zone $`z`$ and carrier $`c`$.

Each segment receives a configured share:

```math
P_{z,c,s} = \alpha_{z,c,s} P_{z,c}
```

Consequently:

```math
\sum_s P_{z,c,s} = P_{z,c}
```

The transformation therefore preserves total installed capacity.

### Example Capacity Split

Assume 10 GW of installed solar capacity in `DE-LU`.

| Segment | Capacity share | Installed capacity | Offer price |
|---|---:|---:|---:|
| 01-negative | 30% | 3 GW | -20 EUR/MWh |
| 02-zero | 50% | 5 GW | 0 EUR/MWh |
| 03-positive | 20% | 2 GW | 10 EUR/MWh |
| **Total** | **100%** | **10 GW** | |

The resulting generators represent bidding blocks rather than individual physical power plants.

### Offer Prices

Two cost modes are supported.

#### Absolute Mode

The configured `offer_price` becomes the generator's marginal cost:

```math
MC_{z,c,s} = b_{z,c,s}
```

where $`b_{z,c,s}`$ is the configured offer price.

#### Markup Mode

The configured offer price is interpreted as a markup over the capacity-weighted marginal cost of the original generator fleet:

```math
MC_{z,c,s} = \overline{MC}_{z,c} + b_{z,c,s}
```

where:

```math
\overline{MC}_{z,c} = \frac{\sum_{g \in G_{z,c}} P_g MC_g}{\sum_{g \in G_{z,c}} P_g}
```

The cost mode is selected through `segment.cost_mode`.

Both modes support positive and negative offer prices or markups.

## Availability Profiles

Generator segmentation preserves the total available generation capacity in every snapshot.

For each bidding-zone/carrier combination, the original available capacity is:

```math
A_{z,c,t} = \sum_{g \in G_{z,c}} P_g a_{g,t}
```

where:

- $`P_g`$ is the installed capacity of generator $`g`$.
- $`a_{g,t}`$ is its per-unit availability in snapshot $`t`$.

The aggregated availability factor is:

```math
a_{z,c,t} = \frac{A_{z,c,t}}{P_{z,c}}
```

Every segment receives this availability factor:

```math
a_{z,c,s,t} = a_{z,c,t}
```

Consequently:

```math
\sum_s P_{z,c,s} a_{z,c,s,t} = A_{z,c,t}
```

This ensures that segmentation does not artificially increase or decrease available generation capacity.

### Example Available Capacity

Assume:

- 10 GW installed solar capacity.
- Hourly availability factor of 0.6.

The total available capacity is 6 GW.

| Segment | Installed capacity | Available capacity |
|---|---:|---:|
| 01-negative | 3 GW | 1.8 GW |
| 02-zero | 5 GW | 3.0 GW |
| 03-positive | 2 GW | 1.2 GW |
| **Total** | **10 GW** | **6 GW** |

All segments receive the same capacity-weighted availability factor.

Individual source-generator availability profiles are not preserved separately.

## Aggregation Outside Selected Bidding Zones

Configured carriers are aggregated outside the selected segmentation zones.

For example:

| Bidding zone | Carrier | Representation |
|---|---|---|
| DE-LU | solar | Segment |
| DE-LU | onwind | Segment |
| FR | solar | Aggregate |
| FR | onwind | Aggregate |
| NL | solar | Aggregate |
| NL | onwind | Aggregate |

Aggregation produces one generator per bidding-zone/carrier combination.

Installed capacities are summed, while supported static attributes are calculated using capacity-weighted averages.

Hourly availability is aggregated to preserve total available capacity.

### Capacity-Weighted Attributes

For a static generator attribute $`x_g`$, the aggregated value is:

```math
\overline{x}_{z,c} = \frac{\sum_{g \in G_{z,c}} P_g x_g}{\sum_{g \in G_{z,c}} P_g}
```

This approach is applied to supported attributes such as:

- Marginal costs
- Generator efficiency
- Static minimum per-unit output
- Static maximum per-unit output

Not all physical or operational generator characteristics can be represented meaningfully by capacity-weighted averages.

In particular, unit-commitment and ramping constraints require separate treatment.

## Generator-Resolution Policies

The representation is determined independently for each bidding-zone/carrier combination.

The current implementation supports:

- `aggregate`
- `segment`
- `individual`

The resolution policy is implemented in:

`scripts/generator_resolution/policy.py`

The transformation uses the configured carriers and bidding zones to select the appropriate representation.

### Policy Selection

The policy follows these principles:

1. If generator resolution is disabled, the network remains unchanged.
2. Enabled segmentation and individual-preservation policies select carriers for transformation.
3. Selected segment carriers in configured zones are segmented.
4. Selected individual carriers in configured zones are represented plant by plant.
5. Other configured pairs use the configured default mode.
6. A zone/carrier pair cannot be explicitly selected for both segmentation and individual preservation.
7. Unconfigured carriers remain unchanged.

Selection is resolved per zone/carrier pair. For example, CCGT can be preserved individually in `DE-LU` and segmented in `FR` in the same run. Selecting both modes for `DE-LU/CCGT` is an error. When individual mode is enabled with `all_bidding_zones: true`, every available zone is selected for each configured individual carrier.

## Snakemake Integration

The transformation is implemented as a separate Snakemake rule:

`transform_market_generators`

The rule is defined in:

`rules/market_model.smk`

The corresponding transformation script is:

`scripts/transform_market_generators.py`

### Workflow

The transformation takes place after network composition.

1. Build the electricity network.
2. Cluster the network.
3. Compose the network for the planning horizon.
4. Transform generators according to the configured resolution policies.
5. Export the transformed market-model network.

The transformation does not automatically replace the standard PyPSA-Eur solve workflow.

To request the transformed network directly, target a concrete horizon output. With the default run path, for example:

```shell
snakemake --dry-run resources/networks/composed_2050_market_generators.nc
```

Remove `--dry-run` to build the target. The output path follows the configured `resources()` run/shared-resource settings. When individual preservation is enabled, Snakemake adds the native `resources/powerplants.csv`, chained busmap, explicit bus-to-zone map, and every configured supplement as inputs. `resources/powerplants.csv` is produced by `build_powerplants`.

### Inputs

The rule uses:

- The composed PyPSA-Eur network.
- The resolved market-model configuration.
- The segment-definition CSV when segmentation is enabled.
- The native `resources/powerplants.csv`, chained `resources/busmap.csv`, explicit bus-to-zone map, and configured supplement CSVs when individual preservation is enabled.

The composed network follows the naming convention:

`networks/composed_{horizon}.nc`

### Outputs

The rule produces:

| Output | Description |
|---|---|
| `networks/composed_{horizon}_market_generators.nc` | Transformed PyPSA network. |
| `market_model/generator_transformation_{horizon}.csv` | Generator and supplement audit, including individual plant IDs and source provenance. |
| `market_model/generator_reconciliation_{horizon}.csv` | Installed-capacity reconciliation, including declared individual-plant additions or corrections. |

The output paths are resolved using PyPSA-Eur's `resources()` helper.

The original composed network is not overwritten.

### Scenario Configuration

The Snakemake rule uses PyPSA-Eur's configuration helpers:

- `get_config(wildcards)`
- `config_provider()`

This allows generator segmentation to be configured independently for different scenarios.

## Validation

The transformation includes validation of:

- Installed-capacity conservation.
- Hourly available-capacity conservation.
- Native plant-to-composed-network capacity reconciliation for individual pairs.
- Explicit and unambiguous source-bus-to-zone mapping.
- Positive individual capacity and non-missing marginal cost/efficiency after supplements or fleet fallbacks.
- Segment capacity shares.
- Segment offer prices.
- Unique stable plant IDs and generator names.
- Valid bidding-zone assignments.
- Fixed generator capacities.

### Capacity Reconciliation

Installed capacity is compared before and after the transformation for each bidding-zone/carrier combination.

The reconciliation output contains:

| Column | Description |
|---|---|
| `bidding_zone` | Bidding-zone identifier. |
| `carrier` | Generator carrier. |
| `before_mw` | Installed capacity before transformation. |
| `after_mw` | Installed capacity after transformation. |
| `difference_mw` | Difference between transformed and original capacity. |
| `native_before_mw` | Native plant-table capacity before supplements (individual pairs). |
| `native_after_mw` | Plant-table capacity after ordered supplements (individual pairs). |
| `appended_mw` | Capacity introduced by append supplements (individual pairs). |
| `supplement_adjustment` | Whether an update supplement supplied `capacity_mw` for the pair (individual pairs). |

For individual generators, the native table must reconcile with the composed fleet before transformation unless an explicit capacity update declares a correction. After supplements, transformed capacity must match the corrected plant table. Without a capacity update, total capacity must equal the composed fleet plus declared appended MW. Unexplained differences fail before the network is mutated. Correct bus-to-zone assignments in the mapping file rather than moving an individual plant through a supplement.

The difference is calculated as:

```math
\Delta P_{z,c} = P_{z,c}^{\text{after}} - P_{z,c}^{\text{before}}
```

Aggregate and segment transformations, and individual transformations without declared capacity changes, require:

```math
\left|\Delta P_{z,c}\right| \leq \varepsilon
```

where $`\varepsilon`$ represents the numerical validation tolerance.

For individual plants, appended capacity and explicit supplement corrections are reported as intentional differences. Any other difference between the native source fleet and the composed network is rejected.

Hourly available capacity is validated separately for every snapshot. Individual plants without a static `p_max_pu` supplement inherit the common capacity-weighted availability profile of their zone/carrier fleet. When declared capacity additions change total capacity, this common profile is applied to the resulting fleet capacity. A supplement-provided `p_max_pu` defines a constant per-unit profile for that plant.

### Automated Tests

Tests are located in:

- `test/test_generator_preservation.py`
- `test/test_generator_resolution_policy.py`
- `test/test_generator_aggregation.py`
- `test/test_generator_segmentation.py`
- `test/test_transform_market_generators.py`
- `test/test_powerplant_identifiers.py`
- `test/test_powerplant_supplements.py`
- `test/test_config_schema.py`

The tests cover policy selection and conflicts; selected- and all-zone preservation; valid mixed segment/individual modes across zones; stable-ID generation and ambiguous identifiers; update/append validation and audit; native-to-network capacity reconciliation; effective hourly availability; unchanged and disabled-mode behavior; and static attributes and profiles across NetCDF export/reimport.

Run the focused regression suite with:

```shell
pixi run -e test pytest \
  test/test_generator_preservation.py \
  test/test_transform_market_generators.py \
  test/test_generator_resolution_policy.py \
  test/test_powerplant_identifiers.py \
  test/test_powerplant_supplements.py \
  test/test_config_schema.py -q
```

The Snakemake dependency path can be smoke-tested with the individual-mode fixture:

```shell
pixi run -e test snakemake --dry-run --cores 1 \
  resources/networks/composed_2050_market_generators.nc \
  --configfile test/test_data/market_model/snakemake_individual_config.yaml
```

### Validation Before Merging

Before merging changes to the transformation workflow, verify:

- [ ] All relevant Python tests pass.
- [ ] Ruff linting and formatting checks pass.
- [ ] The Snakemake dry-run resolves the correct dependencies.
- [ ] The transformed market-model network can be generated.
- [ ] Installed capacity is conserved.
- [ ] Hourly available capacity is conserved.
- [ ] Unconfigured generators remain unchanged.
- [ ] NetCDF export and reimport preserve relevant generator attributes.
- [ ] Audit and reconciliation outputs contain the expected results.

## Limitations

### Fixed Generator Capacities

The current implementation requires fixed installed capacities.

Generators with `p_nom_extendable=True` are rejected, except in zone/carrier pairs preserved individually.

For an extendable fleet in an individually preserved pair, each existing plant becomes a fixed generator (`p_nom_extendable=False`). One additional generator named `{zone}::{carrier}::individual::expansion` (`market_model_kind=individual_expansion`) keeps the extendability:

- `p_nom=0`, `p_nom_extendable=True`
- `p_nom_max` is the source `p_nom_max` minus the preserved capacity (infinite if unbounded)
- `capital_cost` is the capacity-weighted source mean
- marginal cost, efficiency and availability profiles are inherited from the fleet

A fleet mixing extendable and fixed generators in one pair is rejected.

Segmenting extendable generators would require additional treatment of investment variables and expansion constraints.

### Bidding-Zone Representation

The composed network's generator buses correspond to bidding-zone identifiers. Native plant buses require an explicit mapping to those buses, optionally through the chained network busmap.

### Time-Dependent Attributes

Aggregate and segment modes transform time-dependent `p_max_pu` availability profiles. Individual plants receive the common capacity-weighted availability profile of their zone/carrier fleet unless a plant-specific static `p_max_pu` is explicitly supplied. They also inherit a capacity-weighted dynamic marginal-cost profile from the source fleet when one exists; a supplement-provided static marginal cost overrides that profile for the plant.

Plant-specific dynamic marginal-cost and other dynamic operational profiles are not reconstructed.

### Individual-Plant Economic and Operational Data

The native plant table does not provide complete plant-specific market costs or outage profiles. Individual plants use source efficiency and commissioning/retirement years when present; otherwise, marginal cost and missing efficiency are inherited from the composed zone/carrier fleet. Missing essential values fail rather than defaulting to zero. Aggregated unit-commitment and ramp constraints cannot be redistributed to physical plants and cause individual preservation to fail.

### Physical Interpretation

Segments represent market bidding blocks, not physical generating units.

Individual representation retains plant IDs, capacity and source dates, but does not restore plant-specific outage profiles or redistribute aggregated unit-commitment constraints.

### Market-Price Interpretation

The transformation changes the representation of generator offers but does not itself perform market clearing.

The resulting prices depend on the subsequent optimisation model, network constraints, and bidding assumptions.

### Calibration

The example capacity shares and offer prices are illustrative.

Empirical calibration is required before drawing conclusions about electricity-price formation or variability.

## Planned Extensions

The generator-resolution framework is designed to support additional market-modelling features.

Planned extensions include:

1. Unit commitment for preserved physical generators.
2. Reserve co-optimisation.
3. Scarcity pricing.
4. Calibration of segment shares and offer prices against observed market behaviour.

## Related Files

| File | Purpose |
|---|---|
| `doc/market_directional_ntc.md` | Directional NTC configuration, workflow, and safety policy. |
| `config/config.default.yaml` | Default generator-resolution configuration. |
| `config/schema.default.json` | Configuration schema. |
| `data/market_model/generator_segments.csv.example` | Example segment definitions. |
| `data/market_model/bus_to_bidding_zone.csv.example` | Example source-bus to bidding-zone mapping. |
| `rules/market_model.smk` | Snakemake integration. |
| `scripts/transform_market_generators.py` | Main transformation script. |
| `scripts/generator_resolution/policy.py` | Resolution-policy selection. |
| `scripts/generator_resolution/common.py` | Shared transformation utilities. |
| `scripts/generator_resolution/aggregate.py` | Generator aggregation. |
| `scripts/generator_resolution/segment.py` | Generator segmentation. |
| `scripts/generator_resolution/preserve.py` | Individual plant mapping and generator construction. |
| `scripts/generator_resolution/powerplants.py` | Native plant normalization and stable IDs. |
| `scripts/generator_resolution/supplements.py` | Ordered plant updates/appends and audit records. |
| `test/test_generator_resolution_policy.py` | Resolution-policy tests. |
| `test/test_generator_aggregation.py` | Aggregation tests. |
| `test/test_generator_segmentation.py` | Segmentation tests. |
| `test/test_generator_preservation.py` | Individual, all-zone, mixed-mode, and conflict integration tests. |
| `test/test_transform_market_generators.py` | Integration tests. |
| `test/test_powerplant_identifiers.py` | Stable ID and native adapter tests. |
| `test/test_powerplant_supplements.py` | Plant supplement tests. |
| `test/test_config_schema.py` | Generator-preservation config validation. |
| `test/test_data/market_model/native_powerplants_multizone.csv` | Multi-zone native plant fixture. |
| `test/test_data/market_model/snakemake_individual_config.yaml` | Individual-mode Snakemake dry-run fixture. |
