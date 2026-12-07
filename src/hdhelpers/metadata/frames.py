"""Functions selecting the metrics of MULTITSFRAMEs by their metadata

The filter functions keep the metadata consistent with the data: The result carries the metadata
of the kept metrics only, see MultiTSFrameMetadata.restricted_to.
"""

from collections.abc import Iterable
from typing import Any

import pandas as pd

from hdhelpers.metadata.attached import read_metadata, set_metadata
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
    check_dataframe(multitsframe)
    if "metric" not in multitsframe.columns:
        raise ValueError("A MULTITSFRAME needs a metric column.")
    meta = read_metadata(multitsframe, "MULTITSFRAME", required=True)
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
