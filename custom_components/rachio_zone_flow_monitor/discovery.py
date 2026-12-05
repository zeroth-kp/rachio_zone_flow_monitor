"""Discovery helpers for the Rachio Zone Flow Monitor.

Finds a Rachio controller's zone and schedule switches in the entity
registry, and suggests a schedule -> zone mapping from recorder history.
Rachio's API knows which zones each schedule runs, but the core `rachio`
integration doesn't expose that, so the mapping is either inferred from
past runs or picked by the user.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import RACHIO_DOMAIN, RACHIO_ZONE_NUMBER_ATTR

_LOGGER = logging.getLogger(__name__)

# Zone switch names from the Rachio integration end in "(<zone number>)".
_ZONE_NUMBER_SUFFIX = re.compile(r"\((\d+)\)\s*$")


@dataclass
class ControllerSwitches:
    """The zone and schedule switches found for one Rachio controller."""

    zones: dict[int, str] = field(default_factory=dict)  # zone number -> entity_id
    zone_names: dict[int, str] = field(default_factory=dict)  # zone number -> display name
    schedules: dict[str, str] = field(default_factory=dict)  # entity_id -> display name


def _zone_number(hass: HomeAssistant, entry: er.RegistryEntry) -> int | None:
    """Return a zone switch's zone number, from its state or its name."""
    state = hass.states.get(entry.entity_id)
    if state is not None:
        value = state.attributes.get(RACHIO_ZONE_NUMBER_ATTR)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    # The state may not exist yet (Rachio still starting); fall back to the
    # "(N)" suffix the integration appends to zone names.
    for name in (entry.original_name, entry.name):
        if name and (match := _ZONE_NUMBER_SUFFIX.search(name)):
            return int(match.group(1))
    return None


def discover_controller_switches(hass: HomeAssistant, device_id: str) -> ControllerSwitches:
    """Find the enabled zone and schedule switches belonging to a Rachio controller."""
    ent_reg = er.async_get(hass)
    found = ControllerSwitches()
    for entry in er.async_entries_for_device(ent_reg, device_id):
        if entry.domain != "switch" or entry.platform != RACHIO_DOMAIN or entry.disabled_by:
            continue
        unique_id = entry.unique_id or ""
        name = entry.name or entry.original_name or entry.entity_id
        if "-zone-" in unique_id:
            number = _zone_number(hass, entry)
            if number is None:
                _LOGGER.warning("Skipping zone switch %s: no zone number found", entry.entity_id)
                continue
            found.zones[number] = entry.entity_id
            found.zone_names[number] = name
        elif "-schedule-" in unique_id:
            found.schedules[entry.entity_id] = name
    found.zones = dict(sorted(found.zones.items()))
    return found


def find_controllers(hass: HomeAssistant) -> list[str]:
    """Return the device ids of Rachio devices that have enabled zone switches."""
    controllers: list[str] = []
    for entry in er.async_get(hass).entities.values():
        if (
            entry.domain == "switch"
            and entry.platform == RACHIO_DOMAIN
            and not entry.disabled_by
            and entry.device_id
            and "-zone-" in (entry.unique_id or "")
            and entry.device_id not in controllers
        ):
            controllers.append(entry.device_id)
    return controllers


def infer_schedule_zones_from_events(
    events: Iterable[tuple[datetime, str, str]],
    schedule_ids: Iterable[str],
    entity_to_zone: dict[str, int],
) -> dict[str, set[int]]:
    """Map each schedule to the zones that turned on while it was running.

    `events` are (timestamp, entity_id, state) tuples. A controller runs one
    schedule (and one valve) at a time, so a zone that switches on while a
    schedule switch is on belongs to that schedule.
    """
    schedule_set = set(schedule_ids)
    mapping: dict[str, set[int]] = {schedule_id: set() for schedule_id in schedule_set}
    running: str | None = None
    last_state: dict[str, str] = {}
    for _, entity_id, state in sorted(events, key=lambda e: e[0]):
        previous = last_state.get(entity_id)
        last_state[entity_id] = state
        if entity_id in schedule_set:
            if state == "on":
                running = entity_id
            elif running == entity_id:
                running = None
            continue
        zone = entity_to_zone.get(entity_id)
        if zone is not None and running and state == "on" and previous != "on":
            mapping[running].add(zone)
    return mapping


async def async_infer_schedule_zones(
    hass: HomeAssistant,
    zones: dict[int, str],
    schedule_ids: Iterable[str],
    start: datetime,
) -> dict[str, set[int]]:
    """Suggest a schedule -> zone mapping from recorder history since `start`."""
    schedule_ids = list(schedule_ids)
    entity_ids = schedule_ids + list(zones.values())
    if not entity_ids:
        return {}
    history = await get_instance(hass).async_add_executor_job(
        get_significant_states,
        hass,
        start,
        None,
        entity_ids,
        None,  # filters
        True,  # include_start_time_state
        False,  # significant_changes_only
    )
    events = [
        (state.last_changed, entity_id, state.state)
        for entity_id, states in (history or {}).items()
        for state in states
        if state.state not in ("unknown", "unavailable")
    ]
    entity_to_zone = {entity_id: zone for zone, entity_id in zones.items()}
    return infer_schedule_zones_from_events(events, schedule_ids, entity_to_zone)
