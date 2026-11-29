# Copyright (C) 2026 Fabian Sauter

"""Verified writable numeric SolarVault properties."""

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfPower
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import nested_value
from .data import OfflineJackeryConfigEntry
from .entity import OfflineJackeryEntity
from .telemetry import FIELD_METADATA, numeric_value

FEED_IN_LIMIT = "system.maxFeedGrid"


async def async_setup_entry(
    _hass: object,
    entry: OfflineJackeryConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the verified feed-in ceiling control."""
    async_add_entities([OfflineJackeryFeedGridLimit(entry.runtime_data.coordinator)])


class OfflineJackeryFeedGridLimit(OfflineJackeryEntity, NumberEntity):
    """Maximum grid feed-in power accepted by the SolarVault."""

    _attr_name = "Grid export limit"
    _attr_icon = FIELD_METADATA[FEED_IN_LIMIT].icon
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_min_value = 0
    _attr_native_step = 10
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: object) -> None:
        super().__init__(coordinator)
        self._set_unique_id("maximum_grid_feed_in_power")

    @property
    def native_value(self) -> float | None:
        """Return the confirmed configured ceiling."""
        value = numeric_value(nested_value(self.coordinator.data, FEED_IN_LIMIT))
        return float(value) if value is not None else None

    @property
    def native_max_value(self) -> float:
        """Use the maximum output reported by this device."""
        value = numeric_value(nested_value(self.coordinator.data, "system.maxSysOutPw"))
        return float(value) if value is not None and value > 0 else 0

    async def async_set_native_value(self, value: float) -> None:
        """Set a validated feed-in ceiling."""
        await self.coordinator.async_set_feed_grid_limit(int(value))

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Describe the grid feed-in ceiling."""
        return {"protocol_field": FEED_IN_LIMIT, "description": FIELD_METADATA[FEED_IN_LIMIT].description}
