"""Base types and nested models of the metadata conventions

The models of the metric, value dimension and dataset metadata, which the root models in
hdhelpers.metadata.conventions combine. Import them from there: This module only exists so that
hdhelpers.metadata._reading can use them without importing the root models, which build on it.
"""

import datetime
import math
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Any, Literal, NoReturn, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, PydanticCustomError

TimeseriesDataType = Literal["SERIES", "SINGLETSFRAME", "MULTITSFRAME"]


class IntervalType(StrEnum):
    """Which boundaries belong to a time interval

    closed: both, open: none, left_closed / right_open: only the start,
    right_closed / left_open: only the end.
    """

    CLOSED = "closed"
    LEFT_CLOSED = "left_closed"
    RIGHT_CLOSED = "right_closed"
    OPEN = "open"
    LEFT_OPEN = "left_open"
    RIGHT_OPEN = "right_open"


# [0-9] instead of \d, since \d also matches non-ASCII digits in some regex dialects
UTC_TIMESTAMP_PATTERN = (
    r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])"
    r"T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]+)?(Z|\+00:00)$"
)


def _check_point_in_time(timestamp: str) -> str:
    """Reject timestamps of the pattern which are no actual points in time, e.g. February 30"""
    try:
        datetime.datetime.fromisoformat(timestamp)
    except ValueError as e:
        raise ValueError(f"{timestamp!r} is not an actual point in time: {e}.") from e
    return timestamp


def _utc_isoformat(value: Any) -> Any:
    """A datetime with UTC offset 0 as isoformat string, so that producers can pass datetimes"""
    if not isinstance(value, datetime.datetime):
        return value
    if value.utcoffset() is None:
        raise ValueError(f"{value!r} is naive, but needs to be in UTC.")
    if value.utcoffset() != datetime.timedelta(0):
        raise ValueError(f"{value!r} is not in UTC.")
    return value.isoformat()


# The pattern specifies the format in the JSON Schema, which cannot express that the date and
# time must exist. Pydantic's datetime type is not used, since it accepts further formats and
# offsets, so that the check would be more lenient than the published JSON Schema.
UtcTimestamp = Annotated[
    str,
    Field(pattern=UTC_TIMESTAMP_PATTERN, json_schema_extra={"format": "date-time"}),
    AfterValidator(_check_point_in_time),
    # last, so that it runs first and the JSON Schema keeps the pattern
    BeforeValidator(_utc_isoformat),
]


class AggregationMethod(StrEnum):
    """Method for aggregating timeseries values into coarser intervals.

    AVG is an alias of MEAN.
    """

    MEAN = "MEAN"
    AVG = "AVG"
    MEDIAN = "MEDIAN"
    SUM = "SUM"
    MIN = "MIN"
    MAX = "MAX"
    FIRST = "FIRST"
    LAST = "LAST"
    COUNT = "COUNT"


class ValueDataType(StrEnum):
    """Data type of the values of a value dimension"""

    FLOAT = "float"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    STRING = "string"


class RecordingMode(StrEnum):
    """When the values of a timeseries are recorded

    periodic: one value per interval of data_frequency, timestamped with the start of the
    interval. A missing value is a gap.
    on_change: a value is recorded when it changes (by more than the deadband of its value
    dimension) and holds until the next one. Missing timestamps are no gaps, as long as
    data_frequency (the heartbeat) is not exceeded.
    irregular: values at arbitrary points in time.
    """

    PERIODIC = "periodic"
    ON_CHANGE = "on_change"
    IRREGULAR = "irregular"


_FREQUENCY_FORMAT = 'as Pandas date offset alias or timedelta string, e.g. "15min" or "1D"'
_OFFSET_DESCRIPTION = (
    "Offset of the timestamps against the starts of the intervals of {frequency} (see"
    ' {timezone}) as timedelta string, e.g. "4min": not negative and smaller than {frequency}. 0'
    " if missing or null. Requires {frequency}."
)

_TIMEZONE_FORMAT = (
    'as IANA time zone name like "Europe/Berlin" or "UTC" (preferred, since it respects daylight'
    ' saving time) or as fixed UTC offset like "+02:00"'
)

_ALIGNMENT_DESCRIPTION = (
    "Time zone the intervals of {frequency} are aligned to, "
    + _TIMEZONE_FORMAT
    + ". Without it, the intervals start at the multiples of {frequency} since"
    " 1970-01-01T00:00:00Z. With it, for a {frequency} shorter than a day, the intervals restart"
    " at each local midnight: They start at local midnight plus multiples of {frequency}, and the"
    " last interval of a day ends at the next local midnight, so it may be shorter, e.g. on the"
    " day of a daylight saving time change. For a {frequency} of a day or longer, the intervals"
    " follow the calendar of the time zone, e.g. days from local midnight to local midnight. The"
    " offset shifts the intervals in both cases. Requires {frequency}."
)
_TIMEZONE_PURPOSE = (
    " Components evaluating the timeseries in calendar intervals use it, e.g. a report"
    " aggregating days, which start at midnight of this time zone, so the results differ between"
    " time zones. This is not the time zone timestamps are displayed in: That is the plot target"
    " timezone of the execution context, which depends on the viewer, while this time zone belongs"
    " to the data, e.g. the time zone of the plant."
)


def _immutable(self: Any, *_args: Any, **_kwargs: Any) -> NoReturn:
    raise TypeError(f"{type(self).__name__} is immutable")


class FrozenDict(dict[str, Any]):
    """A dict which cannot be changed

    Holds dict values of extra fields of the convention models, since the models are shared
    between pandas objects instead of being copied. Use it as a read-only mapping, not as a dict:
    The builtin frozendict of Python 3.15, which is planned to replace it, is no dict subclass.
    """

    __slots__ = ()
    __setitem__ = __delitem__ = __ior__ = _immutable  # type: ignore[assignment]
    clear = pop = popitem = setdefault = update = _immutable  # type: ignore[assignment]

    def __copy__(self) -> Self:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        return self

    def __reduce__(self) -> tuple[Any, ...]:
        return (FrozenDict, (dict(self),))


def _freeze(value: Any) -> Any:
    """A JSON value with dicts and lists as FrozenDicts and tuples, recursively"""
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("Keys of JSON objects must be strings.")
        return FrozenDict({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(_freeze(item) for item in value)
    if (
        value is None
        or isinstance(value, str | int)
        or (isinstance(value, float) and math.isfinite(value))
    ):
        return value
    raise ValueError(f"{value!r} is not a JSON value.")


_JsonFloat = Annotated[StrictFloat, Field(allow_inf_nan=False)]

# Scalars are validated within pydantic-core. Only dicts and lists need Python for freezing them.
_FrozenValue = Annotated[
    StrictStr
    | StrictInt
    | _JsonFloat
    | StrictBool
    | None
    | Annotated[Any, AfterValidator(_freeze)],
    Field(union_mode="left_to_right"),
]


def optional(default: Any = None, **kwargs: Any) -> Any:
    """Field for an optional value, left out of dumps while it is None or the default"""
    return Field(default, exclude_if=lambda value: value is None or value == default, **kwargs)


def _item_count(min_length: int, max_length: int | None = None) -> BeforeValidator:
    """Check the number of items before validating them

    Pydantic counts the items of a tuple after validating them, so that an invalid item would
    also be reported as missing. The JSON Schema states the counts via json_schema_extra.
    """

    def items(count: int) -> str:
        return f"{count} item" if count == 1 else f"{count} items"

    def check(value: Any) -> Any:
        if isinstance(value, list | tuple):
            if len(value) < min_length:
                raise PydanticCustomError(
                    "too_short", f"Should have at least {items(min_length)}, not {len(value)}"
                )
            if max_length is not None and len(value) > max_length:
                raise PydanticCustomError(
                    "too_long", f"Should have at most {items(max_length)}, not {len(value)}"
                )
            # a tuple, since strict validation after a before validator rejects lists
            return tuple(value)
        return value

    return BeforeValidator(check)


class ConventionModel(BaseModel):
    """Base of the models of the metadata conventions

    The models are immutable, including the values of extra fields, so that pandas objects can
    share them instead of copying them: pandas deep-copies the attrs of an object for (almost)
    every object derived from it. A changed version of a model is a new model, which shares all
    unchanged parts with the original.
    """

    # Validation is lax, so that Python input may contain lists for the tuples. Fields whose type
    # lax validation would coerce (bool, int, float) use the strict types instead, so that the
    # results equal strict validation of JSON input.
    model_config = ConfigDict(extra="allow", frozen=True)
    __pydantic_extra__: dict[str, _FrozenValue]

    def __deepcopy__(self, memo: dict[int, Any] | None = None) -> Self:
        return self

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,  # noqa: ARG002
    ) -> Self:
        """Copy with the given fields replaced, without validating them

        Always shallow, since the model is immutable. A deep copy would apply the update to the
        original, since __deepcopy__ returns the original.
        """
        return super().model_copy(update=update, deep=False)

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        json_schema = handler(core_schema)
        # Any JSON value is allowed in extra fields, as without the typed __pydantic_extra__
        handler.resolve_ref_schema(json_schema)["additionalProperties"] = True
        return json_schema


class SharedValueDimensionMetadata(ConventionModel):
    """Default metadata for a value column shared across metrics.

    Matched by column name ("value" for a SERIES) and used when the corresponding field
    is missing from metric-specific metadata.
    """

    column: str = Field(
        ...,
        description="The actual column name in the MULTITSFRAME or SINGLETSFRAME, connecting the"
        ' value dimension to its column. "value" for a SERIES.',
    )
    name: str | None = optional(
        description='Name of the value dimension, e.g. "temperature". May equal column.'
    )
    display_name: str | None = optional(
        description="A shorter name for labels, captions or plot titles. Falls back to name.",
    )
    short_display_name: str | None = optional(
        description="A short name for legends in plots. Falls back to display_name."
    )
    description: str | None = optional(
        description="A description. Should be considered empty if missing."
    )
    unit: str | None = optional(
        description='Unit of the values, e.g. "°C" or "m/s", "" for dimensionless quantities',
    )
    measurement: str | None = optional(description='The measured quantity, e.g. "temperature"')
    value_data_type: ValueDataType | None = optional(description="Data type of the values")
    deadband: StrictFloat | None = optional(
        ge=0,
        allow_inf_nan=False,
        description="For a metric with recording_mode on_change: the change of the values, in"
        " their unit, which has to be exceeded for a value to be recorded. 0 records every"
        " change.",
    )
    decimals: StrictInt | None = optional(
        ge=0,
        description="Number of decimal places numeric values should be displayed with, in their"
        " unit, e.g. 2 for 12.35. Only affects how values are displayed, e.g. in tables, tooltips"
        " or reports; the values themselves are not rounded. Up to the consumer if missing or"
        " null.",
    )


class ValueDimensionMetadata(SharedValueDimensionMetadata):
    """Metadata for one metric's value column, such as its unit and measured quantity.

    Each metric describes its value columns; a SERIES uses "value". Non-null fields take
    precedence over shared metadata for the same column. Unit and measurement are required
    fields, but may be null if unknown.
    """

    unit: str | None = Field(
        ...,
        description='Unit of the values, e.g. "°C" or "m/s". "" for dimensionless quantities, null'
        " if unknown.",
    )
    measurement: str | None = Field(
        ..., description='The measured quantity, e.g. "temperature". Null if unknown.'
    )


class InheritedMetricMetadata(ConventionModel):
    """Properties supplied by a source system for a metric and its parent assets.

    Stores already-resolved values, e.g. a plant's latitude; the source system resolves the
    hierarchy. The properties describe the metric's context, not the metric itself: its unit or
    names belong in the metric or value-dimension metadata. Labels may coincide with
    convention-defined fields such as name, id and unit, e.g. a property "name" of a plant.
    Consumers read the properties by label, separately from the metric's own fields.

    Use JSON types matching each value's meaning: numbers, booleans and UTC ISO timestamp
    strings for points in time. For example, hetida platform supplies properties by label,
    using a signal's own value or that of the nearest parent asset providing one.
    """


class MetricCommentReply(ConventionModel):
    """A reply to a comment attached to a metric"""

    id: str | None = optional(description="Id of the reply, e.g. a UUID")
    created_at: UtcTimestamp | None = optional(description="When the reply was created")
    edited_at: UtcTimestamp | None = optional(
        description="When the reply was last edited. Null or missing if never edited."
    )
    content: str | None = optional(description="Free text of the reply")
    username: str | None = optional(description="Username of the author of the reply")


class MetricComment(ConventionModel):
    """A comment attached to a metric, describing a time range of its timeseries data

    E.g. the hetida platform provides the comments on a signal whose time range overlaps the
    queried interval and which existed at query time, newest first.

    Start and end of the time range must be provided together. They are equal for a comment on a
    single point in time.
    """

    id: str | None = optional(description="Id of the comment, e.g. a UUID")
    start_date: UtcTimestamp | None = optional(
        description="Start of the time range the comment refers to"
    )
    end_date: UtcTimestamp | None = optional(
        description="End of the time range the comment refers to"
    )
    created_at: UtcTimestamp | None = optional(description="When the comment was created")
    edited_at: UtcTimestamp | None = optional(
        description="When the comment was last edited. Null or missing if never edited."
    )
    content: str | None = optional(description="Free text of the comment")
    username: str | None = optional(description="Username of the author of the comment")
    tags: tuple[str, ...] | None = optional(description="Free text tags classifying the comment")
    replies: tuple[MetricCommentReply, ...] | None = optional(
        description="Replies to the comment, oldest first"
    )


class MetricMetadata(ConventionModel):
    """Metadata of a metric, i.e. of a single, possibly multidimensional timeseries

    A metric is identified by its field named by dataset_metadata.metric_key, whose values occur
    in the metric column of a MULTITSFRAME. Every metric must have this field as a string,
    unique among the metrics.
    """

    id: str = Field(
        ...,
        description="Id of the metric, also if another field identifies the metric in the data"
        " via dataset_metadata.metric_key. E.g. the hetida platform provides the signal id here.",
    )
    name: str = Field(..., description="Long name of the metric")
    display_name: str | None = optional(
        description="A shorter name for labels, captions or plot titles"
    )
    short_display_name: str | None = optional(description="A short name for legends in plots")
    description: str | None = optional(description="A one sentence description")
    external_id: str | None = optional(
        description="Unique id / key in external source systems. Often used to identify the"
        " metric in the metric column, i.e. as metric_key.",
    )
    signal_id: str | None = optional(description="Actual platform signal id")
    channel_id: str | None = optional(
        description="Actual platform channel id. Deprecated, since the platform calls channels"
        " signals now.",
        deprecated='Use "signal_id" instead.',
    )
    value_dimensions: Annotated[tuple[ValueDimensionMetadata, ...], _item_count(1)] = Field(
        ...,
        json_schema_extra={"minItems": 1},
        description="Metadata of the value dimensions of this metric: an entry for each value"
        ' column of the data, i.e. exactly the value dimension "value" for a SERIES. Each column'
        " may occur at most once.",
    )
    default_aggregation_method: AggregationMethod | None = optional(
        description="How the timeseries should be aggregated by default, e.g. when components"
        " plot or report it in coarser intervals. If missing or null: LAST if the value_data_type"
        ' of the value dimension "value" is boolean or string, otherwise MEAN. AVG is an alias'
        " of MEAN. E.g. the hetida platform provides the method it aggregates the signal with when"
        " bucketing it, for a signal group member the one configured for the member.",
    )
    default_timezone: str | None = optional(
        description="Time zone the timeseries should be evaluated in by default, "
        + _TIMEZONE_FORMAT
        + "."
        + _TIMEZONE_PURPOSE
        + " Falls back to dataset_metadata.default_timezone.",
    )
    path: tuple[str, ...] | None = optional(
        description="Location of the metric in the hierarchy of its source system: the names of"
        " the levels from the top down to the object the metric belongs to, without the metric"
        ' itself, e.g. ["Plant A", "Pickling Unit", "Influx"]. Corresponds to the breadcrumb'
        " path of the sources of generic REST adapters.",
    )
    origin: str | None = optional(
        description="Where the values come from, as free text of the source system, e.g."
        ' "OPC_UA", "MQTT" or "FORM" for values entered manually.',
    )
    recording_mode: RecordingMode | None = optional(
        description="When the values are recorded. Unknown if missing or null. periodic requires"
        " data_frequency (or dataset_metadata.ref_data_frequency).",
    )
    data_frequency: str | None = optional(
        description="Interval in which values of the metric are recorded "
        + _FREQUENCY_FORMAT
        + ": For recording_mode periodic the interval between subsequent values, for on_change"
        " the interval after which the value is recorded again at the latest, also without a"
        " change (heartbeat). Together with data_frequency_offset and data_frequency_timezone it"
        " takes precedence over ref_data_frequency, ref_data_frequency_offset and"
        " ref_data_frequency_timezone of the dataset metadata for this metric.",
    )
    data_frequency_offset: str | None = optional(
        description=_OFFSET_DESCRIPTION.format(
            frequency="data_frequency", timezone="data_frequency_timezone"
        ),
    )
    data_frequency_timezone: str | None = optional(
        description=_ALIGNMENT_DESCRIPTION.format(frequency="data_frequency")
    )
    recording_aggregation_method: AggregationMethod | None = optional(
        description="Only for recording_mode periodic: how each value aggregates the values of"
        " the interval [timestamp, timestamp + data_frequency), e.g. MEAN for an average or MAX"
        " for a maximum. Null or missing if the values are samples, e.g. the value holding at"
        " the timestamp.",
    )
    inherited: InheritedMetricMetadata | None = optional()
    comments: tuple[MetricComment, ...] | None = optional(
        description="Comments attached to the metric, describing situations in its timeseries data",
    )


class SignalGroupMetadata(ConventionModel):
    """A group of signals a dataset was read from

    E.g. the hetida platform provides the signal group a MULTITSFRAME was read from.
    """

    id: str | None = optional(description="Id of the signal group")
    name: str | None = optional(description="Name of the signal group")
    description: str | None = optional(description="Description of the signal group")


REF_INTERVAL_FIELDS = (
    "ref_interval_start_timestamp",
    "ref_interval_end_timestamp",
    "ref_interval_type",
)

# JSON Schema of the rule that the ref interval is required unless ref_dataset_discrete is true
_REF_INTERVAL_REQUIRED_SCHEMA: dict[str, Any] = {
    "if": {
        "properties": {"ref_dataset_discrete": {"const": True}},
        "required": ["ref_dataset_discrete"],
    },
    "else": {
        "required": list(REF_INTERVAL_FIELDS),
        "properties": {field: {"type": "string"} for field in REF_INTERVAL_FIELDS},
    },
}


class _DatasetMetadataBase(ConventionModel):
    model_config = ConfigDict(json_schema_extra=_REF_INTERVAL_REQUIRED_SCHEMA)

    metric_key: str = Field(
        ...,
        description="Which field of the metric objects under metrics identifies a metric, i.e."
        ' occurs in the metric column of a MULTITSFRAME, e.g. "id" or "external_id".',
    )
    queried_metrics: tuple[str, ...] = Field(
        ...,
        description="The requested metrics. Since not all queried metrics may have data in the"
        " queried interval, a metric may be missing in the data.",
    )
    signal_group: SignalGroupMetadata | None = optional()
    ref_dataset_discrete: StrictBool | None = optional(
        False,
        description="Whether the ref dataset should be considered as discrete, i.e. isolated"
        " datapoints instead of an interval. If true, the ref interval is not required.",
    )
    ref_interval_start_timestamp: UtcTimestamp | None = optional(
        description="Start of the queried time interval (ref interval) as ISO 8601 timestamp"
        " in UTC. Required unless ref_dataset_discrete is true.",
    )
    ref_interval_end_timestamp: UtcTimestamp | None = optional(
        description="End of the queried time interval (ref interval) as ISO 8601 timestamp in"
        " UTC. Required unless ref_dataset_discrete is true.",
    )
    ref_interval_type: IntervalType | None = optional(
        description="Type of the ref interval. Required unless ref_dataset_discrete is true.",
    )
    ref_data_frequency: str | None = optional(
        description="Frequency of the timeseries "
        + _FREQUENCY_FORMAT
        + ": the data_frequency of all metrics without their own, with the same meaning as"
        " there. Together with ref_data_frequency_offset and ref_data_frequency_timezone.",
    )
    ref_data_frequency_offset: str | None = optional(
        description=_OFFSET_DESCRIPTION.format(
            frequency="ref_data_frequency", timezone="ref_data_frequency_timezone"
        )
        + " Applies to all metrics without their own data_frequency.",
    )
    ref_data_frequency_timezone: str | None = optional(
        description=_ALIGNMENT_DESCRIPTION.format(frequency="ref_data_frequency")
        + " Applies to all metrics without their own data_frequency.",
    )
    query_timestamp: UtcTimestamp | None = optional(
        description="The point in time whose state of the data was delivered, as ISO 8601"
        " timestamp in UTC: Data stored, changed or invalidated later is not included. A source"
        " supporting it delivers the same data again when queried for this point in time, e.g."
        " for reproducing an execution.",
    )
    default_aggregation_interval: str | None = optional(
        description="Interval to aggregate the timeseries to by default, e.g. when components"
        " plot or report them, "
        + _FREQUENCY_FORMAT
        + ". The metrics are aggregated with their default_aggregation_method. E.g. a hetida"
        " platform signal group is configured with such an interval.",
    )
    default_timezone: str | None = optional(
        description="Time zone the timeseries should be evaluated in by default, "
        + _TIMEZONE_FORMAT
        + "."
        + _TIMEZONE_PURPOSE
        + " Applies to all metrics without their own default_timezone.",
    )
    invalidation_interval_start: UtcTimestamp | None = optional(
        description="Start of an invalidation interval separate from the ref interval, as ISO"
        " 8601 timestamp in UTC",
    )
    invalidation_interval_end: UtcTimestamp | None = optional(
        description="End of an invalidation interval separate from the ref interval, as ISO"
        " 8601 timestamp in UTC",
    )
    invalidation_interval_type: IntervalType | None = optional(
        IntervalType.CLOSED, description="Type of the invalidation interval"
    )
    invalidate_dataset: StrictBool | None = optional(
        description="Whether existing data should be invalidated: in the invalidation interval if"
        " specified, otherwise in the ref interval. If neither is specified, a closed ref interval"
        " from the first to the last datapoint is inferred. Without datapoints no invalidation can"
        " occur then. What null means is up to the adapter.",
    )
    delete_invalidated: StrictBool | None = optional(
        description="Whether data to be invalidated should be deleted instead. What null means is"
        " up to the adapter. Adapters do not need to support deletion.",
    )
    invalidation_timestamp: UtcTimestamp | None = optional(
        description="Invalidation timestamp for all invalidated datapoints. If null, the"
        " execution_timestamp query parameter sent to generic REST adapters or, if that is not"
        " present either, the current time should be used.",
    )
    only_invalidate: StrictBool | None = optional(
        False,
        description="If true, existing data should only be invalidated and the new data should"
        " not be stored. Cannot be true if invalidate_dataset is false.",
    )
    new_data_invalidation_date: UtcTimestamp | None = optional(
        description="An invalidation date to be stored together with all new datapoints, i.e."
        " invalidating them in advance. Ignored if null.",
    )


class SingleMetricDatasetMetadata(_DatasetMetadataBase):
    """Metadata associated with a SERIES or SINGLETSFRAME as a whole

    E.g. the queried time interval or how existing data should be handled when the dataset is
    sent to an adapter. The fields concerning invalidation and deletion are only relevant for
    adapters actually supporting these operations, like the built-in SQL adapter. Other adapters
    may ignore them.

    Start and end of an interval must be provided together.
    """

    single_metric: str = Field(
        ..., description="The metric_key field value of the single metric under metrics."
    )


class MultiTSFrameDatasetMetadata(_DatasetMetadataBase):
    """Metadata associated with a MULTITSFRAME as a whole

    E.g. the queried time interval or how existing data should be handled when the dataset is
    sent to an adapter. The fields concerning invalidation and deletion are only relevant for
    adapters actually supporting these operations, like the built-in SQL adapter. Other adapters
    may ignore them.

    Start and end of an interval must be provided together.
    """

    single_metric: str | None = optional(
        description="If the MULTITSFRAME holds a single metric: its metric_key field value. Must"
        " not be set if more than one metric is present.",
    )
