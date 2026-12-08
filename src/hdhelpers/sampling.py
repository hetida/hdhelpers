"""Analyze time intervals and sampling modes of a measurement series.

Explicit arguments and recording metadata take precedence over heuristics derived from the
hetida designer component Basic Quality Check (SERIES). A known recording mode defines expected
sampling, not the actual alignment of timestamps to a grid. Change-only detection is only
inferred when the recording mode is unknown. An on_change heartbeat is kept separate from the
sampling interval.

This module does not filter outliers, choose a target grid, detect gaps or modify input metadata.
Analyze the original series before filtering, so removed values do not change its sampling profile.
Use analyze_sampling for the complete analysis; the other functions are its individual steps.
"""

import datetime
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from hdhelpers.helpers import parse_fixed_frequency
from hdhelpers.metadata import Recording, get_queried_interval, get_series_recording
from hdhelpers.metadata.helpers import check_series

__all__ = [
    "FrequencySource",
    "SamplingAnalysis",
    "analyze_sampling",
    "determine_data_frequency",
    "is_change_only",
    "is_regular_sampling",
    "parse_frequency_from_metadata",
    "resolve_data_frequency",
    "typical_pause",
]

FrequencySource = Literal["provided", "metadata", "auto"]
"""Where the sampling interval comes from: "provided" by the caller, recording "metadata", or
"auto" estimated from timestamps."""

MIN_TIMESTAMPS_FOR_FREQUENCY = 3
REGULAR_SAMPLING_MIN_SHARE = 0.8
REGULAR_STEP_MIN_FACTOR = 0.5
REGULAR_STEP_MAX_FACTOR = 1.5
CHANGE_ONLY_MAX_SMALL_CHANGE_SHARE = 0.05
CHANGE_ONLY_SMALL_CHANGE_FRACTION = 0.25
MIN_CHANGES_FOR_CHANGE_ONLY = 20


@dataclass(frozen=True)
class SamplingAnalysis:
    """Sampling information determined before quality filtering, as returned by analyze_sampling.

    All durations are pandas Timedelta objects, not JSON strings.

    Attributes:
        frequency: The sampling interval: an explicitly supplied interval, a fixed recording
            interval from the metadata, or an estimate from all distinct timestamps, including
            those of invalid measurement values. None if it cannot be estimated. An on_change
            metadata frequency is a heartbeat and never used as the sampling interval; the
            interval is then estimated unless explicitly supplied.
        frequency_source: Where frequency comes from, see FrequencySource. "auto" even if too
            few timestamps prevent an estimate.
        regular_sampling: Whether values are expected at a regular interval. Always False if
            change_only is True. Otherwise only the recording mode periodic is regular if the
            mode is known. If it is unknown, a provided or metadata interval counts as regular,
            and an estimated interval is checked with is_regular_sampling. For compatibility, an
            unknown interval alone does not imply irregularity.
        change_only: Whether values are only recorded when they change. Follows an explicit
            argument, then a known recording mode (only on_change is change-only), then the
            heuristic is_change_only for irregular sampling. An inferred False is not proof of a
            non-change-only signal, especially for short series.
        typical_pause: The time-weighted median pause, see typical_pause, including the pauses
            to the queried interval boundaries when available.
        heartbeat: The maximum recording pause from on_change metadata, or None otherwise.
    """

    frequency: pd.Timedelta | None
    frequency_source: FrequencySource
    regular_sampling: bool
    change_only: bool
    typical_pause: pd.Timedelta | None
    heartbeat: pd.Timedelta | None = None


def _utc_index(index: pd.Index) -> pd.DatetimeIndex:
    """Normalize timestamps without changing their order or dropping duplicates."""
    if len(index) == 0:
        return pd.DatetimeIndex([], tz="UTC").as_unit("ns")
    if not isinstance(index, pd.DatetimeIndex):
        if pd.api.types.is_numeric_dtype(index.dtype):
            raise ValueError("The series index must contain timestamps, not numbers.")
        index = pd.DatetimeIndex(pd.to_datetime(index, utc=True))
    if index.hasnans:
        raise ValueError("The series index must not contain NaT timestamps.")
    return (index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")).as_unit("ns")


def _utc_nanoseconds(index: pd.DatetimeIndex) -> np.ndarray:
    """Nanoseconds since the epoch of a UTC index with unit ns, as returned by _utc_index"""
    return index.tz_localize(None).to_numpy(dtype="datetime64[ns]").view("int64")


def _sorted_timestamps(timestamps: pd.DatetimeIndex) -> pd.DatetimeIndex:
    index = _utc_index(timestamps)
    if index.has_duplicates:
        index = index.unique()
    return index if index.is_monotonic_increasing else index.sort_values()


def _recording_frequency(recording: Recording) -> pd.Timedelta | None:
    if recording.data_frequency is None:
        return None
    try:
        return parse_fixed_frequency(recording.data_frequency)
    except ValueError:
        return None


def parse_frequency_from_metadata(series: pd.Series) -> pd.Timedelta | None:
    """Parse the fixed recording frequency of a Series from its metadata.

    get_series_recording resolves the metric's frequency before the dataset's and supports raw
    convention metadata and attached models. For on_change, the returned duration is the
    heartbeat, not the sampling interval; analyze_sampling exposes it separately as heartbeat.

    Args:
        series: Series with metadata in attrs.

    Returns:
        pd.Timedelta | None: The frequency, or None for missing or invalid metadata and for
        calendar-based frequencies like "MS".

    Code example:

    .. doctest::

        >>> from hdhelpers.sampling import parse_frequency_from_metadata
        >>> parse_frequency_from_metadata(series)
        Timedelta('0 days 00:15:00')
    """
    return _recording_frequency(get_series_recording(series))


def determine_data_frequency(timestamps: pd.DatetimeIndex) -> pd.Timedelta | None:
    """Estimate the interval from the lower median of consecutive timestamp differences.

    Timestamps are sorted and deduplicated. For an even number of differences, the lower middle
    value is used, since gaps only make differences longer.

    Args:
        timestamps: Timestamps of the values; timezone-naive ones are interpreted as UTC.

    Returns:
        pd.Timedelta | None: The estimated interval, or None for fewer than three distinct
        timestamps.

    Raises:
        ValueError: The timestamps contain NaT.

    Code example:

    .. doctest::

        >>> from hdhelpers.sampling import determine_data_frequency
        >>> determine_data_frequency(
        ...     pd.to_datetime(["2026-01-01 00:00", "2026-01-01 00:01", "2026-01-01 00:10"])
        ... )
        Timedelta('0 days 00:01:00')
    """
    timestamps = _sorted_timestamps(timestamps)
    if len(timestamps) < MIN_TIMESTAMPS_FOR_FREQUENCY:
        return None
    differences = (timestamps[1:] - timestamps[:-1]).sort_values()
    # the lower median, i.e. the 0.5 quantile with interpolation="lower"
    return differences[(len(differences) - 1) // 2]


def _resolve_data_frequency(
    all_timestamps: pd.DatetimeIndex,
    data_frequency: str | pd.Timedelta | None,
    recording: Recording,
) -> tuple[pd.Timedelta | None, FrequencySource]:
    if data_frequency is not None:
        return parse_fixed_frequency(data_frequency), "provided"
    if (
        recording.recording_mode != "on_change"
        and (frequency := _recording_frequency(recording)) is not None
    ):
        return frequency, "metadata"
    return determine_data_frequency(all_timestamps), "auto"


def resolve_data_frequency(
    series: pd.Series,
    all_timestamps: pd.DatetimeIndex,
    data_frequency: str | pd.Timedelta | None = None,
) -> tuple[pd.Timedelta | None, FrequencySource]:
    """Resolve the sampling interval and where it comes from.

    An explicit data_frequency takes precedence over a fixed recording frequency from the
    metadata, which takes precedence over an estimate from the timestamps by
    determine_data_frequency. An on_change recording frequency describes a heartbeat, so
    timestamps are used instead unless data_frequency is explicitly supplied.

    Args:
        series: Series with metadata in attrs.
        all_timestamps: Timestamps to estimate the interval from, usually those of series.
        data_frequency: Explicit sampling interval, e.g. "15min" or a pd.Timedelta.

    Returns:
        tuple[pd.Timedelta | None, FrequencySource]: The interval, None if it cannot be
        estimated, and its source.

    Raises:
        TypeError: data_frequency is neither a string, a pd.Timedelta nor None.
        ValueError: data_frequency is not a positive fixed duration.

    Code example:

    .. doctest::

        >>> from hdhelpers.sampling import resolve_data_frequency
        >>> resolve_data_frequency(series, series.index)
        (Timedelta('0 days 00:15:00'), 'metadata')
        >>> resolve_data_frequency(series, series.index, data_frequency="5min")
        (Timedelta('0 days 00:05:00'), 'provided')
    """
    return _resolve_data_frequency(all_timestamps, data_frequency, get_series_recording(series))


def is_regular_sampling(timestamps: pd.DatetimeIndex, frequency: pd.Timedelta | None) -> bool:
    """Check whether at least 80% of intervals lie between 0.5 and 1.5 times frequency.

    This permits timestamp jitter and some missing observations; it does not check alignment
    to a fixed grid. As in the component Basic Quality Check (SERIES), an unknown frequency or
    fewer than two distinct timestamps count as regular.

    Args:
        timestamps: Timestamps of the values; timezone-naive ones are interpreted as UTC.
            They are sorted and deduplicated.
        frequency: The expected interval, or None if unknown.

    Returns:
        bool: Whether the sampling is regular.

    Raises:
        ValueError: The timestamps contain NaT, or frequency is not a positive duration.

    Code example:

    .. doctest::

        >>> from hdhelpers.sampling import is_regular_sampling
        >>> timestamps = pd.date_range("2026-01-01", periods=10, freq="1min")
        >>> is_regular_sampling(timestamps, pd.Timedelta("1min"))
        True
        >>> is_regular_sampling(timestamps, pd.Timedelta("5min"))
        False
    """
    timestamps = _sorted_timestamps(timestamps)
    if frequency is None or len(timestamps) < 2:
        return True
    frequency = parse_fixed_frequency(frequency)
    differences = pd.Series(timestamps[1:] - timestamps[:-1])
    return bool(
        differences.between(
            REGULAR_STEP_MIN_FACTOR * frequency, REGULAR_STEP_MAX_FACTOR * frequency
        ).mean()
        >= REGULAR_SAMPLING_MIN_SHARE
    )


def is_change_only(series: pd.Series) -> bool:
    """Heuristically detect send-on-change behavior in time-sorted finite numeric values.

    At least 20 consecutive changes are needed. Fewer than 5% must be smaller than one quarter
    of the median absolute change, and the median must be positive. Constant signals and short
    series return False because they do not provide enough evidence.

    Args:
        series: Time-sorted finite numeric values. analyze_sampling prepares them by sorting,
            dropping non-finite values and averaging duplicate timestamps.

    Returns:
        bool: Whether the values look like they were only recorded on change.

    Code example:

    .. doctest::

        >>> from hdhelpers.sampling import is_change_only
        >>> is_change_only(pd.Series(range(25), dtype=float))
        True
        >>> is_change_only(pd.Series([1.0, 2.0, 3.0]))
        False
    """
    changes = np.abs(np.diff(series.to_numpy(dtype=float)))
    if len(changes) < MIN_CHANGES_FOR_CHANGE_ONLY:
        return False
    median_change = float(np.median(changes))
    small_change_share = np.mean(changes < CHANGE_ONLY_SMALL_CHANGE_FRACTION * median_change)
    return median_change > 0 and bool(small_change_share < CHANGE_ONLY_MAX_SMALL_CHANGE_SHARE)


def typical_pause(
    timestamps: pd.DatetimeIndex,
    interval_start: datetime.datetime | None = None,
    interval_end: datetime.datetime | None = None,
) -> pd.Timedelta | None:
    """Time-weighted median pause between distinct timestamps, optionally including boundaries.

    Half of the time lies in pauses no longer than the result. With interval_start and
    interval_end, the pauses from the start to the first and from the last timestamp to the end
    count as well.

    Args:
        timestamps: Timestamps of the values; timezone-naive ones are interpreted as UTC.
            They are sorted and deduplicated.
        interval_start: Start of the queried interval, interpreted as UTC if timezone-naive.
        interval_end: End of the queried interval, interpreted as UTC if timezone-naive.

    Returns:
        pd.Timedelta | None: The typical pause, or None for empty timestamps or a total
        duration of zero.

    Raises:
        ValueError: The timestamps contain NaT.

    Code example:

    .. doctest::

        >>> from hdhelpers.sampling import typical_pause
        >>> typical_pause(
        ...     pd.to_datetime(["2026-01-01 00:00", "2026-01-01 00:01", "2026-01-01 00:10"])
        ... )
        Timedelta('0 days 00:09:00')
    """
    times_ns = _utc_nanoseconds(_sorted_timestamps(timestamps))
    pauses = [np.diff(times_ns)]
    for boundary, is_start in ((interval_start, True), (interval_end, False)):
        if len(times_ns) > 0 and boundary is not None:
            boundary_ns = _utc_nanoseconds(_utc_index(pd.DatetimeIndex([boundary])))[0]
            duration = times_ns[0] - boundary_ns if is_start else boundary_ns - times_ns[-1]
            pauses.append(np.array([max(duration, 0)]))
    sorted_pauses = np.sort(np.concatenate(pauses))
    if len(sorted_pauses) == 0 or sorted_pauses.sum() == 0:
        return None
    return pd.Timedelta(
        int(sorted_pauses[np.searchsorted(np.cumsum(sorted_pauses), sorted_pauses.sum() / 2)]),
        "ns",
    )


def analyze_sampling(
    series: pd.Series,
    *,
    data_frequency: str | pd.Timedelta | None = None,
    change_only: bool | None = None,
) -> SamplingAnalysis:
    """Analyze sampling without modifying the series or its attrs.

    Timezone-naive timestamps are UTC. Values are sorted, finite numeric values are retained
    for change-only detection, and duplicate timestamps are averaged for that detection only.
    Frequency and pause estimates use all distinct input timestamps, including invalid values.
    An explicit change_only overrides the change-only decision. Otherwise a known recording
    mode takes precedence over heuristics: periodic is regular, irregular and on_change are not.
    Only unknown modes use automatic change-only detection on irregular sampling.
    A change-only result, explicit or inferred, is never regular sampling, even for periodic.
    An on_change metadata frequency is returned as heartbeat, while the sampling interval is
    estimated from timestamps unless data_frequency is explicitly supplied.
    See SamplingAnalysis for the details of each result.

    Args:
        series: Series of numeric values with timestamps in the index and optionally metadata
            in attrs, which provides the recording mode, frequency and queried interval.
        data_frequency: Explicit sampling interval, e.g. "15min" or a pd.Timedelta. It takes
            precedence over the metadata and the estimate from the timestamps.
        change_only: Whether values are only recorded on change. None determines it from the
            recording mode or, if unknown, heuristically.

    Returns:
        SamplingAnalysis: The sampling interval and its source, regularity, change-only
        behavior, typical pause and heartbeat.

    Raises:
        TypeError: series is not a pandas Series, or a supplied parameter has an invalid type.
        ValueError: Timestamps, non-null values or an explicit data_frequency are invalid.

    Code example:

    .. doctest::

        >>> from hdhelpers.sampling import analyze_sampling
        >>> analysis = analyze_sampling(series)
        >>> analysis.frequency, analysis.frequency_source
        (Timedelta('0 days 00:15:00'), 'metadata')
        >>> analysis.regular_sampling, analysis.change_only
        (True, False)
        >>> analysis = analyze_sampling(series, change_only=True)
        >>> analysis.regular_sampling, analysis.change_only
        (False, True)
    """
    check_series(series)
    if change_only is not None and not isinstance(change_only, bool):
        raise TypeError("change_only must be a bool or None.")
    index = _utc_index(series.index)
    values = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    if np.all(np.isnan(values)) and series.notna().any():
        raise ValueError("The values of series must be numeric.")
    prepared = pd.Series(values, index=index).sort_index(kind="stable")
    prepared = prepared[np.isfinite(prepared.to_numpy())]
    if prepared.index.has_duplicates:
        prepared = prepared.groupby(level=0).mean()
    all_timestamps = _sorted_timestamps(index)
    recording = get_series_recording(series)
    frequency, source = _resolve_data_frequency(all_timestamps, data_frequency, recording)
    if recording.recording_mode is None:
        regular = source != "auto" or is_regular_sampling(all_timestamps, frequency)
    else:
        regular = recording.recording_mode == "periodic"
    if change_only is None:
        change_only = (
            not regular and is_change_only(prepared)
            if recording.recording_mode is None
            else recording.recording_mode == "on_change"
        )
    start, end = get_queried_interval(series)
    return SamplingAnalysis(
        frequency=frequency,
        frequency_source=source,
        regular_sampling=regular and not change_only,
        change_only=change_only,
        typical_pause=typical_pause(all_timestamps, start, end),
        heartbeat=(
            _recording_frequency(recording) if recording.recording_mode == "on_change" else None
        ),
    )
