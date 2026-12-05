"""Tests for the config flow, options flow and v1 -> v2 migration."""
from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.rachio_zone_flow_monitor.const import DOMAIN

MORNING = "switch.rachio_test_morning_schedule"
DRIP = "switch.rachio_test_drip_schedule"
STAT = "sensor.water_meter_usage"

INFER = "custom_components.rachio_zone_flow_monitor.{}.async_infer_schedule_zones"


async def test_user_flow_creates_entry(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, rachio_controller
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    with patch(INFER.format("config_flow"), return_value={MORNING: {2, 3}, DRIP: set()}):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"controller_device_id": rachio_controller, "water_statistic_id": STAT},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "schedules"

    with patch("custom_components.rachio_zone_flow_monitor.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {MORNING: ["2", "3"], DRIP: ["1"], "unreliable_zones": ["1"]},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        "controller_device_id": rachio_controller,
        "zones": {
            "1": "switch.rachio_test_zone_a_1",
            "2": "switch.rachio_test_zone_b_2",
            "3": "switch.rachio_test_zone_c_3",
        },
        "schedules": {MORNING: [2, 3], DRIP: [1]},
        "unreliable_zones": [1],
        "water_statistic_id": STAT,
    }


async def test_user_flow_rejects_device_without_zones(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, rachio_controller
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"controller_device_id": "nope", "water_statistic_id": STAT}
    )
    assert result["errors"] == {"controller_device_id": "no_zones"}


async def test_options_flow_updates_mapping(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, rachio_controller
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id=rachio_controller,
        data={
            "controller_device_id": rachio_controller,
            "zones": {"1": "switch.rachio_test_zone_a_1"},
            "schedules": {MORNING: [1]},
            "unreliable_zones": [],
            "water_statistic_id": STAT,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {MORNING: ["2", "3"], DRIP: ["1"], "unreliable_zones": ["1"], "water_statistic_id": STAT},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["schedules"] == {MORNING: [2, 3], DRIP: [1]}
    assert entry.options["unreliable_zones"] == [1]
    # All discovered zones now have sensors.
    states = hass.states.async_entity_ids("sensor")
    assert len([s for s in states if s.startswith("sensor.rachio_zone_flow_monitor_zone_")]) == 3
    state = hass.states.get("sensor.rachio_zone_flow_monitor_zone_1_last_attributed_gallons")
    assert state.attributes["reliable"] is False
    assert "device_class" not in state.attributes
    assert state.attributes["state_class"] == "measurement"
    assert state.attributes["unit_of_measurement"] == "gal"


async def test_migrate_v1_keeps_entity_ids(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations, rachio_controller
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=1, unique_id=DOMAIN, data={})
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    # Sensors registered by a v1 install.
    for zone in (1, 2, 3):
        ent_reg.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{DOMAIN}_{entry.entry_id}_zone_{zone}_attributed_gallons",
            suggested_object_id=f"rachio_zone_flow_monitor_zone_{zone}_last_attributed_gallons",
            config_entry=entry,
        )

    with patch("custom_components.rachio_zone_flow_monitor.async_infer_schedule_zones", return_value={MORNING: {2, 3}, DRIP: {1}}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.version == 2
    assert entry.unique_id == rachio_controller
    assert entry.data["schedules"] == {MORNING: [2, 3], DRIP: [1]}
    assert entry.data["zones"]["3"] == "switch.rachio_test_zone_c_3"
    for zone in (1, 2, 3):
        assert hass.states.get(
            f"sensor.rachio_zone_flow_monitor_zone_{zone}_last_attributed_gallons"
        ) is not None
    assert len(er.async_entries_for_config_entry(ent_reg, entry.entry_id)) == 3
