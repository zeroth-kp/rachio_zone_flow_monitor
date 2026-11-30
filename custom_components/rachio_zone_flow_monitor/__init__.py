"""Rachio Zone Flow Monitor integration.

Informational-only per-zone irrigation water attribution. Estimates each
Rachio zone's gallons-per-run by pro-rata-splitting a whole-house water
meter's hourly deltas across whichever zones shared each touched hour -
using only the exact on/off timestamps of Rachio's own zone switches
(already exposed by the core `rachio` integration) and the meter's existing
hourly statistic. No new hardware; no changes to either source
integration - both are read read-only via hass.states/state-change events
and the recorder's public statistics API.

Deliberately informational-only for now: no baseline persistence, no
anomaly detection, no alerting. See README.md for the accuracy discussion
and what's explicitly deferred.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CONTROLLER_DEVICE_ID,
    DEFAULT_WATER_STATISTIC_ID,
    DOMAIN,
    RECONCILE_LOOKBACK_DAYS,
)
from .coordinator import RachioZoneFlowCoordinator
from .discovery import async_infer_schedule_zones, discover_controller_switches, find_controllers
from .run_tracker import ZoneRunTracker
from .settings import MonitorSettings

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the Rachio Zone Flow Monitor from a config entry."""
    settings = MonitorSettings.from_entry(entry)
    if not any(settings.schedules.values()):
        _LOGGER.warning(
            "No schedule is mapped to any zone; nothing will be attributed until "
            "the schedule mapping is set in the integration's options"
        )

    tracker = ZoneRunTracker(hass, settings)
    # Self-heal from recorder history BEFORE attaching live listeners, so any
    # run that fully completed while this instance wasn't running (a restart,
    # or simply not installed yet the first time) still gets picked up - not
    # just an in-progress run, which the live listeners handle normally once
    # attached below.
    lookback_start = dt_util.utcnow() - timedelta(days=RECONCILE_LOOKBACK_DAYS)
    await tracker.async_reconcile_from_history(lookback_start)
    tracker.async_start()
    entry.async_on_unload(tracker.async_stop)

    coordinator = RachioZoneFlowCoordinator(hass, entry, tracker, settings)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_update))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload_on_update(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload after the options change, so the new mapping takes effect."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate older config entries.

    Version 1 entries stored no configuration at all. Migrating one picks the
    Rachio controller automatically (only when exactly one exists), discovers
    its zones, and suggests the schedule mapping from recent history. Low-flow
    zones and any mapping corrections can be set afterwards in the options.
    Sensor unique_ids depend only on the entry id and zone number, so
    existing entities keep their entity_ids.
    """
    if entry.version > 2:
        return False

    if entry.version == 1:
        controllers = find_controllers(hass)
        if len(controllers) != 1:
            _LOGGER.error(
                "Cannot migrate: expected exactly one Rachio controller, found %d. "
                "Remove and re-add the integration to choose one",
                len(controllers),
            )
            return False
        device_id = controllers[0]
        switches = discover_controller_switches(hass, device_id)
        lookback_start = dt_util.utcnow() - timedelta(days=RECONCILE_LOOKBACK_DAYS)
        mapping = await async_infer_schedule_zones(
            hass, switches.zones, switches.schedules, lookback_start
        )
        settings = MonitorSettings(
            zones=switches.zones,
            schedules={schedule_id: zones for schedule_id, zones in mapping.items() if zones},
            unreliable_zones=set(),
            water_statistic_id=DEFAULT_WATER_STATISTIC_ID,
        )
        hass.config_entries.async_update_entry(
            entry,
            data={CONF_CONTROLLER_DEVICE_ID: device_id, **settings.as_mapping()},
            unique_id=device_id,
            version=2,
        )
        _LOGGER.info(
            "Migrated config entry to version 2: %d zone(s), %d mapped schedule(s)",
            len(settings.zones),
            len(settings.schedules),
        )

    return True
