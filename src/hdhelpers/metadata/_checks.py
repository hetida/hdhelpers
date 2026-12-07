"""The rules of the metadata conventions which JSON Schema cannot express

Issues and errors of metadata violating the conventions, and the checks of
check_metadata_conventions and of the models' validation. Import the public names from
hdhelpers.metadata.conventions.
"""

import difflib
import re
from collections import Counter
from enum import StrEnum
from functools import cache, lru_cache
from importlib import resources
from typing import Any, Literal

import pandas as pd
from pydantic import (
    BaseModel,
    Field,
)

from hdhelpers.metadata._models import (
    REF_INTERVAL_FIELDS,
    ConventionModel,
    MetricComment,
    MetricCommentReply,
    MetricMetadata,
    RecordingMode,
    SharedValueDimensionMetadata,
    SignalGroupMetadata,
    TimeseriesDataType,
    ValueDimensionMetadata,
)
from hdhelpers.metadata._reading import MetadataReading


class MetadataIssueSeverity(StrEnum):
    """Severity of an issue found when checking metadata against the metadata conventions

    error: Violates the conventions, so consumers like components may misinterpret the metadata.
    warning: Likely a mistake, e.g. metadata not matching the data.
    """

    ERROR = "error"
    WARNING = "warning"


class MetadataConventionIssue(BaseModel):
    """A problem found when checking metadata against the metadata conventions

    An error for a violation of the conventions, a warning for a likely mistake.
    """

    severity: MetadataIssueSeverity
    location: str = Field(
        ...,
        description="Where the issue occurs, e.g. metrics[0].value_dimensions[1].column in the"
        " checked metadata. Empty for the checked object as a whole.",
    )
    message: str = Field(..., description="Explanation of the problem")


class MetadataConventionError(ValueError):
    """Raised when required metadata is missing, invalid or of the wrong type.

    Attributes:
        issues (list[MetadataConventionIssue]): Individual problems with severity, location
            and message.
    """

    def __init__(self, issues: list[MetadataConventionIssue]) -> None:
        self.issues = issues
        super().__init__(
            "Violates the metadata conventions: "
            + _listing([f"{issue.location}: {issue.message}" for issue in issues], 5)
        )


def _error(location: str, message: str) -> MetadataConventionIssue:
    return MetadataConventionIssue(
        severity=MetadataIssueSeverity.ERROR, location=location, message=message
    )


def _warning(location: str, message: str) -> MetadataConventionIssue:
    return MetadataConventionIssue(
        severity=MetadataIssueSeverity.WARNING, location=location, message=message
    )


def _location(loc: tuple[int | str, ...]) -> str:
    """Format a pydantic error location like metrics[0].value_dimensions[1].column"""
    location = ""
    for part in loc:
        if isinstance(part, int):
            location += f"[{part}]"
        else:
            location += f".{part}" if location != "" else part
    return location


def _listing(items: list[str], max_items: int = 10) -> str:
    listed = ", ".join(f'"{item}"' for item in items[:max_items])
    if len(items) > max_items:
        listed += f" and {len(items) - max_items} more"
    return listed


def _check_duplicate_columns(
    value_dimensions: list[dict[str, Any]], location: str
) -> list[MetadataConventionIssue]:
    counts = Counter(value_dimension["column"] for value_dimension in value_dimensions)
    return [
        _error(location, f'Value dimension column "{column}" occurs more than once.')
        for column, count in counts.items()
        if count > 1
    ]


def _check_interval(
    obj: dict[str, Any], location: str, start_key: str, end_key: str
) -> list[MetadataConventionIssue]:
    """Check an interval given by start and end fields of the object at location"""
    start = obj.get(start_key)
    end = obj.get(end_key)
    if (start is None) != (end is None):
        missing_key = start_key if start is None else end_key
        return [
            _error(
                f"{location}.{missing_key}",
                f"Start and end of an interval must be provided together, but {missing_key}"
                " is missing.",
            )
        ]
    if start is not None and end is not None and pd.Timestamp(start) > pd.Timestamp(end):
        return [_error(f"{location}.{start_key}", f"Start is after end {end}.")]
    return []


@lru_cache(maxsize=1024)
def _is_frequency(value: str) -> bool:
    """Whether value is a Pandas date offset alias or a timedelta string

    A unit is required, since e.g. "1" would be a timedelta string of 1 nanosecond.
    """
    if re.search("[A-Za-z]", value) is None:
        return False
    try:
        pd.tseries.frequencies.to_offset(value)
    except ValueError:
        try:
            # e.g. "nan" gives NaT
            return bool(pd.notna(pd.to_timedelta(value)))
        except ValueError:
            return False
    return True


@lru_cache(maxsize=1024)
def _duration(value: str) -> pd.Timedelta | None:
    """The fixed duration of a frequency, None if calendar based like "MS" or no frequency"""
    try:
        offset = pd.tseries.frequencies.to_offset(value)
    except ValueError:
        try:
            # e.g. "P1D" or "1 days"
            duration = pd.to_timedelta(value)
        except ValueError:
            return None
        return None if pd.isna(duration) else duration
    if isinstance(offset, pd.offsets.Day):
        # a calendar day since pandas 3, i.e. 24 hours in UTC
        return pd.Timedelta(days=offset.n)
    if isinstance(offset, pd.offsets.Tick):
        return pd.Timedelta(offset)
    # calendar based, e.g. months
    return None


@lru_cache(maxsize=1024)
def _offset_count(value: str) -> int:
    """The count n of a calendar based frequency, e.g. 3 for "3MS\""""
    return int(pd.tseries.frequencies.to_offset(value).n)


def _not_a_frequency(location: str, value: str) -> MetadataConventionIssue:
    return _error(
        location,
        f'"{value}" is not a Pandas date offset alias or timedelta string, e.g. "15min".',
    )


def _check_frequency(
    obj: dict[str, Any], field: str, location: str
) -> list[MetadataConventionIssue]:
    """Check that a frequency field is a positive frequency"""
    value = obj.get(field)
    if value is None:
        return []
    if not _is_frequency(value):
        return [_not_a_frequency(f"{location}.{field}", value)]
    duration = _duration(value)
    positive = duration > pd.Timedelta(0) if duration is not None else _offset_count(value) > 0
    return [] if positive else [_error(f"{location}.{field}", f'"{value}" is not positive.')]


def _check_offset(
    obj: dict[str, Any], frequency_field: str, offset_field: str, location: str
) -> list[MetadataConventionIssue]:
    """Check the offset of the timestamps against the intervals of a valid frequency"""
    offset = obj[offset_field]
    offset_location = f"{location}.{offset_field}"
    if not _is_frequency(offset):
        return [_not_a_frequency(offset_location, offset)]
    offset_duration = _duration(offset)
    if offset_duration is None or offset_duration < pd.Timedelta(0):
        return [
            _error(offset_location, f'"{offset}" is not a non-negative timedelta, e.g. "4min".')
        ]
    # None for calendar based frequencies, which offsets cannot be compared with
    frequency_duration = _duration(obj[frequency_field])
    if frequency_duration is not None and offset_duration >= frequency_duration:
        return [
            _error(
                offset_location,
                f'"{offset}" is not smaller than {frequency_field} "{obj[frequency_field]}".',
            )
        ]
    return []


def _check_frequency_with_alignment(
    obj: dict[str, Any], frequency_field: str, offset_field: str, timezone_field: str, location: str
) -> list[MetadataConventionIssue]:
    """Check a frequency and the fields aligning its intervals, the offset and the time zone

    They are only meaningful together with the frequency on the same level, since the frequency
    of a metric falls back to the one of the dataset metadata as a whole.
    """
    issues = _check_frequency(obj, frequency_field, location)
    valid_frequency = len(issues) == 0 and obj.get(frequency_field) is not None
    for field in (offset_field, timezone_field):
        if obj.get(field) is not None and obj.get(frequency_field) is None:
            issues.append(_error(f"{location}.{field}", f"Requires {frequency_field}."))
    issues += _check_timezone(obj, location, timezone_field)
    if obj.get(offset_field) is not None and valid_frequency:
        issues += _check_offset(obj, frequency_field, offset_field, location)
    return issues


_UTC_OFFSET_PATTERN = re.compile(r"^[+-](0[0-9]|1[0-4]):[0-5][0-9]$")


@cache
def _timezone_names() -> frozenset[str]:
    """The IANA time zone names of the tzdata package, independent of the system

    Not zoneinfo.available_timezones, which also lists the files of the system's time zone
    database, e.g. "localtime" on Debian or Ubuntu, which is no time zone name.
    """
    with resources.files("tzdata").joinpath("zones").open(encoding="utf-8") as zones:
        return frozenset(line.strip() for line in zones if line.strip() != "")


def _is_timezone(value: str) -> bool:
    """Whether value is an IANA time zone name or a fixed UTC offset, e.g. "+02:00" """
    return _UTC_OFFSET_PATTERN.match(value) is not None or value in _timezone_names()


def _check_timezone(
    obj: dict[str, Any], location: str, field: str = "default_timezone"
) -> list[MetadataConventionIssue]:
    timezone = obj.get(field)
    if timezone is None or _is_timezone(timezone):
        return []
    return [
        _error(
            f"{location}.{field}",
            f'"{timezone}" is neither an IANA time zone name like "Europe/Berlin" nor a UTC'
            ' offset like "+02:00".',
        )
    ]


def _check_recording(
    metric: dict[str, Any], dataset_metadata: dict[str, Any], location: str
) -> list[MetadataConventionIssue]:
    """Check that the recording information of a metric fits its recording mode"""
    issues = []
    recording_mode = metric.get("recording_mode")
    if (
        metric.get("recording_aggregation_method") is not None
        and recording_mode != RecordingMode.PERIODIC
    ):
        issues.append(
            _error(
                f"{location}.recording_aggregation_method",
                "Only meaningful for recording_mode periodic.",
            )
        )
    if (
        recording_mode == RecordingMode.PERIODIC
        and metric.get("data_frequency") is None
        and dataset_metadata.get("ref_data_frequency") is None
    ):
        issues.append(
            _error(
                f"{location}.recording_mode",
                "periodic requires data_frequency or dataset_metadata.ref_data_frequency, the"
                " interval of the values.",
            )
        )
    if recording_mode != RecordingMode.ON_CHANGE:
        issues += [
            _warning(
                f"{location}.value_dimensions[{vd_index}].deadband",
                "Only meaningful if the recording_mode of the metric is on_change.",
            )
            for vd_index, value_dimension in enumerate(metric["value_dimensions"])
            if value_dimension.get("deadband") is not None
        ]
    return issues


def _known_fields(model: type[BaseModel]) -> set[str]:
    return set(model.model_fields)


# hints for fields placed where the conventions do not expect them
_MISPLACED_FIELD_HINTS: dict[tuple[type[BaseModel], str], str] = {
    (MetricMetadata, "unit"): 'Provide the unit of the value dimension "value" under'
    " value_dimensions instead.",
    (MetricMetadata, "measurement"): 'Provide the measurement of the value dimension "value"'
    " under value_dimensions instead.",
}


def _unknown_field_issues(
    obj: dict[str, Any], model: type[BaseModel], location: str, ignored: set[str] | None = None
) -> list[MetadataConventionIssue]:
    """Warnings for fields not defined by the conventions, which may be misspelled"""
    known = _known_fields(model)
    issues = []
    for field in obj:
        if field in known or (ignored is not None and field in ignored):
            continue
        hint = _MISPLACED_FIELD_HINTS.get((model, field))
        if hint is None:
            snake_case = re.sub(r"(?<!^)(?=[A-Z])", "_", field).lower()
            close_matches = (
                [snake_case]
                if snake_case in known
                else difflib.get_close_matches(field, known, n=1, cutoff=0.8)
            )
            hint = (
                f'Did you mean "{close_matches[0]}"?'
                if len(close_matches) > 0
                else "Additional fields are allowed, but make sure it is not misspelled."
            )
        issues.append(
            _warning(
                f"{location}.{field}" if location != "" else field,
                f'Unknown field "{field}". {hint}',
            )
        )
    return issues


def _dicts(value: Any) -> list[tuple[int, dict[str, Any]]]:
    """The dicts in value with their index, if value is a list"""
    if not isinstance(value, list):
        return []
    return [(index, item) for index, item in enumerate(value) if isinstance(item, dict)]


def _check_unknown_fields(
    attrs: Any, model: type[ConventionModel]
) -> list[MetadataConventionIssue]:
    """Warnings for fields not defined by the conventions

    Also applied to structurally invalid metadata as far as possible, since a misspelled field
    often explains a missing required one.
    """
    if not isinstance(attrs, dict):
        return []
    issues = _unknown_field_issues(attrs, model, "")

    dataset_metadata = attrs.get("dataset_metadata")
    metric_key = None
    if isinstance(dataset_metadata, dict):
        metric_key = dataset_metadata.get("metric_key")
        dataset_metadata_model = model.model_fields["dataset_metadata"].annotation
        assert isinstance(dataset_metadata_model, type)  # for mypy  # noqa: S101
        issues += _unknown_field_issues(
            dataset_metadata, dataset_metadata_model, "dataset_metadata"
        )
        if isinstance(dataset_metadata.get("signal_group"), dict):
            issues += _unknown_field_issues(
                dataset_metadata["signal_group"],
                SignalGroupMetadata,
                "dataset_metadata.signal_group",
            )

    for index, value_dimension in _dicts(attrs.get("value_dimensions_shared")):
        issues += _unknown_field_issues(
            value_dimension, SharedValueDimensionMetadata, f"value_dimensions_shared[{index}]"
        )
    for index, metric in _dicts(attrs.get("metrics")):
        location = f"metrics[{index}]"
        # the field identifying the metric may be any field
        issues += _unknown_field_issues(metric, MetricMetadata, location, ignored={str(metric_key)})
        for vd_index, value_dimension in _dicts(metric.get("value_dimensions")):
            issues += _unknown_field_issues(
                value_dimension, ValueDimensionMetadata, f"{location}.value_dimensions[{vd_index}]"
            )
        for comment_index, comment in _dicts(metric.get("comments")):
            comment_location = f"{location}.comments[{comment_index}]"
            issues += _unknown_field_issues(comment, MetricComment, comment_location)
            for reply_index, reply in _dicts(comment.get("replies")):
                issues += _unknown_field_issues(
                    reply, MetricCommentReply, f"{comment_location}.replies[{reply_index}]"
                )
    return issues


_DEPRECATED_METRIC_FIELDS = {
    name: field.deprecated
    for name, field in MetricMetadata.model_fields.items()
    if field.deprecated is not None
}


def _check_consistency(attrs: dict[str, Any]) -> list[MetadataConventionIssue]:
    """Check the rules of the conventions which the JSON Schema cannot express

    Expects attrs to be valid against the JSON Schema of the data type.
    """
    issues: list[MetadataConventionIssue] = []
    dataset_metadata = attrs["dataset_metadata"]
    metrics = attrs["metrics"]
    metric_key = dataset_metadata["metric_key"]

    metric_ids = []
    for index, metric in enumerate(metrics):
        metric_id = metric.get(metric_key)
        if not isinstance(metric_id, str):
            issues.append(
                _error(
                    f"metrics[{index}]",
                    f'Metric has no string field "{metric_key}", which identifies metrics'
                    " according to dataset_metadata.metric_key.",
                )
            )
        else:
            metric_ids.append(metric_id)
        issues += [
            _warning(f"metrics[{index}].{name}", f"Deprecated. {deprecated}")
            for name, deprecated in _DEPRECATED_METRIC_FIELDS.items()
            if metric.get(name) is not None
        ]
        issues += _check_duplicate_columns(
            metric["value_dimensions"], f"metrics[{index}].value_dimensions"
        )
        issues += _check_frequency_with_alignment(
            metric,
            "data_frequency",
            "data_frequency_offset",
            "data_frequency_timezone",
            f"metrics[{index}]",
        )
        issues += _check_timezone(metric, f"metrics[{index}]")
        issues += _check_recording(metric, dataset_metadata, f"metrics[{index}]")
        for comment_index, comment in enumerate(metric.get("comments") or []):
            issues += _check_interval(
                comment, f"metrics[{index}].comments[{comment_index}]", "start_date", "end_date"
            )
    issues += [
        _error("metrics", f'Metric "{metric_id}" occurs more than once.')
        for metric_id, count in Counter(metric_ids).items()
        if count > 1
    ]
    issues += _check_duplicate_columns(
        attrs.get("value_dimensions_shared") or [], "value_dimensions_shared"
    )

    single_metric = dataset_metadata.get("single_metric")
    if single_metric is not None and len(metrics) > 1:
        issues.append(
            _error(
                "dataset_metadata.single_metric",
                f"Must not be set, since {len(metrics)} metrics are present under metrics.",
            )
        )
    elif single_metric is not None and len(metric_ids) == 1 and single_metric not in metric_ids:
        issues.append(
            _error(
                "dataset_metadata.single_metric",
                f'"{single_metric}" is not the "{metric_key}" of the metric under metrics.',
            )
        )
    elif single_metric is not None and single_metric not in dataset_metadata["queried_metrics"]:
        issues.append(_error("dataset_metadata.single_metric", "Missing in queried_metrics."))

    if dataset_metadata.get("only_invalidate") is True and (
        dataset_metadata.get("invalidate_dataset") is False
    ):
        issues.append(
            _error(
                "dataset_metadata.only_invalidate",
                "Cannot be true if invalidate_dataset is false.",
            )
        )

    if dataset_metadata.get("ref_dataset_discrete") is not True:
        issues += [
            _error(
                f"dataset_metadata.{field}",
                "Required unless dataset_metadata.ref_dataset_discrete is true.",
            )
            for field in REF_INTERVAL_FIELDS
            if dataset_metadata.get(field) is None
        ]
    issues += _check_interval(
        dataset_metadata,
        "dataset_metadata",
        "ref_interval_start_timestamp",
        "ref_interval_end_timestamp",
    )
    issues += _check_interval(
        dataset_metadata,
        "dataset_metadata",
        "invalidation_interval_start",
        "invalidation_interval_end",
    )
    issues += _check_frequency_with_alignment(
        dataset_metadata,
        "ref_data_frequency",
        "ref_data_frequency_offset",
        "ref_data_frequency_timezone",
        "dataset_metadata",
    )
    issues += _check_frequency(dataset_metadata, "default_aggregation_interval", "dataset_metadata")
    issues += _check_timezone(dataset_metadata, "dataset_metadata")
    return issues


_CLOSED_BY_INTERVAL_TYPE: dict[str, Literal["both", "neither", "left", "right"]] = {
    "closed": "both",
    "open": "neither",
    "left_closed": "left",
    "right_open": "left",
    "right_closed": "right",
    "left_open": "right",
}


def _check_data_in_ref_interval(
    dataset_metadata: dict[str, Any], data: pd.Series | pd.DataFrame
) -> list[MetadataConventionIssue]:
    """Warn if the data has timestamps outside of the ref interval"""
    start = dataset_metadata.get("ref_interval_start_timestamp")
    end = dataset_metadata.get("ref_interval_end_timestamp")
    interval_type = dataset_metadata.get("ref_interval_type")
    timestamps = data.index if isinstance(data, pd.Series) else data.get("timestamp")
    if (
        dataset_metadata.get("ref_dataset_discrete") is True
        or start is None
        or end is None
        or interval_type is None
        or pd.Timestamp(start) > pd.Timestamp(end)
        or timestamps is None
        or len(timestamps) == 0
        or not pd.api.types.is_datetime64_any_dtype(timestamps)
    ):
        return []
    ref_interval = pd.Interval(
        pd.Timestamp(start), pd.Timestamp(end), closed=_CLOSED_BY_INTERVAL_TYPE[interval_type]
    )
    # naive timestamps are considered to be UTC
    first, last = (
        timestamp if timestamp.tzinfo is not None else timestamp.tz_localize("UTC")
        for timestamp in (timestamps.min(), timestamps.max())
    )
    if first in ref_interval and last in ref_interval:
        return []
    return [
        _warning(
            "dataset_metadata",
            f"The data has timestamps outside of the {interval_type} ref interval: The first is"
            f" {first.isoformat()}, the last {last.isoformat()}.",
        )
    ]


def _check_metrics_of_data(
    attrs: dict[str, Any], data_type: TimeseriesDataType, data: pd.Series | pd.DataFrame | None
) -> list[MetadataConventionIssue]:
    """Check that the metrics of the data and the queried metrics are described"""
    issues: list[MetadataConventionIssue] = []
    dataset_metadata = attrs["dataset_metadata"]
    # metrics without a string id are reported by _check_consistency
    metric_ids = {
        metric_id
        for metric in attrs["metrics"]
        if isinstance(metric_id := metric.get(dataset_metadata["metric_key"]), str)
    }
    data_metrics: list[str] = []
    if data_type == "MULTITSFRAME" and isinstance(data, pd.DataFrame) and "metric" in data.columns:
        data_metrics = [str(metric) for metric in data["metric"].unique()]
        if len(missing := sorted(set(data_metrics) - metric_ids)) > 0:
            issues.append(
                _error(
                    "metrics",
                    f"Metrics of the metric column missing under metrics: {_listing(missing)}",
                )
            )
        queried_metrics = dataset_metadata["queried_metrics"]
        if len(unqueried := sorted(set(data_metrics) - set(queried_metrics))) > 0:
            issues.append(
                _error(
                    "dataset_metadata.queried_metrics",
                    f"Metrics of the metric column missing in queried_metrics:"
                    f" {_listing(unqueried)}",
                )
            )
    # queried metrics occurring in the data are reported as missing under metrics above
    undescribed_metrics = sorted(
        set(dataset_metadata["queried_metrics"]) - metric_ids - set(data_metrics)
    )
    if len(undescribed_metrics) > 0:
        issues.append(
            _warning(
                "metrics",
                f"Queried metrics without metadata under metrics: {_listing(undescribed_metrics)}",
            )
        )
    return issues


def _check_consistency_with_data_type(
    attrs: dict[str, Any], data_type: TimeseriesDataType, data: pd.Series | pd.DataFrame | None
) -> list[MetadataConventionIssue]:
    """Check the rules specific to the data type and whether the metadata matches the data"""
    metrics = attrs["metrics"]
    issues = _check_metrics_of_data(attrs, data_type, data)
    if data is not None:
        issues += _check_data_in_ref_interval(attrs["dataset_metadata"], data)

    # the value columns of frames are only known from their data
    value_columns: set[str] | None = None
    if data_type == "SERIES":
        value_columns = {"value"}
    elif isinstance(data, pd.DataFrame):
        value_columns = set(data.columns) - (
            {"timestamp", "metric"} if data_type == "MULTITSFRAME" else {"timestamp"}
        )
    if value_columns is None:
        return issues

    for index, metric in enumerate(metrics):
        described_columns = {
            value_dimension["column"] for value_dimension in metric["value_dimensions"]
        }
        if len(undescribed := sorted(value_columns - described_columns)) > 0:
            issues.append(
                _error(
                    f"metrics[{index}].value_dimensions",
                    f"Value columns of the {data_type} without value dimension:"
                    f" {_listing(undescribed)}",
                )
            )

    value_dimension_lists = [
        (f"metrics[{index}].value_dimensions", metric["value_dimensions"])
        for index, metric in enumerate(metrics)
    ] + [("value_dimensions_shared", attrs.get("value_dimensions_shared") or [])]
    for location, value_dimensions in value_dimension_lists:
        for index, value_dimension in enumerate(value_dimensions):
            if value_dimension["column"] not in value_columns:
                issues.append(
                    _warning(
                        f"{location}[{index}].column",
                        f'Column "{value_dimension["column"]}" is not a value column of the'
                        f" {data_type}.",
                    )
                )
    return issues


_SKIP_RULES = "skip_rules_of_metadata_conventions"


def _rule_errors(
    data: Any, model: ConventionModel, data_type: TimeseriesDataType
) -> list[MetadataConventionIssue]:
    """The errors of the rules which JSON Schema cannot express, for valid structure

    The rules are checked on the input if it is in JSON form, otherwise on the model's dump, e.g.
    for input with nested models.
    """

    def errors(attrs: dict[str, Any]) -> list[MetadataConventionIssue]:
        issues = _check_consistency(attrs) + _check_consistency_with_data_type(
            attrs, data_type, None
        )
        return [issue for issue in issues if issue.severity == MetadataIssueSeverity.ERROR]

    if isinstance(data, dict):
        try:
            return errors(data)
        except (AttributeError, KeyError, TypeError):
            pass
    return errors(model.model_dump(mode="json"))


def _metric_rule_errors(
    meta: MetadataReading, metric: MetricMetadata
) -> list[MetadataConventionIssue]:
    """The rule errors concerning a single metric, together with the dataset metadata"""
    attrs = {
        "dataset_metadata": meta.dataset_metadata.model_dump(mode="json"),
        "metrics": [metric.model_dump(mode="json")],
    }
    if meta.value_dimensions_shared is not None:
        attrs["value_dimensions_shared"] = [
            value_dimension.model_dump(mode="json")
            for value_dimension in meta.value_dimensions_shared
        ]
    issues = _check_consistency(attrs) + _check_consistency_with_data_type(
        attrs, meta._data_type, None
    )
    return [issue for issue in issues if issue.severity == MetadataIssueSeverity.ERROR]
