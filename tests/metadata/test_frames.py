"""Selecting the metrics of MULTITSFRAMEs by their metadata"""

from copy import deepcopy
from typing import Any

import numpy as np
import pandas as pd
import pytest

from hdhelpers.exceptions import MissingMetadataError
from hdhelpers.metadata import (
    MetadataConventionError,
    add_metadata_columns,
    attach_metadata,
    filter_frame_by_metrics,
    filter_frame_by_property,
    metrics_with_property,
    read_metadata,
    replace_metric_ids,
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


FRAME_FUNCTIONS = [
    lambda frame: filter_frame_by_metrics(frame, [PRESSURE]),
    lambda frame: filter_frame_by_property(frame, "Gruppe", "wasserstand"),
    lambda frame: add_metadata_columns(frame, ["name"]),
    lambda frame: replace_metric_ids(frame, "id"),
]


@pytest.mark.parametrize("function", FRAME_FUNCTIONS)
def test_frame_functions_require_metadata(function: Any) -> None:
    frame = multitsframe()
    frame.attrs = {}

    with pytest.raises(MetadataConventionError):
        function(frame)


@pytest.mark.parametrize("function", FRAME_FUNCTIONS)
def test_frame_functions_require_a_metric_column(function: Any) -> None:
    frame = multitsframe().drop(columns="metric")

    with pytest.raises(ValueError, match="metric column"):
        function(frame)
    with pytest.raises(TypeError):
        function(pd.Series(dtype=float))


def known_metrics() -> pd.DataFrame:
    frame = multitsframe({PRESSURE: "wasserstand"})
    return frame[frame["metric"] != "unknown"]


def test_add_metadata_columns() -> None:
    frame = multitsframe({PRESSURE: "wasserstand"})

    extended = add_metadata_columns(frame, ["name", "unit"], ["Gruppe"])

    assert extended["name"].tolist() == [
        "Plant A pressure",
        "Plant A temperature",
        np.nan,
        "Plant A pressure",
    ]
    assert extended["unit"].fillna("missing").tolist() == ["bar", "°C", "missing", "bar"]
    assert extended["Gruppe"].tolist()[0] == "wasserstand"
    assert extended["Gruppe"].isna().tolist() == [False, True, True, False]
    assert "name" not in frame.columns
    assert read_metadata(extended) == read_metadata(frame)


def test_add_metadata_columns_named_by_mapping_with_default() -> None:
    frame = multitsframe({PRESSURE: "wasserstand"})
    frame = frame[frame["metric"] != "unknown"]

    extended = add_metadata_columns(
        frame,
        {"signal": "external_id"},
        {"group": "Gruppe", "dotted": "a.b"},
        default_value="none",
    )

    assert extended["signal"].tolist() == extended["metric"].tolist()
    assert extended["group"].tolist() == ["wasserstand", "none", "wasserstand"]
    assert extended["dotted"].tolist() == ["none"] * 3


def test_add_metadata_columns_rejects_existing_and_duplicate_columns() -> None:
    frame = multitsframe()

    with pytest.raises(ValueError, match=r"existing already: \['value'\]"):
        add_metadata_columns(frame, {"value": "name"})
    with pytest.raises(ValueError, match=r"given twice: \['name'\]"):
        add_metadata_columns(frame, ["name"], ["name"])


def test_replace_metric_ids() -> None:
    frame = known_metrics()
    attrs = deepcopy(frame.attrs)
    attrs["dataset_metadata"]["queried_metrics"] = [TEMPERATURE, "queried only", PRESSURE]
    frame.attrs = attrs
    ids = {metric["external_id"]: metric["id"] for metric in attrs["metrics"]}

    replaced = replace_metric_ids(frame, "id")

    meta = read_metadata(replaced, "MULTITSFRAME", required=True)
    assert replaced["metric"].tolist() == [ids[PRESSURE], ids[TEMPERATURE], ids[PRESSURE]]
    assert meta.dataset_metadata.metric_key == "id"
    assert meta.metric_ids() == [ids[PRESSURE], ids[TEMPERATURE]]
    assert meta.dataset_metadata.queried_metrics == (ids[TEMPERATURE], ids[PRESSURE])
    assert frame["metric"].tolist() == [PRESSURE, TEMPERATURE, PRESSURE]
    assert read_metadata(frame, "MULTITSFRAME", required=True).dataset_metadata.metric_key == (
        "external_id"
    )
    assert (
        replace_metric_ids(replaced, "external_id")["metric"].tolist() == frame["metric"].tolist()
    )


def test_replace_metric_ids_maps_single_metric() -> None:
    frame = known_metrics()
    frame = frame[frame["metric"] == PRESSURE]
    attrs = deepcopy(frame.attrs)
    attrs["metrics"] = attrs["metrics"][:1]
    attrs["dataset_metadata"] |= {"queried_metrics": [PRESSURE], "single_metric": PRESSURE}
    frame.attrs = attrs

    replaced = replace_metric_ids(frame, "id")

    meta = read_metadata(replaced, "MULTITSFRAME", required=True)
    assert meta.dataset_metadata.single_metric == attrs["metrics"][0]["id"]


def test_replace_metric_ids_requires_the_field_and_metadata_of_all_metrics() -> None:
    with pytest.raises(MissingMetadataError, match="'signal_id'"):
        replace_metric_ids(known_metrics(), "signal_id")
    with pytest.raises(MissingMetadataError, match="'unknown'"):
        replace_metric_ids(multitsframe(), "id")


def test_replace_metric_ids_requires_unique_ids() -> None:
    frame = known_metrics()
    attrs = deepcopy(frame.attrs)
    for metric in attrs["metrics"]:
        metric["site"] = "north"
    frame.attrs = attrs

    with pytest.raises(MetadataConventionError):
        replace_metric_ids(frame, "site")
