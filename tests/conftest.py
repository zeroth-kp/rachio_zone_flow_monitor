"""Shared fixtures for rachio_zone_flow_monitor tests."""
from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

pytest_plugins = "pytest_homeassistant_custom_component"

CONTROLLER_PREFIX = "controller-uuid"

# zone number -> (entity_id suffix, name)
ZONES = {
    1: ("zone_a_1", "Zone A (1)"),
    2: ("zone_b_2", "Zone B (2)"),
    3: ("zone_c_3", "Zone C (3)"),
}
SCHEDULES = {
    "morning_schedule": "Morning Schedule",
    "drip_schedule": "Drip Schedule",
}


@pytest.fixture
def rachio_controller(hass: HomeAssistant) -> str:
    """Register a fake Rachio controller with zone and schedule switches."""
    rachio_entry = MockConfigEntry(domain="rachio", title="Rachio")
    rachio_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=rachio_entry.entry_id,
        identifiers={("rachio", "SERIAL")},
        manufacturer="Rachio",
        name="Rachio-Test",
    )
    ent_reg = er.async_get(hass)
    for number, (suffix, name) in ZONES.items():
        ent_reg.async_get_or_create(
            "switch",
            "rachio",
            f"{CONTROLLER_PREFIX}-zone-{number}",
            suggested_object_id=f"rachio_test_{suffix}",
            original_name=name,
            device_id=device.id,
            config_entry=rachio_entry,
        )
        hass.states.async_set(f"switch.rachio_test_{suffix}", "off", {"Zone number": number})
    for suffix, name in SCHEDULES.items():
        ent_reg.async_get_or_create(
            "switch",
            "rachio",
            f"{CONTROLLER_PREFIX}-schedule-{suffix}",
            suggested_object_id=f"rachio_test_{suffix}",
            original_name=name,
            device_id=device.id,
            config_entry=rachio_entry,
        )
        hass.states.async_set(f"switch.rachio_test_{suffix}", "off")
    return device.id
