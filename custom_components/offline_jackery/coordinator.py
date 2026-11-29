# Copyright (C) 2026 Fabian Sauter

"""Five-second BLE polling and reconnect management."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import Any

from bleak.exc import BleakError
from homeassistant.components import bluetooth, logbook
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .bluetooth import SolarVaultClient
from .config_flow import CONF_SERIAL_NUMBER
from .const import (
    CONF_SELECTED_BRIDGE_IS_3P,
    CONF_SELECTED_BRIDGE_PROTOCOL,
    CONF_SELECTED_BRIDGE_SERIAL,
    DOMAIN,
    LOGGER,
    MAX_RETRY_INTERVAL_SECONDS,
    PROTOCOL_HOMEWIZARD_P1,
    PROTOCOL_HOMEY,
    PROTOCOL_JACKERY_3P,
    UPDATE_INTERVAL_SECONDS,
    selected_bridge_protocol,
)
from .protocol import ProtocolError, decode_bluetooth_key


class ExponentialBackoff:
    """Binary exponential reconnect schedule capped at 64 seconds."""

    def __init__(self, maximum: int = MAX_RETRY_INTERVAL_SECONDS) -> None:
        self.maximum = maximum
        self.failures = 0
        self.next_retry = 0.0

    def failed(self, now: float) -> int:
        """Record a failure and return its retry delay."""
        delay = min(2**self.failures, self.maximum)
        self.failures += 1
        self.next_retry = now + delay
        return delay

    def ready(self, now: float) -> bool:
        """Return whether another automatic connection may be attempted."""
        return now >= self.next_retry

    def reset(self) -> None:
        """Clear failures after success or an explicit user refresh."""
        self.failures = 0
        self.next_retry = 0.0


class OfflineJackeryDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinate one persistent BLE link and all Home Assistant entities."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        config_entry: ConfigEntry,
        address: str,
        bluetooth_key: str,
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
            always_update=True,
            config_entry=config_entry,
        )
        self.address = address
        self._key = decode_bluetooth_key(bluetooth_key)
        self._client: SolarVaultClient | None = None
        self._backoff = ExponentialBackoff()
        self._connection_active: bool | None = None
        self._ever_connected = False
        self._shutting_down = False
        self._meter_selection_lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        """Return whether the GATT connection is currently active."""
        return self._client is not None and self._client.is_connected

    def _disconnected(self) -> None:
        """Log unsolicited disconnects; the next update creates a fresh client."""
        LOGGER.info(
            "Jackery device %s disconnected; reconnect will be scheduled",
            self.address,
        )
        if not self._shutting_down:
            self._record_connection(False)

    def _record_connection(self, connected: bool) -> None:
        """Write one activity entry per Bluetooth state transition."""
        if self._connection_active is connected:
            return
        self._connection_active = connected
        if connected:
            message = "Bluetooth reconnected." if self._ever_connected else "Bluetooth connected."
            self._ever_connected = True
        else:
            message = "Bluetooth connection failed; reconnect will be attempted."
        logbook.async_log_entry(self.hass, "Offline Jackery", message, domain=DOMAIN)

    async def _async_connect(self) -> SolarVaultClient:
        """Resolve the best HA adapter/proxy and create a fresh Bleak client."""
        device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
        if device is None:
            raise ConnectionError("No connectable adapter can currently reach the device")
        client = SolarVaultClient(
            device,
            self._key,
            disconnected_callback=self._disconnected,
        )
        await client.async_connect()
        self._client = client
        self._record_connection(True)
        return client

    async def _async_update_data(self) -> dict[str, Any]:
        """Connect if needed and read a full local snapshot."""
        now = time.monotonic()
        if not self._backoff.ready(now):
            remaining = max(1, round(self._backoff.next_retry - now))
            error_message = f"Bluetooth reconnect waiting for backoff ({remaining}s)"
            raise UpdateFailed(error_message)
        try:
            client = self._client if self.connected else await self._async_connect()
            data = await client.async_read()
        except (
            BleakError,
            ConnectionError,
            TimeoutError,
            RuntimeError,
            ProtocolError,
        ) as err:
            self._record_connection(False)
            if self._client is not None:
                await self._client.async_disconnect()
                self._client = None
            delay = self._backoff.failed(time.monotonic())
            LOGGER.warning(
                "Jackery Bluetooth update failed; retrying in %s seconds: %s",
                delay,
                err,
            )
            error_message = f"Bluetooth update failed: {err}"
            raise UpdateFailed(error_message) from err
        if self._backoff.failures:
            LOGGER.info("Jackery Bluetooth connection recovered")
        self._backoff.reset()
        data["telemetry"]["deviceSn"] = self.config_entry.data[CONF_SERIAL_NUMBER]
        return data

    async def async_force_refresh(self) -> None:
        """Bypass reconnect backoff for an explicit user request."""
        self._backoff.reset()
        await self.async_request_refresh()

    async def async_read_ota_versions(self) -> list[dict[str, Any]]:
        """Read installed module versions over the managed Bluetooth connection."""
        if not self.connected:
            await self.async_force_refresh()
        client = self._client
        if client is None or not client.is_connected:
            raise ServiceValidationError("SolarVault must be reachable over Bluetooth to look up firmware downloads")
        try:
            return await client.async_read_ota_versions()
        except (BleakError, ConnectionError, TimeoutError, RuntimeError) as err:
            raise ServiceValidationError("Could not read the SolarVault's installed module versions over Bluetooth") from err

    async def async_set_eps(self, enabled: bool) -> None:
        """Write EPS state and refresh all related entities."""
        if not self.connected or self._client is None:
            await self.async_force_refresh()
        if self._client is None:
            raise ConnectionError("Jackery device is unavailable")
        await self._client.async_set_eps(enabled)
        await asyncio.sleep(0.2)
        await self.async_force_refresh()

    async def async_set_follow_meter(self, enabled: bool) -> None:
        """Write smart-meter following state and refresh."""
        if not self.connected or self._client is None:
            await self.async_force_refresh()
        if self._client is None:
            raise ConnectionError("Jackery device is unavailable")
        await self._client.async_set_follow_meter(enabled)
        await asyncio.sleep(0.2)
        await self.async_force_refresh()

    async def async_set_feed_grid_limit(self, power_w: int) -> None:
        """Validate and write the grid feed-in ceiling."""
        maximum = nested_value(self.data, "system.maxSysOutPw")
        if not isinstance(maximum, int) or maximum <= 0:
            raise ValueError("Device did not report its maximum system output")
        if power_w < 0 or power_w > maximum or power_w % 10:
            error_message: str = f"Feed-in limit must be 0-{maximum} W in 10 W steps"
            raise ValueError(error_message)
        if not self.connected or self._client is None:
            await self.async_force_refresh()
        if self._client is None:
            raise ConnectionError("Jackery device is unavailable")
        await self._client.async_set_feed_grid_limit(power_w)
        await asyncio.sleep(0.2)
        await self.async_force_refresh()

    async def async_bind_local_p1_meter(self, serial: str) -> None:
        """Bind one configured local P1 bridge over BLE."""
        if not self.connected or self._client is None:
            await self.async_force_refresh()
        if self._client is None:
            raise ConnectionError("Jackery device is unavailable")
        await self._client.async_bind_local_p1_meter(serial)
        await asyncio.sleep(0.2)
        await self.async_force_refresh()

    async def async_select_meter_bridge(
        self,
        serial: str | None,
        *,
        protocol: str | None = None,
        bind_key: str | None = None,
    ) -> None:
        """Select a local bridge or return to the device's other meter setup."""
        if protocol is None:
            protocol = PROTOCOL_JACKERY_3P if bind_key is not None else PROTOCOL_HOMEWIZARD_P1
        if protocol == PROTOCOL_JACKERY_3P and bind_key is None:
            message = "A Smart Meter 3P selection requires its bind key"
            raise ValueError(message)
        async with self._meter_selection_lock:
            options = self.config_entry.options
            previous = options.get(CONF_SELECTED_BRIDGE_SERIAL)
            previous_protocol = selected_bridge_protocol(options)
            if (previous, previous_protocol) == (serial, protocol):
                await self.async_set_follow_meter(True)
                return
            if not self.connected:
                await self.async_force_refresh()
            client = self._client
            if client is None:
                raise ConnectionError("Jackery device is unavailable")

            if previous:
                unbind = {
                    PROTOCOL_HOMEWIZARD_P1: client.async_unbind_local_p1_meter,
                    PROTOCOL_HOMEY: client.async_unbind_local_homey_meter,
                    PROTOCOL_JACKERY_3P: client.async_unbind_local_3p_meter,
                }[previous_protocol]
                await unbind(previous)
                self._store_selected_bridge(None)
            if serial:
                if protocol == PROTOCOL_HOMEY:
                    await client.async_bind_local_homey_meter(serial)
                elif bind_key is not None:
                    await client.async_bind_local_3p_meter(serial, bind_key)
                else:
                    await client.async_bind_local_p1_meter(serial)
                self._store_selected_bridge(serial, protocol=protocol)
            await client.async_set_follow_meter(True)
            await asyncio.sleep(0.2)
            await self.async_force_refresh()

    def _store_selected_bridge(self, serial: str | None, *, protocol: str = PROTOCOL_HOMEWIZARD_P1) -> None:
        """Persist the local bridge that this integration bound."""
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            options={
                **self.config_entry.options,
                CONF_SELECTED_BRIDGE_SERIAL: serial,
                CONF_SELECTED_BRIDGE_IS_3P: protocol == PROTOCOL_JACKERY_3P,
                CONF_SELECTED_BRIDGE_PROTOCOL: protocol,
            },
        )

    async def async_shutdown(self) -> None:
        """Release the GATT connection during unload."""
        self._shutting_down = True
        if self._client is not None:
            await self._client.async_disconnect()
            self._client = None


def nested_value(data: object, path: str) -> object | None:
    """Read a dot-separated dictionary/list path."""
    current = data
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
    return current


def scalar_values(value: object, prefix: str = "") -> dict[str, str | int | float | bool]:
    """Flatten every scalar BLE property, including list members."""
    result: dict[str, str | int | float | bool] = {}
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            result.update(scalar_values(item, path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            path = f"{prefix}.{index}" if prefix else str(index)
            result.update(scalar_values(item, path))
    elif isinstance(value, (str, int, float, bool)):
        result[prefix] = value
    return result
