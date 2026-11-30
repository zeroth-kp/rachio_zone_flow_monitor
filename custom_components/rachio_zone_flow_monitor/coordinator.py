"""DataUpdateCoordinator for the Rachio Zone Flow Monitor integration.

Periodically processes irrigation schedule-runs collected by ZoneRunTracker:
once a run's touched hours have had time to settle in the water meter's
hourly statistic, estimates each zone's attributed gallons via pro-rata math
(attribution.py) and exposes the result as per-zone sensor state.

Also re-derives attribution for any run finalized within the trailing
RECOMPUTE_WINDOW_HOURS on every poll, rather than trusting a one-shot
computation - Sensus hourly sums can be corrected after the fact, and a
one-shot read would otherwise bake a wrong value in permanently.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .attribution import ScheduleRun, attribute_run, hour_buckets_touched
from .const import (
    DOMAIN,
    METER_LAG_HOURS,
    POLL_INTERVAL_MINUTES,
    RECOMPUTE_WINDOW_HOURS,
    SETTLE_DELAY_MINUTES,
)
from .run_tracker import ZoneRunTracker
from .settings import MonitorSettings

_LOGGER = logging.getLogger(__name__)


class RachioZoneFlowCoordinator(DataUpdateCoordinator):
    """Polls settled schedule-runs and computes per-zone attributed gallons."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        tracker: ZoneRunTracker,
        settings: MonitorSettings,
    ) -> None:
        self.tracker = tracker
        self.settings = settings
        self._statistic_id = settings.water_statistic_id
        self._pending_runs: list[ScheduleRun] = []
        self._recent_runs: list[ScheduleRun] = []
        # zone -> {"gallons", "hours_touched", "shared_with_zones", "run_timestamp"}
        self.zone_data: dict[int, dict] = {}

        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=POLL_INTERVAL_MINUTES),
        )

    async def _async_update_data(self) -> dict[int, dict]:
        """Collect newly-closed runs, compute newly-settled ones, recheck recent ones."""
        self._pending_runs.extend(self.tracker.pop_completed_runs())

        now = dt_util.utcnow()
        still_pending: list[ScheduleRun] = []
        for run in self._pending_runs:
            touched = hour_buckets_touched(run.intervals)
            latest_bucket = max(touched) if touched else run.end
            settle_at = latest_bucket + timedelta(
                hours=1 + METER_LAG_HOURS, minutes=SETTLE_DELAY_MINUTES
            )
            if now >= settle_at:
                await self._compute_and_store(run)
                self._recent_runs.append(run)
            else:
                still_pending.append(run)
        self._pending_runs = still_pending

        # Re-derive attribution for recently-computed runs in case a Sensus
        # hourly value corrected itself late (see module docstring).
        cutoff = now - timedelta(hours=RECOMPUTE_WINDOW_HOURS)
        still_recent = []
        for run in self._recent_runs:
            if run.end and run.end >= cutoff:
                await self._compute_and_store(run)
                still_recent.append(run)
        self._recent_runs = still_recent

        return self.zone_data

    async def _compute_and_store(self, run: ScheduleRun) -> None:
        # Keyed by the hour the valves were open; the meter books that
        # hour's water METER_LAG_HOURS later.
        lag = timedelta(hours=METER_LAG_HOURS)
        buckets = hour_buckets_touched(run.intervals)
        hour_gallons = {
            bucket_start: await self._get_hour_gallons(bucket_start + lag)
            for bucket_start in buckets
        }

        result = attribute_run(run.intervals, hour_gallons)
        for zone, data in result.items():
            self.zone_data[zone] = {
                **data,
                "run_timestamp": run.end.isoformat() if run.end else None,
            }

    async def _get_hour_gallons(self, bucket_start) -> float | None:
        """Return the metered gallons for one UTC hour bucket, or None if unavailable.

        Queries a small window bracketing the target hour and takes the delta
        between the last two cumulative `sum` rows - the prior hour's sum
        subtracted from this hour's sum gives this hour's own gallons.
        """
        stats = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            bucket_start - timedelta(hours=1),
            bucket_start + timedelta(hours=1),
            {self._statistic_id},
            "hour",
            None,
            {"sum"},
        )
        rows = stats.get(self._statistic_id) if stats else None
        if not rows or len(rows) < 2:
            return None
        prior_sum = rows[-2].get("sum")
        this_sum = rows[-1].get("sum")
        if prior_sum is None or this_sum is None:
            return None
        return round(this_sum - prior_sum, 2)
