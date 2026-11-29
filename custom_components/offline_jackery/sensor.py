# Copyright (C) 2026 Fabian Sauter

"""Read-only measurements and states returned by the SolarVault BLE interface."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import nested_value, scalar_values
from .data import OfflineJackeryConfigEntry
from .entity import OfflineJackeryEntity
from .telemetry import Field, read_fields

if TYPE_CHECKING:
    from .coordinator import OfflineJackeryDataUpdateCoordinator


async def async_setup_entry(
    _hass: object,
    entry: OfflineJackeryConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add sensors now and when a later response introduces a supported field."""
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    @callback
    def add_missing() -> None:
        paths = read_fields(scalar_values(coordinator.data or {}))
        new_paths = sorted(paths.keys() - known)
        if new_paths:
            known.update(new_paths)
            async_add_entities(OfflineJackerySensor(coordinator, path, paths[path]) for path in new_paths)

    add_missing()
    entry.async_on_unload(coordinator.async_add_listener(add_missing))


class OfflineJackerySensor(OfflineJackeryEntity, SensorEntity):
    """One verified read-only BLE property."""

    def __init__(self, coordinator: OfflineJackeryDataUpdateCoordinator, path: str, field: Field) -> None:
        super().__init__(coordinator)
        self.path = path
        self.field = field
        self._attr_name = field.name
        self._attr_icon = field.icon
        self._set_unique_id(path.replace(".", "_"))
        self._attr_device_class = field.device_class
        self._attr_native_unit_of_measurement = field.unit
        self._attr_state_class = field.state_class
        if field.states is not None:
            self._attr_options = [*field.states.values(), "unknown"]
        if field.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Mark fields unavailable when the corresponding device stops reporting them."""
        return super().available and nested_value(self.coordinator.data, self.path) is not None

    @property
    def native_value(self) -> str | int | float | datetime | None:
        """Decode the latest value according to the documented field metadata."""
        return self.field.decode(nested_value(self.coordinator.data, self.path))

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Explain the wire field and what it measures."""
        return {"protocol_field": self.path, "description": self.field.description}
