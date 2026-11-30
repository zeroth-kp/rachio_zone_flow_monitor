"""Pure pro-rata attribution math for the Rachio Zone Flow Monitor.

No Home Assistant imports - unit-testable in isolation. Given a closed
ScheduleRun's per-zone on/off intervals and a lookup of metered gallons per
UTC hour bucket, estimates each zone's share of gallons used during the run
by splitting each touched hour's gallons proportional to zones' on-seconds
within that hour (valid since Rachio runs zones strictly sequentially - one
valve open at a time on one supply line).

This is an ESTIMATE, not an exact per-zone measurement: Sensus's water
meter data is hourly at best, and Rachio's own "cycle and soak" scheduling
means a single hour routinely contains partial runs from 2-4 different
zones. See README.md for the accuracy discussion.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class ZoneInterval:
    """One zone's on-to-off window within a schedule-run."""

    zone: int
    on_ts: datetime
    off_ts: datetime


@dataclass
class ScheduleRun:
    """A single schedule-switch on-to-off window and the zone intervals within it."""

    schedule_id: str
    start: datetime
    end: datetime | None = None
    intervals: list[ZoneInterval] = field(default_factory=list)


def hour_buckets_touched(intervals: list[ZoneInterval]) -> list[datetime]:
    """Return the sorted, deduplicated UTC hour-start timestamps touched by any interval."""
    buckets: set[datetime] = set()
    for interval in intervals:
        bucket = interval.on_ts.replace(minute=0, second=0, microsecond=0)
        end_bucket = interval.off_ts.replace(minute=0, second=0, microsecond=0)
        while bucket <= end_bucket:
            buckets.add(bucket)
            bucket += timedelta(hours=1)
    return sorted(buckets)


def _overlap_seconds(interval: ZoneInterval, bucket_start: datetime) -> float:
    """Seconds of `interval` that fall within [bucket_start, bucket_start + 1h)."""
    bucket_end = bucket_start + timedelta(hours=1)
    start = max(interval.on_ts, bucket_start)
    end = min(interval.off_ts, bucket_end)
    return max(0.0, (end - start).total_seconds())


def attribute_run(
    intervals: list[ZoneInterval], hour_gallons: dict[datetime, float | None]
) -> dict[int, dict]:
    """Estimate each zone's attributed gallons for one schedule-run.

    `hour_gallons` maps a UTC hour-start timestamp to that hour's metered
    gallons (None if not yet available/settled - that bucket is skipped
    entirely for gallons purposes, never treated as zero).

    Returns {zone: {"gallons": float, "hours_touched": int, "shared_with_zones": int}}.
    """
    buckets = hour_buckets_touched(intervals)
    totals: dict[int, float] = {}
    hours_touched: dict[int, int] = {}
    co_occupants: dict[int, set[int]] = {}

    for bucket_start in buckets:
        bucket_seconds = {
            interval.zone: _overlap_seconds(interval, bucket_start)
            for interval in intervals
            if _overlap_seconds(interval, bucket_start) > 0
        }
        if not bucket_seconds:
            continue

        zones_in_bucket = set(bucket_seconds)
        for zone in zones_in_bucket:
            co_occupants.setdefault(zone, set()).update(zones_in_bucket - {zone})
            hours_touched[zone] = hours_touched.get(zone, 0) + 1

        gallons = hour_gallons.get(bucket_start)
        if gallons is None:
            continue  # bucket not yet settled - skip its contribution, don't zero it

        total_seconds = sum(bucket_seconds.values())
        if total_seconds <= 0:
            continue
        for zone, seconds in bucket_seconds.items():
            share = seconds / total_seconds
            totals[zone] = totals.get(zone, 0.0) + share * gallons

    all_zones = {interval.zone for interval in intervals}
    return {
        zone: {
            "gallons": round(totals.get(zone, 0.0), 2),
            "hours_touched": hours_touched.get(zone, 0),
            "shared_with_zones": len(co_occupants.get(zone, set())),
        }
        for zone in all_zones
    }
