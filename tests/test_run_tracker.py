"""Tests for the schedule-run state machine."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant

from custom_components.rachio_zone_flow_monitor.run_tracker import ZoneRunTracker
from custom_components.rachio_zone_flow_monitor.settings import MonitorSettings

T0 = datetime(2026, 1, 1, 5, 0, tzinfo=timezone.utc)


def _t(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


async def test_zone_shared_by_two_schedules(hass: HomeAssistant) -> None:
    settings = MonitorSettings(
        zones={1: "switch.z1", 2: "switch.z2"},
        schedules={"switch.a": {1, 2}, "switch.b": {2}},
    )
    tracker = ZoneRunTracker(hass, settings)

    tracker._on_schedule_transition("switch.b", "on", "off", _t(0))
    tracker._on_zone_transition(2, "on", "off", _t(1))
    tracker._on_zone_transition(2, "off", "on", _t(11))
    # Zone 1 isn't in schedule b, so it is ignored while b runs.
    tracker._on_zone_transition(1, "on", "off", _t(12))
    tracker._on_zone_transition(1, "off", "on", _t(20))
    tracker._on_schedule_transition("switch.b", "off", "on", _t(21))

    runs = tracker.pop_completed_runs()
    assert len(runs) == 1
    assert runs[0].schedule_id == "switch.b"
    assert [i.zone for i in runs[0].intervals] == [2]


async def test_short_pulse_ignored(hass: HomeAssistant) -> None:
    settings = MonitorSettings(zones={1: "switch.z1"}, schedules={"switch.a": {1}})
    tracker = ZoneRunTracker(hass, settings)
    tracker._on_schedule_transition("switch.a", "on", "off", _t(0))
    tracker._on_zone_transition(1, "on", "off", _t(1))
    tracker._on_zone_transition(1, "off", "on", _t(2))
    tracker._on_schedule_transition("switch.a", "off", "on", _t(3))
    assert tracker.pop_completed_runs() == []
