# Copyright (C) 2026 Fabian Sauter

"""Web UI selection of a SolarVault smart-meter source."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .config_flow import (
    CONF_3P_BIND_KEY,
    CONF_BRIDGE_PROTOCOL,
    CONF_BRIDGE_SERIAL,
    CONF_ENTRY_TYPE,
    ENTRY_TYPE_BRIDGE,
)
from .const import CONF_SELECTED_BRIDGE_SERIAL, DOMAIN, PROTOCOL_HOMEWIZARD_P1, PROTOCOL_JACKERY_3P, selected_bridge_protocol
from .coordinator import OfflineJackeryDataUpdateCoordinator
from .data import OfflineJackeryConfigEntry
from .entity import OfflineJackeryEntity

CURRENT_CONFIGURATION = "Current meter configuration (for example online Shelly)"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OfflineJackeryConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the smart-meter source selector."""
    async_add_entities([OfflineJackeryMeterSourceSelect(hass, entry.runtime_data.coordinator)])


class OfflineJackeryMeterSourceSelect(OfflineJackeryEntity, SelectEntity):
    """Choose one configured local bridge or retain other meter bindings."""

    _attr_name = "Smart-meter source"
    _attr_icon = "mdi:meter-electric"

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: OfflineJackeryDataUpdateCoordinator,
    ) -> None:
        super().__init__(coordinator)
        self._hass = hass
        self._set_unique_id("smart_meter_source")

    def _bridges(self) -> dict[str, ConfigEntry]:
        """Return loaded bridges by display label."""
        bridges: dict[str, ConfigEntry] = {}
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            if entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_BRIDGE or entry.state is not ConfigEntryState.LOADED:
                continue
            serial = entry.data[CONF_BRIDGE_SERIAL]
            label = f"{entry.title} · {serial[-6:]}"
            bridges[label] = entry
        return bridges

    @property
    def options(self) -> list[str]:
        """List the fallback and every currently loaded local bridge."""
        return [CURRENT_CONFIGURATION, *self._bridges()]

    @property
    def current_option(self) -> str:
        """Return the selected bridge label or the non-local fallback."""
        options = self.coordinator.config_entry.options
        selected = options.get(CONF_SELECTED_BRIDGE_SERIAL)
        if selected:
            protocol = selected_bridge_protocol(options)
            for label, entry in self._bridges().items():
                if entry.data[CONF_BRIDGE_SERIAL] == selected and entry.data.get(CONF_BRIDGE_PROTOCOL, PROTOCOL_HOMEWIZARD_P1) == protocol:
                    return label
        return CURRENT_CONFIGURATION

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Explain the local meter preference."""
        return {"description": "Selects the local meter bridge to bind over Bluetooth for power following, or leaves meter selection to the SolarVault's existing configuration."}

    async def async_select_option(self, option: str) -> None:
        """Apply the selected source and enable meter following."""
        bridges = self._bridges()
        if option != CURRENT_CONFIGURATION and option not in bridges:
            message: str = f"Unknown or unloaded local bridge: {option}"
            raise ValueError(message)
        entry = bridges.get(option)
        if entry is None:
            await self.coordinator.async_select_meter_bridge(None)
        else:
            protocol = entry.data.get(CONF_BRIDGE_PROTOCOL, PROTOCOL_HOMEWIZARD_P1)
            bind_key = entry.data[CONF_3P_BIND_KEY] if protocol == PROTOCOL_JACKERY_3P else None
            await self.coordinator.async_select_meter_bridge(entry.data[CONF_BRIDGE_SERIAL], protocol=protocol, bind_key=bind_key)
