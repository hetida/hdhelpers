"""Selecting the metrics of MULTITSFRAMEs by their metadata"""

from copy import deepcopy
from typing import Any

import pandas as pd
import pytest

from hdhelpers.metadata import (
    MetadataConventionError,
    attach_metadata,
    filter_frame_by_metrics,
    filter_frame_by_property,
    metrics_with_property,
    read_metadata,
)
from hdhelpers.metadata.conventions import MULTITSFRAME_METADATA_EXAMPLE

PRESSURE = "plant_a.pressure"
TEMPERATURE = "plant_a.temperature"


def multitsframe(groups: dict[str, Any] | None = None) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "timestamp": pd.to_datetime(["2026-01-01T00:00:00Z"] * 3 + ["2026-01-01T00:15:00Z"]),
            "metric": [PRESSURE, TEMPERATURE, "unknown", PRESSURE],
            "value": [1.0, 20.0, 0.0, 1.1],
        }
    )
    attrs = deepcopy(MULTITSFRAME_METADATA_EXAMPLE)
    for metric in attrs["metrics"]:
        group = (groups or {}).get(metric["external_id"])
        if group is not None:
            metric["inherited"] = {"Gruppe": group}
    frame.attrs = attrs
    return frame


def test_metrics_with_property() -> None:
    frame = multitsframe({PRESSURE: "wasserstand", TEMPERATURE: "niederschlag"})

    assert metrics_with_property(frame, "Gruppe", "wasserstand") == [PRESSURE]
    assert metrics_with_property(frame, "Gruppe", "other") == []
    assert metrics_with_property(frame, "unknown label", None) == []
    assert metrics_with_property(pd.DataFrame(), "Gruppe", "wasserstand") == []


def test_metrics_with_property_reads_inherited_properties_only() -> None:
    frame = multitsframe({TEMPERATURE: "Pressure"})

    assert metrics_with_property(frame, "name", "Pressure") == []


def test_filter_frame_by_metrics() -> None:
    frame = multitsframe()

    filtered = filter_frame_by_metrics(frame, iter([PRESSURE, "unknown"]))

    assert filtered["metric"].tolist() == [PRESSURE, "unknown", PRESSURE]
    assert filtered.index.tolist() == [0, 2, 3]
    meta = read_metadata(filtered, "MULTITSFRAME", required=True)
    assert meta.metric_ids() == [PRESSURE]
    assert meta.dataset_metadata.queried_metrics == (PRESSURE,)
    assert read_metadata(frame, "MULTITSFRAME", required=True).metric_ids() == [
        PRESSURE,
        TEMPERATURE,
    ]


def test_filter_frame_by_metrics_shares_attached_metadata() -> None:
    frame = multitsframe()
    attach_metadata(frame)
    original = read_metadata(frame, "MULTITSFRAME", required=True)

    filtered = filter_frame_by_metrics(frame, [TEMPERATURE])

    assert read_metadata(filtered, "MULTITSFRAME", required=True).metrics[0] is original.metrics[1]
    assert read_metadata(frame) is original


def test_filter_frame_by_property() -> None:
    frame = multitsframe({PRESSURE: "wasserstand", TEMPERATURE: "niederschlag"})

    waterlevel = filter_frame_by_property(frame, "Gruppe", "wasserstand")
    none = filter_frame_by_property(frame, "Gruppe", "ueberflutung")

    assert waterlevel["metric"].tolist() == [PRESSURE, PRESSURE]
    assert read_metadata(waterlevel, "MULTITSFRAME", required=True).metric_ids() == [PRESSURE]
    assert none.empty
    assert read_metadata(none, "MULTITSFRAME", required=True).dataset_metadata.queried_metrics == ()


@pytest.mark.parametrize(
    "filter_frame",
    [
        lambda frame: filter_frame_by_metrics(frame, [PRESSURE]),
        lambda frame: filter_frame_by_property(frame, "Gruppe", "wasserstand"),
    ],
)
def test_filtering_requires_metadata(filter_frame: Any) -> None:
    frame = multitsframe()
    frame.attrs = {}

    with pytest.raises(MetadataConventionError):
        filter_frame(frame)


def test_filtering_requires_a_metric_column() -> None:
    with pytest.raises(ValueError, match="metric column"):
        filter_frame_by_metrics(pd.DataFrame({"value": [1.0]}), [PRESSURE])
    with pytest.raises(TypeError):
        filter_frame_by_metrics(pd.Series(dtype=float), [PRESSURE])  # type: ignore[arg-type]
