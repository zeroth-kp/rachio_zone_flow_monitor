"""Zone/schedule run capture for the Rachio Zone Flow Monitor.

Listens to the Rachio schedule and zone switches to build ScheduleRun
records. Live events are the fast path; `async_reconcile_from_history`
is a startup self-heal pass that re-derives runs from a durable source
rather than trusting only in-memory state since the last restart -
re-processing an already-known run is a harmless no-op. The durable
source is HA's own recorder state-history for the schedule/zone switches,
which is retained for the recorder's purge window (10 days by default) - so
reconciliation only needs to run once at setup, covering whatever
completed while this tracker wasn't yet running; anything currently
open when reconciliation runs is picked up normally by the live listeners.
"""
from __future__ import annotations

import logging
from datetime import datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .attribution import ScheduleRun, ZoneInterval
from .const import MIN_CYCLE_SECONDS
from .settings import MonitorSettings

_LOGGER = logging.getLogger(__name__)


class ZoneRunTracker:
    """Tracks open/closed irrigation schedule-runs from switch state changes."""

    def __init__(self, hass: HomeAssistant, settings: MonitorSettings) -> None:
        self.hass = hass
        self._zones = dict(settings.zones)
        self._schedules = {
            schedule_id: set(zones) for schedule_id, zones in settings.schedules.items() if zones
        }
        self._entity_to_zone = {entity_id: zone for zone, entity_id in self._zones.items()}
        self._open_runs: dict[str, ScheduleRun] = {}
        self._open_intervals: dict[str, dict[int, datetime]] = {}  # schedule_id -> {zone: on_ts}
        self.completed_runs: list[ScheduleRun] = []
        self._unsubscribers: list = []

    @callback
    def async_start(self) -> None:
        """Start listening for schedule and zone switch state changes."""
        if not self._schedules:
            return
        self._unsubscribers.append(
            async_track_state_change_event(
                self.hass, list(self._schedules), self._handle_schedule_change
            )
        )
        self._unsubscribers.append(
            async_track_state_change_event(
                self.hass, list(self._zones.values()), self._handle_zone_change
            )
        )

    @callback
    def async_stop(self) -> None:
        """Stop listening (integration unload)."""
        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()

    @callback
    def _handle_schedule_change(self, event: Event) -> None:
        schedule_id = event.data["entity_id"]
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None:
            return
        self._on_schedule_transition(
            schedule_id, new_state.state, old_state.state if old_state else None, dt_util.utcnow()
        )

    @callback
    def _handle_zone_change(self, event: Event) -> None:
        entity_id = event.data["entity_id"]
        zone = self._entity_to_zone.get(entity_id)
        if zone is None:
            return
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None:
            return
        self._on_zone_transition(
            zone, new_state.state, old_state.state if old_state else None, dt_util.utcnow()
        )

    def _on_schedule_transition(
        self, schedule_id: str, new_state: str, old_state: str | None, timestamp: datetime
    ) -> None:
        """Core open/close state machine for one schedule switch transition.

        Shared by the live event handler and history-replay reconciliation -
        `timestamp` is the real event time in both cases (live: dt_util.utcnow()
        at the moment the callback fires; replay: the historical state's own
        last_changed), so replayed runs get correct historical intervals, not
        replay-time ones.
        """
        if new_state == "on" and old_state != "on":
            self._open_runs[schedule_id] = ScheduleRun(
                schedule_id=schedule_id, start=timestamp, end=None, intervals=[]
            )
            self._open_intervals[schedule_id] = {}
            _LOGGER.debug("Schedule run opened: %s", schedule_id)
            return

        if new_state == "off" and old_state == "on":
            run = self._open_runs.pop(schedule_id, None)
            self._open_intervals.pop(schedule_id, None)
            if run is None:
                return
            run.end = timestamp
            if run.intervals:
                self.completed_runs.append(run)
                _LOGGER.debug(
                    "Schedule run closed: %s (%d zone interval(s))", schedule_id, len(run.intervals)
                )

    def _on_zone_transition(
        self, zone: int, new_state: str, old_state: str | None, timestamp: datetime
    ) -> None:
        """Core interval-capture state machine for one zone switch transition. See _on_schedule_transition."""
        schedule_id = self._schedule_for_zone(zone)
        if schedule_id is None or schedule_id not in self._open_runs:
            return  # zone toggled outside any tracked schedule-run window (e.g. manual single-zone run)

        if new_state == "on" and old_state != "on":
            self._open_intervals[schedule_id][zone] = timestamp
            return

        if new_state == "off" and old_state == "on":
            on_ts = self._open_intervals[schedule_id].pop(zone, None)
            if on_ts is None:
                return
            if (timestamp - on_ts).total_seconds() < MIN_CYCLE_SECONDS:
                _LOGGER.debug(
                    "Ignoring short zone %s pulse (%s-%s), likely a test blip", zone, on_ts, timestamp
                )
                return
            self._open_runs[schedule_id].intervals.append(
                ZoneInterval(zone=zone, on_ts=on_ts, off_ts=timestamp)
            )

    def _schedule_for_zone(self, zone: int) -> str | None:
        """Return the open schedule-run that this zone belongs to, if any.

        A zone may belong to several schedules, but a controller runs only one
        schedule at a time, so the open run that includes the zone is the one.
        """
        for schedule_id in self._open_runs:
            if zone in self._schedules.get(schedule_id, ()):
                return schedule_id
        return None

    def pop_completed_runs(self) -> list[ScheduleRun]:
        """Return and clear all completed runs collected so far."""
        runs, self.completed_runs = self.completed_runs, []
        return runs

    async def async_reconcile_from_history(self, lookback_start: datetime) -> None:
        """Self-heal pass: replay recorder state-history since `lookback_start`.

        Live listeners only see
        events from the moment they're (re-)registered, so a schedule that
        opened and closed entirely during downtime (or during the gap between
        this instance starting and the listeners attaching) would otherwise be
        silently missed forever, not just delayed. Replaying history through
        the exact same state machine as live events is safe to call every
        setup regardless of whether anything was actually missed - re-deriving
        an already-known run is a harmless no-op.

        Only needs to run once at setup, not every poll: anything still open
        at replay time is picked up normally by the live listeners once they
        attach.
        """
        if not self._schedules:
            return
        all_entity_ids = list(self._schedules) + list(self._zones.values())
        history = await get_instance(self.hass).async_add_executor_job(
            get_significant_states,
            self.hass,
            lookback_start,
            None,
            all_entity_ids,
            None,  # filters
            True,  # include_start_time_state
            False,  # significant_changes_only - every on/off transition matters here
        )
        if not history:
            _LOGGER.debug("History reconciliation: no state history found since %s", lookback_start)
            return

        schedule_ids = set(self._schedules)
        events: list[tuple[datetime, str, str]] = []
        for entity_id, states in history.items():
            for state in states:
                if state.state in ("unknown", "unavailable"):
                    continue
                events.append((state.last_changed, entity_id, state.state))
        events.sort(key=lambda e: e[0])

        last_state: dict[str, str] = {}
        replayed_runs_before = len(self.completed_runs)
        for timestamp, entity_id, state_str in events:
            old = last_state.get(entity_id)
            if entity_id in schedule_ids:
                self._on_schedule_transition(entity_id, state_str, old, timestamp)
            else:
                zone = self._entity_to_zone.get(entity_id)
                if zone is not None:
                    self._on_zone_transition(zone, state_str, old, timestamp)
            last_state[entity_id] = state_str

        _LOGGER.debug(
            "History reconciliation: replayed %d state change(s) since %s, found %d completed run(s)",
            len(events),
            lookback_start,
            len(self.completed_runs) - replayed_runs_before,
        )
