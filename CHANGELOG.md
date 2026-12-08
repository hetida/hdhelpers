## [Unreleased]
- Read `hdhelpers.__version__` from the package metadata, so that `pyproject.toml` is the single source of the version, and show the version in the documentation
- Add a migration guide with steps for each breaking change
- Add functions reading only the properties a metric inherits, by label (also labels containing dots): `get_inherited_property`, `get_all_inherited_properties` and their `get_series_*` and `get_singlets_*` variants, and the model methods `inherited_property`, `inherited_properties` and `all_inherited_properties`
- Add `required=True` to `get_queried_interval` and the `*_inherited_property` functions, raising the new `MissingMetadataError` (a `HelperException` and `ValueError`) if the information is missing, and `timezone=` to `get_queried_interval` for converting start and end
- Add `metrics_with_property`, `filter_frame_by_property` and `filter_frame_by_metrics` selecting the metrics of a MULTITSFRAME by inherited properties or IDs, keeping its metadata consistent, and the model method `MultiTSFrameMetadata.restricted_to`
- Add `add_metadata_columns`, adding columns with metadata fields or inherited properties of the metrics of a MULTITSFRAME, and `replace_metric_ids`, identifying its metrics by another metadata field and switching the metric key of the metadata
- Add `hdhelpers.sampling` analyzing the sampling of a series before quality filtering: `analyze_sampling` returns the sampling interval and its source, regularity, change-only behavior, the typical pause and the heartbeat of on_change metrics as a `SamplingAnalysis`; its steps are available as individual functions
- Add `is_frequency`, `frequency_duration` and `parse_fixed_frequency` to `hdhelpers.helpers`, checking frequencies like the metadata conventions and parsing them to fixed durations
- Split the module of the metadata conventions internally into base types and nested models, rules, and root models, so that it has no import cycles; all names stay importable from `hdhelpers.metadata.conventions`. Models pickled with this version cannot be unpickled with older versions, the other way round works
- Document when the queried interval is missing: for datasets of discrete datapoints and for missing or invalid metadata
- **Breaking:** `get_metric_info`, `get_singlets_metric_info`, `get_series_info`, `get_singlets_info` and the model methods `metric_info` and `metric_infos` no longer use inherited properties by default (`include_inherited=False`). With `include_inherited=True`, inherited properties now take precedence over metadata fields of the same name in all getters, an `InheritedPropertyCollisionWarning` is issued if both differ, and the label is no longer split at dots. See the [migration guide](https://hetida.github.io/hdhelpers/migration.html#migration-unreleased-inherited).
- Include the PEP 561 `py.typed` marker so mypy recognizes the installed package's type annotations.
- describe metadata models in JSON terms in their JSON schemas

## [0.1.0] - 2026-10-28
- Expand documentation with installation instructions, a metadata model reference, shared examples, and clearer API descriptions
- Add validated, immutable metadata models with helpers to read, attach, update, and serialize them. Pandas operations share attached models instead of repeatedly copying metadata. Attached models are stored under attrs["hd_metadata"]; use attrs_to_json before JSON export.
- Improve metadata lookups with consistent fallbacks for missing values, display names, and inherited properties (`include_inherited=True` for dedicated unit/name helpers).
- Add helpers for default time zones, recording information, default aggregation methods, and copying pandas objects without metadata (`copy_without_metadata`).
- **Breaking:** Only the current metadata conventions are supported. Metadata getters ignore invalid metadata and use their documented defaults. Legacy formats and arbitrary glom specs are removed; queries accept field names and dotted paths. See the [migration guide](https://hetida.github.io/hdhelpers/migration.html#migration-0-1-0-conventions).
- **Breaking:** Make Plotly optional: install `hdhelpers[plotting]` for plotting helpers. Core metadata and time zone functionality works without it. See the [migration guide](https://hetida.github.io/hdhelpers/migration.html#migration-0-1-0-plotly).
- Add Python 3.15 support and update development dependencies and test tooling to address the CA certificate issue.
- Expand validation and regression tests, correct lint configuration, and add CI checks of actual installations without Plotly.

## [0.0.9] - 2026-09-10
- singletsframe support

## [0.0.8] - 2026-07-07
- add new plotting-module to wheel

## [0.0.7] - 2026-07-07
- fix circular import
- set pandas dependency >= 3
- minor improvement in tick formats

## [0.0.6] - 2026-07-06
- add color, locale, Plotly theme, timestamp ticks

## [0.0.5] - 2026-07-06
- Nothing changed

## [0.0.4] - 2026-06-25
- Avoid RangeIndex being modified in modify_timezone
- Enhance documentation of modify_timezone

## [0.0.3] - 2026-06-23
- Fixes in modify_timezone
- Disarm dependencies to ease compatibility to designer development
- Enhance documentation

## [0.0.2] - 2026-05-21
- Include helpers for metadata
- Include helper function for modify timezone
- Publish sphinx documentation on GitHub Pages

## [0.0.1] - 2025-09-11
- Test upload on pypi of hdhelpers
- Note: No tagging used as it was only a test upload on pypi
