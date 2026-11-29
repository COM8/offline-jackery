# Copyright (C) 2026 Fabian Sauter

"""Manual refresh action for Offline Jackery."""

from homeassistant.components import logbook
from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .data import OfflineJackeryConfigEntry
from .entity import OfflineJackeryEntity


async def async_setup_entry(
    _hass: object,
    entry: OfflineJackeryConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the immediate local refresh action."""
    async_add_entities([OfflineJackeryRefreshButton(entry.runtime_data.coordinator)])


class OfflineJackeryRefreshButton(OfflineJackeryEntity, ButtonEntity):
    """Request an immediate status read, bypassing reconnect backoff."""

    _attr_name = "Refresh status"
    _attr_device_class = ButtonDeviceClass.UPDATE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: object) -> None:
        super().__init__(coordinator)
        self._set_unique_id("refresh_status")

    async def async_press(self) -> None:
        """Bypass reconnect backoff and request status now."""
        logbook.async_log_entry(
            self.hass,
            "Offline Jackery",
            "Manual status refresh requested.",
            domain=DOMAIN,
            entity_id=self.entity_id,
        )
        await self.coordinator.async_force_refresh()

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Explain what an immediate refresh does."""
        return {"description": "Requests an immediate Bluetooth status update from the SolarVault."}
