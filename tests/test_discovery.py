"""Tests for controller discovery and schedule-mapping inference."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant

from custom_components.rachio_zone_flow_monitor.discovery import (
    discover_controller_switches,
    find_controllers,
    infer_schedule_zones_from_events,
)

T0 = datetime(2026, 1, 1, 5, 0, tzinfo=timezone.utc)


def _t(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


async def test_discover_controller_switches(
    hass: HomeAssistant, enable_custom_integrations, rachio_controller
) -> None:
    found = discover_controller_switches(hass, rachio_controller)
    assert found.zones == {
        1: "switch.rachio_test_zone_a_1",
        2: "switch.rachio_test_zone_b_2",
        3: "switch.rachio_test_zone_c_3",
    }
    assert set(found.schedules) == {
        "switch.rachio_test_morning_schedule",
        "switch.rachio_test_drip_schedule",
    }
    assert find_controllers(hass) == [rachio_controller]


async def test_zone_number_falls_back_to_name(
    hass: HomeAssistant, enable_custom_integrations, rachio_controller
) -> None:
    hass.states.async_remove("switch.rachio_test_zone_c_3")
    found = discover_controller_switches(hass, rachio_controller)
    assert found.zones[3] == "switch.rachio_test_zone_c_3"


def test_infer_schedule_zones_from_events() -> None:
    zones = {"switch.z1": 1, "switch.z2": 2, "switch.z3": 3}
    events = [
        (_t(0), "switch.morning", "on"),
        (_t(1), "switch.z2", "on"),
        (_t(10), "switch.z2", "off"),
        (_t(11), "switch.z3", "on"),
        (_t(20), "switch.z3", "off"),
        (_t(21), "switch.morning", "off"),
        # Manual run outside any schedule is ignored.
        (_t(30), "switch.z1", "on"),
        (_t(35), "switch.z1", "off"),
        (_t(60), "switch.drip", "on"),
        (_t(61), "switch.z1", "on"),
        (_t(70), "switch.z1", "off"),
        (_t(71), "switch.drip", "off"),
    ]
    mapping = infer_schedule_zones_from_events(events, ["switch.morning", "switch.drip"], zones)
    assert mapping == {"switch.morning": {2, 3}, "switch.drip": {1}}


async def test_find_controllers_ignores_other_devices(
    hass: HomeAssistant, enable_custom_integrations, rachio_controller
) -> None:
    """Devices without Rachio zone switches, including ones with legacy
    three-part identifiers, are skipped."""
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("other", "a", "b")}, name="Legacy"
    )
    assert find_controllers(hass) == [rachio_controller]
