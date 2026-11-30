"""Config and options flows for the Rachio Zone Flow Monitor integration.

Setup picks a Rachio controller and the water statistic, then asks which
zones each of the controller's schedules runs. Rachio doesn't expose that
mapping through Home Assistant, so the form is pre-filled with a suggestion
inferred from recent recorder history (zones that switched on while each
schedule was running). The options flow edits the same values later.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CONTROLLER_DEVICE_ID,
    CONF_UNRELIABLE_ZONES,
    CONF_WATER_STATISTIC_ID,
    DEFAULT_WATER_STATISTIC_ID,
    DOMAIN,
    RACHIO_DOMAIN,
    RECONCILE_LOOKBACK_DAYS,
)
from .discovery import ControllerSwitches, async_infer_schedule_zones, discover_controller_switches
from .settings import MonitorSettings


def _zone_options(switches: ControllerSwitches) -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(value=str(zone), label=switches.zone_names.get(zone, str(zone)))
        for zone in switches.zones
    ]


def _zones_selector(switches: ControllerSwitches) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=_zone_options(switches),
            multiple=True,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _mapping_schema(
    switches: ControllerSwitches,
    schedules: dict[str, set[int]],
    unreliable_zones: set[int],
    water_statistic_id: str | None = None,
) -> vol.Schema:
    """Build the mapping form: one zone multi-select per schedule switch.

    Field keys are the schedule switches' entity_ids, since the set of
    schedules differs per controller and can't have fixed translations.
    """
    fields: dict[Any, Any] = {}
    for schedule_id in switches.schedules:
        default = sorted(str(z) for z in schedules.get(schedule_id, ()) if z in switches.zones)
        fields[vol.Optional(schedule_id, default=default)] = _zones_selector(switches)
    fields[
        vol.Optional(
            CONF_UNRELIABLE_ZONES,
            default=sorted(str(z) for z in unreliable_zones if z in switches.zones),
        )
    ] = _zones_selector(switches)
    if water_statistic_id is not None:
        fields[vol.Required(CONF_WATER_STATISTIC_ID, default=water_statistic_id)] = (
            selector.StatisticSelector(selector.StatisticSelectorConfig())
        )
    return vol.Schema(fields)


def _settings_from_input(
    switches: ControllerSwitches, user_input: dict[str, Any], water_statistic_id: str
) -> MonitorSettings:
    schedules = {
        schedule_id: {int(z) for z in user_input.get(schedule_id, [])}
        for schedule_id in switches.schedules
    }
    return MonitorSettings(
        zones=dict(switches.zones),
        schedules={schedule_id: zones for schedule_id, zones in schedules.items() if zones},
        unreliable_zones={int(z) for z in user_input.get(CONF_UNRELIABLE_ZONES, [])},
        water_statistic_id=user_input.get(CONF_WATER_STATISTIC_ID, water_statistic_id),
    )


def _schedule_names(switches: ControllerSwitches) -> str:
    return "\n".join(f"- `{entity_id}`: {name}" for entity_id, name in switches.schedules.items())


async def _async_suggest_mapping(
    hass: HomeAssistant, switches: ControllerSwitches
) -> dict[str, set[int]]:
    start = dt_util.utcnow() - timedelta(days=RECONCILE_LOOKBACK_DAYS)
    return await async_infer_schedule_zones(hass, switches.zones, switches.schedules, start)


class RachioZoneFlowMonitorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for the Rachio Zone Flow Monitor (one entry per controller)."""

    VERSION = 2

    def __init__(self) -> None:
        self._device_id: str | None = None
        self._water_statistic_id = DEFAULT_WATER_STATISTIC_ID
        self._switches = ControllerSwitches()
        self._suggested: dict[str, set[int]] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return RachioZoneFlowMonitorOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the Rachio controller and the hourly water statistic."""
        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = user_input[CONF_CONTROLLER_DEVICE_ID]
            switches = discover_controller_switches(self.hass, device_id)
            if not switches.zones:
                errors[CONF_CONTROLLER_DEVICE_ID] = "no_zones"
            elif not switches.schedules:
                errors[CONF_CONTROLLER_DEVICE_ID] = "no_schedules"
            else:
                await self.async_set_unique_id(device_id)
                self._abort_if_unique_id_configured()
                self._device_id = device_id
                self._water_statistic_id = user_input[CONF_WATER_STATISTIC_ID]
                self._switches = switches
                self._suggested = await _async_suggest_mapping(self.hass, switches)
                return await self.async_step_schedules()

        schema = vol.Schema(
            {
                vol.Required(CONF_CONTROLLER_DEVICE_ID): selector.DeviceSelector(
                    selector.DeviceSelectorConfig(integration=RACHIO_DOMAIN)
                ),
                vol.Required(
                    CONF_WATER_STATISTIC_ID, default=DEFAULT_WATER_STATISTIC_ID
                ): selector.StatisticSelector(selector.StatisticSelectorConfig()),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_schedules(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm which zones each schedule runs, and flag low-flow zones."""
        if user_input is not None:
            settings = _settings_from_input(self._switches, user_input, self._water_statistic_id)
            device = dr.async_get(self.hass).async_get(self._device_id)
            controller_name = (device.name_by_user or device.name) if device else None
            return self.async_create_entry(
                title=f"{controller_name} flow monitor" if controller_name else "Rachio Zone Flow Monitor",
                data={CONF_CONTROLLER_DEVICE_ID: self._device_id, **settings.as_mapping()},
            )

        return self.async_show_form(
            step_id="schedules",
            data_schema=_mapping_schema(self._switches, self._suggested, set()),
            description_placeholders={"schedules": _schedule_names(self._switches)},
        )


class RachioZoneFlowMonitorOptionsFlow(OptionsFlow):
    """Edit the schedule mapping, low-flow zones and water statistic."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the mapping form, re-discovering the controller's switches."""
        entry = self.config_entry
        current = MonitorSettings.from_entry(entry)
        switches = discover_controller_switches(
            self.hass, entry.data.get(CONF_CONTROLLER_DEVICE_ID, "")
        )
        if not switches.zones:
            return self.async_abort(reason="controller_missing")

        if user_input is not None:
            settings = _settings_from_input(switches, user_input, current.water_statistic_id)
            return self.async_create_entry(data=settings.as_mapping())

        return self.async_show_form(
            step_id="init",
            data_schema=_mapping_schema(
                switches, current.schedules, current.unreliable_zones, current.water_statistic_id
            ),
            description_placeholders={"schedules": _schedule_names(switches)},
        )
