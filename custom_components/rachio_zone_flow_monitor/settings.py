"""Runtime settings for one Rachio Zone Flow Monitor config entry."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry

from .const import (
    CONF_SCHEDULES,
    CONF_UNRELIABLE_ZONES,
    CONF_WATER_STATISTIC_ID,
    CONF_ZONES,
    DEFAULT_WATER_STATISTIC_ID,
)


@dataclass
class MonitorSettings:
    """Zone/schedule switches and the water statistic for one controller."""

    zones: dict[int, str] = field(default_factory=dict)  # zone number -> switch entity_id
    schedules: dict[str, set[int]] = field(default_factory=dict)  # schedule entity_id -> zones
    unreliable_zones: set[int] = field(default_factory=set)
    water_statistic_id: str = DEFAULT_WATER_STATISTIC_ID

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> MonitorSettings:
        """Build settings from stored config entry values (JSON-shaped)."""
        return cls(
            zones={int(zone): entity_id for zone, entity_id in values.get(CONF_ZONES, {}).items()},
            schedules={
                schedule_id: {int(zone) for zone in zones}
                for schedule_id, zones in values.get(CONF_SCHEDULES, {}).items()
            },
            unreliable_zones={int(zone) for zone in values.get(CONF_UNRELIABLE_ZONES, [])},
            water_statistic_id=values.get(CONF_WATER_STATISTIC_ID) or DEFAULT_WATER_STATISTIC_ID,
        )

    @classmethod
    def from_entry(cls, entry: ConfigEntry) -> MonitorSettings:
        """Build settings from a config entry; options override data."""
        return cls.from_mapping({**entry.data, **entry.options})

    def as_mapping(self) -> dict[str, Any]:
        """Serialize to the JSON-safe shape stored in a config entry."""
        return {
            CONF_ZONES: {str(zone): entity_id for zone, entity_id in sorted(self.zones.items())},
            CONF_SCHEDULES: {
                schedule_id: sorted(zones) for schedule_id, zones in self.schedules.items()
            },
            CONF_UNRELIABLE_ZONES: sorted(self.unreliable_zones),
            CONF_WATER_STATISTIC_ID: self.water_statistic_id,
        }
