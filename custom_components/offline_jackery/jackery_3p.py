# Copyright (C) 2026 Fabian Sauter

"""Local Shelly Pro 3EM to Jackery Smart Meter 3P bridge."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import time

from aiohttp import web
from homeassistant.components import zeroconf
from homeassistant.core import HomeAssistant
from zeroconf import ServiceInfo

from .bridge_listener import listener_for
from .const import LOGGER
from .shelly_reader import BridgeError, ShellyReader, ShellySnapshot, required_number

SERVICE_TYPE_3P = "_jackery_power._tcp.local."
PREFIX_3P = "jackery3p"  # Provisional until compared with a physical meter.
MAX_APP_BIND_KEY = 0x7FFFFFFF
MODEL_CODE_3P = 4003


def normalize_3p_serial(value: str) -> str:
    serial = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{6,15}", serial):
        raise ValueError("3P serial must contain 6-15 letters or digits")
    return serial


def normalize_bind_key(value: str) -> str:
    key = value.strip().upper()
    if not re.fullmatch(r"[0-9A-F]{1,24}", key) or int(key, 16) > MAX_APP_BIND_KEY:
        raise ValueError("3P bind key must fit in a signed 32-bit hexadecimal integer")
    return f"{int(key, 16):08X}"


def jackery_3p_service_info(*, serial: str, bind_key: str, address: str, port: int) -> ServiceInfo:
    """Advertise the app instance name and the firmware's required TXT fields."""
    serial = normalize_3p_serial(serial)
    bind_key = normalize_bind_key(bind_key)
    ip = ipaddress.IPv4Address(address)
    instance = f"{PREFIX_3P}-{serial}-{bind_key}"
    return ServiceInfo(
        SERVICE_TYPE_3P,
        f"{instance}.{SERVICE_TYPE_3P}",
        addresses=[ip.packed],
        port=port,
        properties={"sn": serial, "type": str(MODEL_CODE_3P), "ip": str(ip)},
        server=f"{instance.lower()}.local.",
    )


def jackery_3p_measurement(shelly: dict, *, invert_power: bool = False) -> dict[str, float]:
    """Map the required CT readings without guessing optional energy units."""
    sign = -1 if invert_power else 1
    value = {"power": sign * required_number(shelly, "total_act_power")}
    for index, phase in enumerate("abc", 1):
        value[f"power{index}"] = sign * required_number(shelly, f"{phase}_act_power")
        value[f"volt{index}"] = required_number(shelly, f"{phase}_voltage")
        value[f"curr{index}"] = required_number(shelly, f"{phase}_current")
    return value


class Jackery3PDiscoveryBridge:
    """Advertise and serve the local 3P protocol."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        host: str,
        serial: str,
        bind_key: str,
        port: int,
        advertise_address: str,
        username: str = "admin",
        password: str = "",
        invert_power: bool = False,
    ) -> None:
        self.hass = hass
        self.serial = normalize_3p_serial(serial)
        self.bind_key = normalize_bind_key(bind_key)
        self.port = port
        self.address = str(ipaddress.IPv4Address(advertise_address))
        self.invert_power = invert_power
        self.reader = ShellyReader(hass, host, username, password)
        self.snapshot = ShellySnapshot()
        self._listener = listener_for(hass, port)
        self._route_owner = f"3p:{self.serial}"
        self._routes_claimed = False
        self._task: asyncio.Task[None] | None = None
        self._service: ServiceInfo | None = None
        self._measurement_responses = 0

    async def async_read_shelly(self) -> dict:
        return await self.reader.read()

    async def async_start(self) -> None:
        self.reader.start()
        try:
            await self._listener.claim(
                self._route_owner,
                {("GET", "/device_info"): self._device_info, ("GET", "/api/measurement"): self._measurement},
            )
            self._routes_claimed = True
            self._task = self.hass.async_create_background_task(self._poll(), f"offline_jackery_3p_{self.serial}")
            service = jackery_3p_service_info(serial=self.serial, bind_key=self.bind_key, address=self.address, port=self.port)
            instance = await zeroconf.async_get_async_instance(self.hass)
            # Jackery's published service name contains an underscore after
            # the leading one. Zeroconf accepts that vendor name only when
            # strict DNS-SD service-name validation is disabled.
            announcement = await instance.async_register_service(service, strict=False)
            self._service = service
            await announcement
        except Exception:
            await self.async_stop()
            raise

    async def async_stop(self) -> None:
        try:
            if self._service is not None:
                instance = await zeroconf.async_get_async_instance(self.hass)
                service, self._service = self._service, None
                await (await instance.async_unregister_service(service))
        finally:
            if self._task is not None:
                self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
                self._task = None
            if self._routes_claimed:
                await self._listener.release(self._route_owner)
                self._routes_claimed = False
            await self.reader.close()

    async def _poll(self) -> None:
        while True:
            started = time.monotonic()
            try:
                self.snapshot.record(await self.async_read_shelly())
            except BridgeError as err:
                self.snapshot.error = str(err)
                LOGGER.warning("3P bridge %s: %s", self.serial, err)
            await asyncio.sleep(max(0.0, 1.0 - (time.monotonic() - started)))

    @property
    def diagnostics(self) -> dict:
        """Expose verified state without implying app or SolarVault acceptance."""
        reading, error = self.snapshot.current()
        return {
            "verification_level": "local_protocol",
            "advertised": self._service is not None,
            "shelly_reading_fresh": reading is not None,
            "shelly_error": error,
            "measurement_responses": self._measurement_responses,
        }

    async def _device_info(self, _request: web.Request) -> web.Response:
        """Serve the preliminary device information requested by SolarVault."""
        return web.json_response({"name": "Smart Meter 3P", "type": MODEL_CODE_3P, "sn": self.serial, "version": "0.0.1", "ip": self.address})

    async def _measurement(self, _request: web.Request) -> web.Response:
        """Serve phase and aggregate values from a recent Shelly reading."""
        reading, _ = self.snapshot.current()
        if reading is None:
            return web.json_response({"status": "unavailable"}, status=503, headers={"Cache-Control": "no-store"})
        self._measurement_responses += 1
        return web.json_response(
            jackery_3p_measurement(reading, invert_power=self.invert_power),
            headers={"Cache-Control": "no-store"},
        )
