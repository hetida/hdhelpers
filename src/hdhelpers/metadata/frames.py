"""Functions selecting and extending the metrics of MULTITSFRAMEs by their metadata

The functions keep the metadata consistent with the data: The filter functions restrict the
metadata to the kept metrics (see MultiTSFrameMetadata.restricted_to), replace_metric_ids
switches the metric key of the metadata. They return new DataFrames and leave the input and its
metadata unchanged. Without valid metadata, they raise a MetadataConventionError.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from hdhelpers.exceptions import MissingMetadataError
from hdhelpers.metadata._reading import id_of
from hdhelpers.metadata.attached import read_metadata, set_metadata
from hdhelpers.metadata.conventions import MultiTSFrameMetadata
from hdhelpers.metadata.helpers import check_dataframe, get_inherited_property


def metrics_with_property(multitsframe: pd.DataFrame, label: str, value: Any) -> list[str]:
    """List the metrics inheriting a property with the given value.

    Compares the inherited properties only, never a metadata field of the same name, see
    :func:`hdhelpers.metadata.get_inherited_property`. Metrics lacking the property never match.

    Args:
        multitsframe: DataFrame with per-metric metadata in attrs.
        label: Label of the property. Not a dotted path: Labels containing dots work.
        value: Value the property must equal.

    Returns:
        list[str]: IDs of the matching metrics described in the metadata, in its order; empty if
            the metadata is missing or invalid.

    Code example:

    .. doctest:: metadata.metrics_with_property

        >>> attrs = deepcopy(MULTITSFRAME_METADATA_EXAMPLE)
        >>> attrs["metrics"][0]["inherited"] = {"group": "waterlevel"}
        >>> attrs["metrics"][1]["inherited"] = {"group": "precipitation"}
        >>> multitsframe.attrs = attrs
        >>> md.metrics_with_property(multitsframe, "group", "waterlevel")
        ['plant_a.pressure']
    """
    return [
        metric_id
        for metric_id, property_value in get_inherited_property(multitsframe, label).items()
        if property_value is not None and property_value == value
    ]


def filter_frame_by_metrics(multitsframe: pd.DataFrame, metric_ids: Iterable[str]) -> pd.DataFrame:
    """Keep the rows and metadata of the given metrics only.

    The metadata of the result describes the kept metrics only, its queried metrics are the
    given ones among the queried metrics, see
    :meth:`~hdhelpers.metadata.conventions.MultiTSFrameMetadata.restricted_to`. The metadata of
    the input stays unchanged. The index of the kept rows is kept.

    Args:
        multitsframe: DataFrame with a metric column and per-metric metadata in attrs.
        metric_ids: IDs of the metrics to keep, as in the metric column.

    Returns:
        pd.DataFrame: The rows of the given metrics, with the metadata restricted to them.

    Raises:
        MetadataConventionError: The metadata is missing or invalid.
        ValueError: The DataFrame has no metric column.

    Code example:

    .. doctest:: metadata.filter_frame_by_metrics

        >>> multitsframe.attrs = deepcopy(MULTITSFRAME_METADATA_EXAMPLE)
        >>> pressure = md.filter_frame_by_metrics(multitsframe, ["plant_a.pressure"])
        >>> pressure["metric"].tolist()
        ['plant_a.pressure']
        >>> md.read_metadata(pressure).metric_ids()
        ['plant_a.pressure']
    """
    meta = _multitsframe_metadata(multitsframe)
    kept = list(dict.fromkeys(metric_ids))
    filtered = multitsframe[multitsframe["metric"].isin(kept)]
    set_metadata(filtered, meta.restricted_to(kept))
    return filtered


def filter_frame_by_property(multitsframe: pd.DataFrame, label: str, value: Any) -> pd.DataFrame:
    """Keep the rows and metadata of the metrics inheriting a property with the given value.

    Combines :func:`metrics_with_property` and :func:`filter_frame_by_metrics`, e.g. to split
    the signals of a signal group by a property like "Gruppe".

    Args:
        multitsframe: DataFrame with a metric column and per-metric metadata in attrs.
        label: Label of the property. Not a dotted path: Labels containing dots work.
        value: Value the property must equal.

    Returns:
        pd.DataFrame: The rows of the matching metrics, with the metadata restricted to them.

    Raises:
        MetadataConventionError: The metadata is missing or invalid.
        ValueError: The DataFrame has no metric column.

    Code example:

    .. doctest:: metadata.filter_frame_by_property

        >>> attrs = deepcopy(MULTITSFRAME_METADATA_EXAMPLE)
        >>> attrs["metrics"][1]["inherited"] = {"group": "temperature"}
        >>> multitsframe.attrs = attrs
        >>> group = md.filter_frame_by_property(multitsframe, "group", "temperature")
        >>> group["metric"].tolist()
        ['plant_a.temperature']
        >>> md.read_metadata(group).dataset_metadata.queried_metrics
        ('plant_a.temperature',)
    """
    # filter_frame_by_metrics checks the frame and raises for missing metadata
    return filter_frame_by_metrics(multitsframe, metrics_with_property(multitsframe, label, value))


def _multitsframe_metadata(multitsframe: pd.DataFrame) -> MultiTSFrameMetadata:
    check_dataframe(multitsframe)
    if "metric" not in multitsframe.columns:
        raise ValueError("A MULTITSFRAME needs a metric column.")
    return read_metadata(multitsframe, "MULTITSFRAME", required=True)


def _columns(names: Sequence[str] | Mapping[str, str]) -> dict[str, str]:
    """The columns by name with the field or label they take, from a sequence or mapping"""
    return dict(names) if isinstance(names, Mapping) else {name: name for name in names}


def add_metadata_columns(
    multitsframe: pd.DataFrame,
    fields: Sequence[str] | Mapping[str, str] = (),
    inherited_properties: Sequence[str] | Mapping[str, str] = (),
    *,
    default_value: Any = np.nan,
) -> pd.DataFrame:
    """Add columns with metadata of the metrics, e.g. to group or label rows by a property.

    Each row gets the information of its metric. ``fields`` are read like
    :func:`hdhelpers.metadata.get_metric_info` (without inherited properties), so they can be
    dotted paths. ``inherited_properties`` are read like
    :func:`hdhelpers.metadata.get_inherited_property`, by label, so labels containing dots work.

    Args:
        multitsframe: DataFrame with a metric column and per-metric metadata in attrs.
        fields: Fields or dotted paths of the metric metadata. Given as a sequence, the columns
            are named like the fields; given as a mapping, it maps column names to fields.
        inherited_properties: Labels of inherited properties, as sequence or as mapping from
            column names to labels like fields.
        default_value: Value for rows whose metric lacks the information. pandas may store
            None as NaN, e.g. in string columns.

    Returns:
        pd.DataFrame: A new DataFrame with the added columns and the metadata of the input.

    Raises:
        MetadataConventionError: The metadata is missing or invalid.
        ValueError: The DataFrame has no metric column, a column exists already or is given
            twice.

    Code example:

    .. doctest:: metadata.add_metadata_columns

        >>> attrs = deepcopy(MULTITSFRAME_METADATA_EXAMPLE)
        >>> attrs["metrics"][0]["inherited"] = {"Gruppe": "wasserstand"}
        >>> multitsframe.attrs = attrs
        >>> extended = md.add_metadata_columns(
        ...     multitsframe, {"signal_name": "name"}, ["Gruppe"], default_value="-"
        ... )
        >>> extended["signal_name"].tolist()
        ['Plant A pressure', 'Plant A temperature']
        >>> extended["Gruppe"].tolist()
        ['wasserstand', '-']
    """
    meta = _multitsframe_metadata(multitsframe)
    field_columns = _columns(fields)
    property_columns = _columns(inherited_properties)
    duplicates = sorted(set(field_columns) & set(property_columns))
    existing = sorted((set(field_columns) | set(property_columns)) & set(multitsframe.columns))
    if len(duplicates) > 0 or len(existing) > 0:
        raise ValueError(
            f"Columns given twice: {duplicates}, columns existing already: {existing}."
        )

    def column(values_by_metric: Mapping[str, Any]) -> pd.Series:
        mapping = defaultdict(
            lambda: default_value,
            {metric: value for metric, value in values_by_metric.items() if value is not None},
        )
        return multitsframe["metric"].map(mapping)

    return multitsframe.assign(
        **{name: column(meta.metric_infos(field)) for name, field in field_columns.items()},
        **{
            name: column(meta.inherited_properties(label))
            for name, label in property_columns.items()
        },
    )


def replace_metric_ids(multitsframe: pd.DataFrame, field: str) -> pd.DataFrame:
    """Identify the metrics by another field of their metadata, e.g. "external_id".

    Replaces the IDs in the metric column and switches the metadata to the new metric key: its
    ``metric_key``, ``queried_metrics`` and ``single_metric`` use the new IDs. Queried metrics
    without metadata are dropped from ``queried_metrics``, since their new IDs are unknown.

    Args:
        multitsframe: DataFrame with a metric column and per-metric metadata in attrs.
        field: Field of the metric metadata identifying the metrics from now on. A key, not a
            dotted path: It may contain dots, like ``metric_key``.

    Returns:
        pd.DataFrame: A new DataFrame with the new IDs and the metadata switched to them.

    Raises:
        MetadataConventionError: The metadata is missing or invalid, or the new IDs are not
            unique.
        MissingMetadataError: A metric lacks the field, or a metric of the metric column has no
            metadata.
        ValueError: The DataFrame has no metric column.

    Code example:

    .. doctest:: metadata.replace_metric_ids

        >>> multitsframe.attrs = deepcopy(MULTITSFRAME_METADATA_EXAMPLE)
        >>> by_id = md.replace_metric_ids(multitsframe, "id")
        >>> by_id["metric"].tolist() == md.read_metadata(by_id).metric_ids()
        True
        >>> md.read_metadata(by_id).dataset_metadata.metric_key
        'id'
    """
    meta = _multitsframe_metadata(multitsframe)
    new_ids = {metric_id: id_of(meta.metric(metric_id), field) for metric_id in meta.metric_ids()}
    lacking = [metric_id for metric_id, new_id in new_ids.items() if not isinstance(new_id, str)]
    if len(lacking) > 0:
        raise MissingMetadataError(
            f"The metadata of the metrics {', '.join(map(repr, lacking))} lack the field"
            f" {field!r} as string."
        )
    undescribed = sorted(set(multitsframe["metric"].unique()) - set(new_ids), key=str)
    if len(undescribed) > 0:
        raise MissingMetadataError(
            f"Metrics of the metric column without metadata: {', '.join(map(repr, undescribed))}"
        )
    single_metric = meta.dataset_metadata.single_metric
    new_meta = meta.with_dataset_metadata(
        metric_key=field,
        queried_metrics=[
            new_ids[metric_id]
            for metric_id in meta.dataset_metadata.queried_metrics
            if metric_id in new_ids
        ],
        single_metric=None if single_metric is None else new_ids.get(single_metric),
    )
    result = multitsframe.assign(metric=multitsframe["metric"].map(new_ids))
    set_metadata(result, new_meta)
    return result
