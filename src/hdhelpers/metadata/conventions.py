"""Metadata conventions for timeseries data

The models in this module specify the hetida designer metadata conventions for the metadata
(attrs) of SERIES, SINGLETSFRAME and MULTITSFRAME objects, one model per data type. See the user
guide page on attached metadata for an introduction.

Raw metadata is stored as convention fields in pandas attrs. A parsed model can be attached
under attrs["hd_metadata"]; read_metadata accepts both forms. Adapters exchange the raw form,
e.g. in the Data-Attributes header of generic REST adapter timeseries endpoints or the
__metadata__ field of the direct provisioning adapter's wrapped format. Use attrs_to_json
to convert attached models back to raw fields for export.

The conventions are strict: Metadata adhering to them provides the required fields, possibly as
null if the information is unknown, e.g. the unit of a value dimension. Consumers like components
should nevertheless cope with missing metadata, since validation of metadata received from
adapters is optional.

The models document the request body of the hetida designer backend endpoint for checking
metadata. Hence they occur as JSON Schemas in the openapi.json of the backend, so that third party
projects, e.g. adapters providing or receiving such metadata, can validate against them.
Their docstrings and field descriptions become the descriptions of these schemas, so they are
written for JSON users: null, true and false instead of their Python counterparts and no Python
names, e.g. of functions or parameters.
Additional fields are allowed at every level. The models are immutable, see ConventionModel.
Metadata timestamps are UTC ISO strings with an explicit Z or +00:00 offset.

check_metadata_conventions additionally checks the rules which JSON Schema cannot express,
optionally against the actual data.
"""

import json
from collections.abc import Iterable, Mapping
from typing import Annotated, Any, ClassVar, Self

import pandas as pd
from pydantic import (
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    ValidationError,
    ValidationInfo,
    model_validator,
)

from hdhelpers.metadata._checks import (
    _SKIP_RULES,
    MetadataConventionError,
    MetadataConventionIssue,
    MetadataIssueSeverity,  # noqa: F401 (part of this module's interface)
    _check_consistency,
    _check_consistency_with_data_type,
    _check_unknown_fields,
    _error,
    _location,
    _metric_rule_errors,
    _rule_errors,
)
from hdhelpers.metadata._models import (
    REF_INTERVAL_FIELDS,  # noqa: F401 (part of this module's interface)
    UTC_TIMESTAMP_PATTERN,
    AggregationMethod,  # noqa: F401 (part of this module's interface)
    ConventionModel,
    FrozenDict,  # noqa: F401 (part of this module's interface)
    InheritedMetricMetadata,  # noqa: F401 (part of this module's interface)
    IntervalType,  # noqa: F401 (part of this module's interface)
    MetricComment,  # noqa: F401 (part of this module's interface)
    MetricCommentReply,  # noqa: F401 (part of this module's interface)
    MetricMetadata,
    MultiTSFrameDatasetMetadata,
    RecordingMode,  # noqa: F401 (part of this module's interface)
    SharedValueDimensionMetadata,
    SignalGroupMetadata,  # noqa: F401 (part of this module's interface)
    SingleMetricDatasetMetadata,
    TimeseriesDataType,
    UtcTimestamp,  # noqa: F401 (part of this module's interface)
    ValueDataType,  # noqa: F401 (part of this module's interface)
    ValueDimensionMetadata,  # noqa: F401 (part of this module's interface)
    _DatasetMetadataBase,  # noqa: F401 (part of this module's interface)
    _item_count,
    optional,
)
from hdhelpers.metadata._reading import MetadataReading, id_of


class _TimeseriesMetadataBase(MetadataReading, ConventionModel):
    """Base of the root models, the metadata of a SERIES, SINGLETSFRAME or MULTITSFRAME

    The methods of MetadataReading look up information with the fallbacks of the conventions.
    The with_* methods return changed versions, which share all unchanged parts with this one.
    """

    _data_type: ClassVar[TimeseriesDataType]

    value_dimensions_shared: tuple[SharedValueDimensionMetadata, ...] | None = optional(
        description="Metadata of value dimensions that have the same meaning for all metrics."
        " Consumers use it as fallback, but it does not replace the value dimensions of the"
        " metrics. Each column may occur at most once.",
    )

    @model_validator(mode="wrap")
    @classmethod
    def _conforms(
        cls, data: Any, handler: ModelWrapValidatorHandler[Self], info: ValidationInfo
    ) -> Self:
        """Reject metadata violating the rules of the conventions which JSON Schema cannot express

        check_metadata_conventions reports these errors itself, at their exact locations.
        """
        model = handler(data)
        if (info.context or {}).get(_SKIP_RULES) is True:
            return model
        errors = _rule_errors(data, model, cls._data_type)
        if len(errors) > 0:
            raise MetadataConventionError(errors)
        return model

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        copied = super().model_copy(update=update, deep=deep)
        copied.__dict__.pop("_metrics_by_id", None)  # the metrics may differ
        return copied

    def _converted[T: "_TimeseriesMetadataBase"](self, model: type[T], **fields: Any) -> T:
        """The metadata as model with the given fields, keeping the extra fields"""
        return model.model_validate(self.__pydantic_extra__ | fields)

    def with_metric(self, metric_id: str | None = None, /, **changes: Any) -> Self:
        """A version with fields of a metric changed, the other metrics are shared

        The changed metric is validated, including the rules of the conventions which concern it.
        """
        old = self.metric(metric_id)
        new = type(old).model_validate(old.model_dump() | changes)
        errors = _metric_rule_errors(self, new)
        new_id = id_of(new, self.dataset_metadata.metric_key)
        if new_id != id_of(old, self.dataset_metadata.metric_key) and new_id in self.metric_ids():
            errors.append(_error("metrics", f'Metric "{new_id}" occurs more than once.'))
        if len(errors) > 0:
            raise MetadataConventionError(errors)
        return self.model_copy(
            update={"metrics": tuple(new if metric is old else metric for metric in self.metrics)}
        )

    def with_value_dimension(
        self, metric_id: str | None = None, column: str = "value", /, **changes: Any
    ) -> Self:
        """A version with fields of a value dimension of a metric changed, see with_metric"""
        metric = self.metric(metric_id)
        if column not in {value_dimension.column for value_dimension in metric.value_dimensions}:
            raise KeyError(column)
        return self.with_metric(
            metric_id,
            value_dimensions=tuple(
                value_dimension.model_dump() | changes
                if value_dimension.column == column
                else value_dimension
                for value_dimension in metric.value_dimensions
            ),
        )

    def with_dataset_metadata(self, **changes: Any) -> Self:
        """A version with fields of the dataset metadata changed, the metrics are shared

        Validated including all rules of the conventions, since the dataset metadata concerns
        all metrics.
        """
        old = self.dataset_metadata
        changed = self.model_copy(
            update={"dataset_metadata": type(old).model_validate(old.model_dump() | changes)}
        )
        errors = _rule_errors(None, changed, self._data_type)
        if len(errors) > 0:
            raise MetadataConventionError(errors)
        return changed


def _value_dimension(column: str, unit: str | None, measurement: str | None) -> dict[str, Any]:
    return {"column": column, "unit": unit, "measurement": measurement}


SERIES_METADATA_EXAMPLE: dict[str, Any] = {
    "dataset_metadata": {
        "metric_key": "id",
        "single_metric": "7ab8c419-8745-4714-b588-57c0c772cc95",
        "queried_metrics": ["7ab8c419-8745-4714-b588-57c0c772cc95"],
        "ref_interval_start_timestamp": "2026-01-01T00:00:00+00:00",
        "ref_interval_end_timestamp": "2026-01-02T00:00:00+00:00",
        "ref_interval_type": "right_open",
        "query_timestamp": "2026-01-02T00:05:00+00:00",
    },
    "metrics": [
        {
            "id": "7ab8c419-8745-4714-b588-57c0c772cc95",
            "name": "Water level north",
            "value_dimensions": [_value_dimension("value", "m", "level") | {"decimals": 2}],
            "default_aggregation_method": "MEAN",
            "default_timezone": "Europe/Berlin",
            "path": ["Waterworks North", "Gauge North"],
            "origin": "OPC_UA",
            "recording_mode": "periodic",
            "data_frequency": "15min",
            "recording_aggregation_method": "MEAN",
        }
    ],
}

SINGLETSFRAME_METADATA_EXAMPLE: dict[str, Any] = {
    "dataset_metadata": {
        "metric_key": "external_id",
        "single_metric": "abc.temp",
        "queried_metrics": ["abc.temp"],
        "ref_interval_start_timestamp": "2026-01-01T00:00:00+00:00",
        "ref_interval_end_timestamp": "2026-01-02T00:00:00+00:00",
        "ref_interval_type": "closed",
    },
    "metrics": [
        {
            "id": "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
            "external_id": "abc.temp",
            "name": "ABC temperature",
            "value_dimensions": [
                _value_dimension("value", "°C", "temperature"),
                _value_dimension("state", None, None) | {"name": "measurement state"},
            ],
        }
    ],
}

MULTITSFRAME_METADATA_EXAMPLE: dict[str, Any] = {
    "dataset_metadata": {
        "metric_key": "external_id",
        "queried_metrics": ["plant_a.pressure", "plant_a.temperature"],
        "ref_interval_start_timestamp": "2026-01-01T00:00:00+00:00",
        "ref_interval_end_timestamp": "2026-01-02T00:00:00+00:00",
        "ref_interval_type": "closed",
        "default_aggregation_interval": "1h",
        "default_timezone": "Europe/Berlin",
    },
    "metrics": [
        {
            "id": "c5a8e2f1-0b3d-4e6a-9f7c-1d2e3f4a5b6c",
            "external_id": "plant_a.pressure",
            "name": "Plant A pressure",
            "value_dimensions": [_value_dimension("value", "bar", "pressure")],
        },
        {
            "id": "8d7c6b5a-4f3e-4d2c-8b1a-0f9e8d7c6b5a",
            "external_id": "plant_a.temperature",
            "name": "Plant A temperature",
            "value_dimensions": [
                _value_dimension("value", "°C", "temperature") | {"deadband": 0.5, "decimals": 1}
            ],
            "default_aggregation_method": "MAX",
            "recording_mode": "on_change",
            "data_frequency": "1h",
        },
    ],
}

_SINGLE_METRIC_DESCRIPTION = (
    "Metadata of the single metric: exactly one metric, which has the field named by"
    " dataset_metadata.metric_key with the value of dataset_metadata.single_metric."
)


# the metric id field set when a metric gets another id, if the metric key field is taken
_METRIC_NAME_FIELD = "metric"


def _renamed[T: SharedValueDimensionMetadata](
    value_dimensions: tuple[T, ...] | None, column: str, new_column: str
) -> tuple[T, ...] | None:
    """Only the value dimensions of column, renamed to new_column, None if there are none"""
    renamed = tuple(
        value_dimension.model_copy(update={"column": new_column})
        for value_dimension in value_dimensions or ()
        if value_dimension.column == column
    )
    return renamed if len(renamed) > 0 else None


def _with_value_column(metric: MetricMetadata, column: str, new_column: str) -> MetricMetadata:
    """The metric with only the value dimension of column, renamed to new_column"""
    return metric.model_copy(
        update={"value_dimensions": _renamed(metric.value_dimensions, column, new_column) or ()}
    )


class SeriesMetadata(_TimeseriesMetadataBase):
    """Metadata of a SERIES: one metric with a single "value" dimension.

    Exchanged with adapters, e.g. in the Data-Attributes header of generic REST adapter endpoints
    or the __metadata__ field of the direct provisioning adapter's wrapped format.
    """

    model_config = ConfigDict(json_schema_extra={"examples": [SERIES_METADATA_EXAMPLE]})

    _data_type: ClassVar[TimeseriesDataType] = "SERIES"

    dataset_metadata: SingleMetricDatasetMetadata
    metrics: Annotated[tuple[MetricMetadata, ...], _item_count(1, 1)] = Field(
        ...,
        json_schema_extra={"minItems": 1, "maxItems": 1},
        description=_SINGLE_METRIC_DESCRIPTION,
    )

    def as_singletsframe(self, column: str = "value") -> "SingleTSFrameMetadata":
        """The metadata of the SINGLETSFRAME with the values of the SERIES in column

        Renames the value dimension "value" of the metric and the shared one to column.
        """
        return self._converted(
            SingleTSFrameMetadata,
            dataset_metadata=self.dataset_metadata,
            metrics=(_with_value_column(self.metric(), "value", column),),
            value_dimensions_shared=_renamed(self.value_dimensions_shared, "value", column),
        )


class SingleTSFrameMetadata(_TimeseriesMetadataBase):
    """Metadata of a SINGLETSFRAME: one metric with one or more value columns.

    Exchanged with adapters, e.g. in the Data-Attributes header of generic REST adapter endpoints
    or the __metadata__ field of the direct provisioning adapter's wrapped format.
    """

    model_config = ConfigDict(json_schema_extra={"examples": [SINGLETSFRAME_METADATA_EXAMPLE]})

    _data_type: ClassVar[TimeseriesDataType] = "SINGLETSFRAME"

    dataset_metadata: SingleMetricDatasetMetadata
    metrics: Annotated[tuple[MetricMetadata, ...], _item_count(1, 1)] = Field(
        ...,
        json_schema_extra={"minItems": 1, "maxItems": 1},
        description=_SINGLE_METRIC_DESCRIPTION,
    )

    def as_series(self, column: str = "value") -> SeriesMetadata:
        """The metadata of the SERIES with the values of column

        Keeps only the value dimensions of column, renamed to "value". KeyError if the metric
        has no value dimension of column.
        """
        if column not in {vd.column for vd in self.metric().value_dimensions}:
            raise KeyError(column)
        return self._converted(
            SeriesMetadata,
            dataset_metadata=self.dataset_metadata,
            metrics=(_with_value_column(self.metric(), column, "value"),),
            value_dimensions_shared=_renamed(self.value_dimensions_shared, column, "value"),
        )

    def as_multitsframe(self, metric_id: str | None = None) -> "MultiTSFrameMetadata":
        """The metadata of the MULTITSFRAME of the single metric, named metric_id if given

        If metric_id differs from the id of the metric, it becomes its id: in the field named by
        the metric key if the metric does not have it, otherwise in the field "metric", which
        then becomes the metric key.
        """
        metric = self.metric()
        dataset_metadata = self.dataset_metadata.model_dump()
        if metric_id is not None and metric_id != self.metric_ids()[0]:
            metric_key = dataset_metadata["metric_key"]
            if id_of(metric, metric_key) is not None:
                metric_key = dataset_metadata["metric_key"] = _METRIC_NAME_FIELD
            metric = type(metric).model_validate(metric.model_dump() | {metric_key: metric_id})
        metric_id = id_of(metric, dataset_metadata["metric_key"])
        return self._converted(
            MultiTSFrameMetadata,
            dataset_metadata=dataset_metadata
            | {"single_metric": metric_id, "queried_metrics": [metric_id]},
            metrics=(metric,),
            value_dimensions_shared=self.value_dimensions_shared,
        )


class MultiTSFrameMetadata(_TimeseriesMetadataBase):
    """Metadata of a MULTITSFRAME: multiple metrics identified by a metric column.

    Each metric can have several value dimensions; a MULTITSFRAME may also hold one metric.
    Exchanged with adapters, e.g. in the Data-Attributes header of generic REST adapter endpoints
    or the __metadata__ field of the direct provisioning adapter's wrapped format.
    """

    model_config = ConfigDict(json_schema_extra={"examples": [MULTITSFRAME_METADATA_EXAMPLE]})

    _data_type: ClassVar[TimeseriesDataType] = "MULTITSFRAME"

    dataset_metadata: MultiTSFrameDatasetMetadata
    metrics: tuple[MetricMetadata, ...] = Field(
        ...,
        description="Metadata of the metrics: one for each metric in the data. Each metric must"
        " have the field named by dataset_metadata.metric_key as a string, unique among the"
        " metrics.",
    )

    def narrowed_to(self, metric_id: str) -> SingleTSFrameMetadata:
        """The metadata of the SINGLETSFRAME of one metric, KeyError if it has no metadata

        The metric is shared, not copied. It becomes the single and only queried metric.
        """
        return self._converted(
            SingleTSFrameMetadata,
            dataset_metadata=self.dataset_metadata.model_dump()
            | {"single_metric": metric_id, "queried_metrics": [metric_id]},
            metrics=(self.metric(metric_id),),
            value_dimensions_shared=self.value_dimensions_shared,
        )

    def restricted_to(self, metric_ids: Iterable[str]) -> Self:
        """The metadata of the given metrics only, e.g. for a MULTITSFRAME filtered by metrics

        The kept metrics are shared, not copied, and keep their order. queried_metrics keeps the
        given ones among the queried metrics. single_metric is removed unless it is given. Ids
        without metadata are ignored for the metrics, but kept in queried_metrics if queried.
        """
        kept = set(metric_ids)
        changes: dict[str, Any] = {
            "queried_metrics": [
                metric_id
                for metric_id in self.dataset_metadata.queried_metrics
                if metric_id in kept
            ]
        }
        single_metric = self.dataset_metadata.single_metric
        if single_metric is not None and single_metric not in kept:
            changes["single_metric"] = None
        return self.model_copy(
            update={
                "metrics": tuple(
                    metric for metric_id, metric in self._metrics_by_id.items() if metric_id in kept
                )
            }
        ).with_dataset_metadata(**changes)


METADATA_MODELS: dict[str, type[_TimeseriesMetadataBase]] = {
    "SERIES": SeriesMetadata,
    "SINGLETSFRAME": SingleTSFrameMetadata,
    "MULTITSFRAME": MultiTSFrameMetadata,
}


def check_metadata_conventions(
    obj: pd.Series | pd.DataFrame | Mapping[str, Any],
    data_type: TimeseriesDataType | None = None,
) -> list[MetadataConventionIssue]:
    """Report metadata errors and warnings, optionally checking against pandas data.

    For pandas inputs, also check metric IDs, value columns and time bounds. An empty list
    means no issues; warnings alone do not make metadata invalid.

    Args:
        obj: Series/DataFrame to check, or a mapping containing metadata.
        data_type:
            Convention to check; required for mappings. None infers it from pandas input;
            see :ref:`metadata-type-selection`.

    Returns:
        list[MetadataConventionIssue]:
            Issues with severity, location and message. Invalid metadata is reported as
            issues.

    Raises:
        ValueError: A metadata mapping is provided without data_type.

    Code example:

    Using :ref:`metadata-example-data`, validate the data and its metadata together, or pass
    plain metadata with an explicit data type. Issues describe the severity, location and cause:

    .. doctest:: metadata.check_metadata_conventions

        >>> md.check_metadata_conventions(series)
        []
        >>> md.check_metadata_conventions(series.attrs, "SERIES")
        []
        >>> invalid = series.copy()
        >>> invalid.attrs["metrics"][0]["default_timezone"] = "Mars/Base"
        >>> issues = md.check_metadata_conventions(invalid)
        >>> [(issue.severity.value, issue.location) for issue in issues]
        [('error', 'metrics[0].default_timezone')]
        >>> print(issues[0].message)  # doctest: +ELLIPSIS
        "Mars/Base" is neither an IANA time zone name like "Europe/Berlin" nor a UTC offset...
    """
    # imported here, since hdhelpers.metadata.attached imports this module
    from hdhelpers.metadata.attached import attrs_to_json  # noqa: PLC0415

    data = obj if isinstance(obj, pd.Series | pd.DataFrame) else None
    attrs = data.attrs if data is not None else obj
    if isinstance(attrs, Mapping):
        # attached metadata in its JSON form
        attrs = attrs_to_json(attrs)
    if data_type is None and isinstance(data, pd.Series):
        data_type = "SERIES"
    elif data_type is None and isinstance(data, pd.DataFrame):
        data_type = "MULTITSFRAME" if "metric" in data.columns else "SINGLETSFRAME"
    elif data_type is None:
        raise ValueError("The data type is required for checking metadata without data.")
    model = METADATA_MODELS[data_type]

    try:
        attrs_json = json.dumps(attrs, allow_nan=False)
    except (TypeError, ValueError) as e:
        return [
            _error(
                "",
                f"Metadata is not JSON serializable, so it cannot be exchanged with adapters: {e}",
            )
        ]

    try:
        model.model_validate_json(attrs_json, context={_SKIP_RULES: True})
    except ValidationError as e:
        issues = []
        for error in e.errors():
            message = error["msg"].removeprefix("Value error, ")
            if (error.get("ctx") or {}).get("pattern") == UTC_TIMESTAMP_PATTERN:
                message = (
                    "Should be a UTC isoformat timestamp with explicit offset, i.e. ending with Z"
                    f" or +00:00, got {error['input']!r}."
                )
            elif (
                error["loc"] == ("metrics",)
                and isinstance(attrs, Mapping)
                and isinstance(attrs.get("metrics"), dict)
            ):
                message += (
                    ". Metrics as a mapping is an older metadata convention, the current one"
                    " expects a list of metric objects."
                )
            issues.append(_error(_location(error["loc"]), message))
        return issues + _check_unknown_fields(json.loads(attrs_json), model)

    json_attrs = json.loads(attrs_json)
    return (
        _check_consistency(json_attrs)
        + _check_consistency_with_data_type(json_attrs, data_type, data)
        + _check_unknown_fields(json_attrs, model)
    )
