"""Sensor platform for the Rachio Zone Flow Monitor integration.

Exposes one informational sensor per Rachio zone: an ESTIMATE of that
zone's gallons used in its most recent schedule-run, derived by
pro-rata-splitting the whole-house Sensus meter's hourly deltas across
whichever zones shared each touched hour. This is deliberately
informational-only for now - see README.md for the accuracy discussion and what's explicitly deferred (no baseline,
no anomaly detection, no alerting).
"""
from __future__ import annotations

import logging

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import RachioZoneFlowCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one attributed-gallons sensor per Rachio zone."""
    coordinator: RachioZoneFlowCoordinator = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        ZoneAttributedGallonsSensor(coordinator, config_entry, zone)
        for zone in coordinator.settings.zones
    )


class ZoneAttributedGallonsSensor(CoordinatorEntity, SensorEntity):
    """Estimated gallons used by one zone in its most recent schedule-run."""

    # A per-run estimate, not a meter total: HA only allows the water device
    # class with total/total_increasing, and those would chart it as a running
    # sum. Measurement without a device class keeps long-term statistics.
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "gal"
    _attr_icon = "mdi:sprinkler-variant"

    def __init__(
        self, coordinator: RachioZoneFlowCoordinator, config_entry: ConfigEntry, zone: int
    ) -> None:
        super().__init__(coordinator)
        self._zone = zone
        self._source_entity_id = coordinator.settings.zones[zone]
        self._reliable = zone not in coordinator.settings.unreliable_zones
        self._attr_name = f"Zone {zone} Last Attributed Gallons"
        # Keep the unique_id and device name stable: existing entity_ids
        # (sensor.rachio_zone_flow_monitor_zone_<n>_...) are derived from them.
        self._attr_unique_id = f"{DOMAIN}_{config_entry.entry_id}_zone_{zone}_attributed_gallons"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, config_entry.entry_id)},
            name="Rachio Zone Flow Monitor",
            manufacturer="Rachio Zone Flow Monitor (derived, informational)",
        )

    @property
    def native_value(self):
        """Return the most recent run's estimated gallons for this zone, or None."""
        data = self.coordinator.data or {}
        zone_data = data.get(self._zone)
        return zone_data.get("gallons") if zone_data else None

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data or {}
        zone_data = data.get(self._zone) or {}
        return {
            "zone_switch_entity_id": self._source_entity_id,
            "run_timestamp": zone_data.get("run_timestamp"),
            "hours_touched": zone_data.get("hours_touched"),
            "shared_with_zones": zone_data.get("shared_with_zones"),
            "reliable": self._reliable,
        }

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success
