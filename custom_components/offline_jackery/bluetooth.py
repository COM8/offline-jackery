# Copyright (C) 2026 Fabian Sauter

"""Bluetooth discovery helpers and an async SolarVault connection."""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Callable
from itertools import cycle
from typing import Any

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak_retry_connector import establish_connection

from .bridge import normalize_serial
from .homey import normalize_homey_serial
from .jackery_3p import normalize_3p_serial, normalize_bind_key
from .protocol import (
    JACKERY_SERVICE_UUID,
    NOTIFY_CHARACTERISTIC_UUID,
    READ_OTA_VERSIONS,
    WRITE_CHARACTERISTIC_UUID,
    PageAssembler,
    ProtocolError,
    build_command_pages,
    decrypt_packet,
    parse_response_page,
)
from .telemetry import ACCESSORY_ID

LOGGER = logging.getLogger(__name__)

READ_DEVICE = (3011, 106)
READ_SYSTEM = (3019, 120)
READ_BATTERY_PACKS = (3014, 110)
READ_METERS = (3037, 110)
READ_SMART_PLUGS = (3032, 110)
READ_WEATHER_PLANS = (3020, 23)
OPTIONAL_READ_TIMEOUT = 2.0
SET_EPS = (3022, 107)
SET_FEED_GRID_LIMIT = (3029, 121)
SET_FOLLOW_METER = (3044, 121)
BIND_SMART_METER = (3012, 108)
UNBIND_SMART_METER = (3013, 109)
ALREADY_BOUND = -2
GUID_ADVERTISEMENT_LENGTH = 14
GUID_SERIAL_MIN_LENGTH = 8
KEY_SERIAL_END = 15
KEY_GUID_END = 12


def binding_failures(results: object, serial: str) -> list[dict[str, Any]]:
    """Return actual binding failures, treating an existing binding as success."""
    if not isinstance(results, list):
        return []
    failures: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict) or item.get("code", 0) == 0:
            continue
        item_serial = item.get("deviceSn")
        if item.get("code") == ALREADY_BOUND and isinstance(item_serial, str):
            if item_serial.strip().upper() == serial:
                continue
            try:
                if normalize_serial(item_serial) == serial:
                    continue
            except ValueError:
                pass
        failures.append(item)
    return failures


def advertised_serial(manufacturer_data: dict[int, bytes], *, include_accessories: bool = True) -> str | None:
    """
    Decode the plain serial carried in Jackery manufacturer data.

    Android reconstructs the little-endian two-byte manufacturer identifier,
    treats its first byte as a category, and appends the remaining byte to the
    manufacturer payload. Categories 2 and 9 are Jackery devices/accessories.
    """
    categories = (2, 9) if include_accessories else (2,)
    for company_id, value in manufacturer_data.items():
        prefix = company_id.to_bytes(2, "little", signed=False)
        if prefix[0] not in categories:
            continue
        try:
            serial = (prefix[1:] + bytes(value)).decode("ascii").strip("\x00")
        except UnicodeDecodeError:
            continue
        if serial:
            return serial
    return None


def advertised_guuid(service_data: dict[str, bytes], serial: str | None) -> str | None:
    """Decode the device GUID from Jackery's BDEE service advertisement."""
    if not serial:
        return None
    payload = next(
        (value for uuid, value in service_data.items() if uuid.lower() in {"bdee", "0000bdee-0000-1000-8000-00805f9b34fb"}),
        None,
    )
    if payload is None or len(payload) != GUID_ADVERTISEMENT_LENGTH or len(serial) < GUID_SERIAL_MIN_LENGTH:
        return None

    # The app applies RC4 with the serial-derived key, validates the trailing
    # Modbus CRC, then XOR-decodes the payload. Keep the decoded GUID as hex,
    # matching the byte representation used by the app's key lookup.
    key = (serial[:3] + serial[-5:] + "LYx*G!6u9#").encode()
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) & 0xFF
        state[i], state[j] = state[j], state[i]
    i = j = 0
    decoded = bytearray()
    for value in payload:
        i = (i + 1) & 0xFF
        j = (j + state[i]) & 0xFF
        state[i], state[j] = state[j], state[i]
        decoded.append(value ^ state[(state[i] + state[j]) & 0xFF])

    data, checksum = decoded[:-2], decoded[-2:]
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    if bytes((crc & 0xFF, crc >> 8)) != checksum:
        return None

    xor = data[-1]
    identity = bytes(value ^ xor for value in data[:-1])
    return identity[2:8].hex()


def advertised_bluetooth_key(serial: str | None, guuid: str | None) -> str | None:
    """Assemble the 16-byte AES key observed in SolarVault 3 Pro firmware."""
    if serial is None or guuid is None or len(serial) < KEY_SERIAL_END or len(guuid) < KEY_GUID_END:
        return None
    key = (serial[:4] + serial[11:KEY_SERIAL_END]).lower() + guuid[4:KEY_GUID_END].lower()
    return base64.b64encode(key.encode("ascii")).decode("ascii")


def is_jackery(service_uuids: list[str] | tuple[str, ...]) -> bool:
    """Return whether an advertisement exposes Jackery's GATT service."""
    return JACKERY_SERVICE_UUID in {value.lower() for value in service_uuids}


def serial_matches(expected: str, advertised: str | None, name: str | None) -> bool:
    """Use the advertised serial when present and fall back to the local name."""
    wanted = expected.strip().casefold()
    if advertised:
        return bool(wanted and advertised.strip().casefold() == wanted)
    return bool(wanted and name and wanted in name.casefold())


def devices_by_serial(records: object) -> dict[str, dict[str, Any]]:
    """Index child telemetry by its device identifier, independent of report order."""
    if not isinstance(records, list):
        return {}
    return {serial: item for item in records if isinstance(item, dict) and isinstance(serial := item.get("deviceSn"), str) and ACCESSORY_ID.fullmatch(serial)}


class SolarVaultClient:
    """One serialized, reconnectable SolarVault BLE command connection."""

    def __init__(
        self,
        device: BLEDevice,
        key: bytes,
        *,
        timeout: float = 10.0,
        disconnected_callback: Callable[[], None] | None = None,
    ) -> None:
        self.device = device
        self._key = key
        self._timeout = timeout
        self._external_disconnect = disconnected_callback
        self._client: BleakClient | None = None
        self._assembler = PageAssembler()
        self._pending: dict[tuple[int, int], asyncio.Future[dict[str, Any]]] = {}
        self._command_lock = asyncio.Lock()
        self._write_characteristic: BleakGATTCharacteristic | None = None
        self._optional_reads = cycle((READ_BATTERY_PACKS, READ_METERS, READ_SMART_PLUGS, READ_WEATHER_PLANS, READ_OTA_VERSIONS))
        self._missed_optional_reads: set[tuple[int, int]] = set()
        self._accessories: dict[str, dict[str, Any]] = {}
        self._weather: list[dict[str, Any]] = []

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def async_connect(self) -> None:
        """Connect and subscribe to encrypted notifications."""
        if self.is_connected:
            return
        # Home Assistant recommends the retry connector for transient BlueZ and
        # proxy failures. A fresh BleakClient is created for every connection;
        # this SolarVaultClient instance is never reused after disconnect.
        self._client = await establish_connection(
            BleakClient,
            self.device,
            self.device.name or "Jackery device",
            disconnected_callback=self._on_disconnect,
        )
        self._write_characteristic = self._client.services.get_characteristic(WRITE_CHARACTERISTIC_UUID)
        notify = self._client.services.get_characteristic(NOTIFY_CHARACTERISTIC_UUID)
        if self._write_characteristic is None or notify is None:
            await self._client.disconnect()
            raise ConnectionError("Device does not expose the Jackery characteristics")
        await self._client.start_notify(notify, self._on_notification)
        LOGGER.info("Connected to Jackery device at %s", self.device.address)

    async def async_disconnect(self) -> None:
        """Disconnect without failing if the link has already gone away."""
        if self.is_connected and self._client is not None:
            await self._client.disconnect()

    def _on_disconnect(self, _client: BleakClient) -> None:
        error = ConnectionError("Jackery Bluetooth connection closed")
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
        self._pending.clear()
        self._write_characteristic = None
        self._client = None
        LOGGER.warning("Jackery Bluetooth connection closed")
        if self._external_disconnect:
            self._external_disconnect()

    def _on_notification(self, _characteristic: BleakGATTCharacteristic, encrypted: bytearray) -> None:
        try:
            page = parse_response_page(decrypt_packet(bytes(encrypted), self._key))
        except ProtocolError as err:
            LOGGER.debug("Ignored invalid Jackery notification: %s", err)
            return
        future = self._pending.get((page.action_id, page.message_type))
        if future is None or future.done():
            return
        try:
            body = self._assembler.add(page)
        except ProtocolError as err:
            future.set_exception(err)
            return
        if body is not None:
            future.set_result({"code": page.code, "body": body})

    async def _async_command(self, action_id: int, message_type: int, body: dict[str, Any]) -> dict[str, Any]:
        async with self._command_lock:
            if not self.is_connected or self._client is None or self._write_characteristic is None:
                raise ConnectionError("Jackery device is not connected")
            future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            command = (action_id, message_type)
            self._pending[command] = future
            try:
                for page in build_command_pages(
                    action_id=action_id,
                    message_type=message_type,
                    body=body,
                    key=self._key,
                ):
                    await self._client.write_gatt_char(self._write_characteristic, page, response=False)
                response = await asyncio.wait_for(future, self._timeout)
            finally:
                self._pending.pop(command, None)
                self._assembler.discard(*command)
            if response["code"] != 0:
                error_message = f"Jackery rejected action {action_id} with code {response['code']}"
                raise RuntimeError(error_message)
            return response["body"]

    async def async_read(self) -> dict[str, Any]:
        """Read the main device and system, plus one rotation of optional telemetry."""
        telemetry = await self._async_command(*READ_DEVICE, {})
        system = await self._async_command(*READ_SYSTEM, {})
        await self._async_read_optional()
        return {"telemetry": telemetry, "system": system, "accessories": dict(self._accessories), "weather": self._weather}

    async def _async_read_optional(self) -> None:
        command = next(self._optional_reads)
        if command == READ_OTA_VERSIONS and "firmware" in self._accessories:
            return
        query = {
            READ_BATTERY_PACKS: (1, "batteryPacks", "battery"),
            READ_METERS: (2, "cts", "meter"),
            READ_SMART_PLUGS: (6, "plugs", "plug"),
        }.get(command)
        try:
            async with asyncio.timeout(OPTIONAL_READ_TIMEOUT):
                response = await self._async_command(*command, {"devType": query[0]} if query else {})
        except (TimeoutError, RuntimeError) as err:
            LOGGER.debug("Optional SolarVault BLE action %s failed: %s", command[0], err)
            if command not in self._missed_optional_reads:
                self._missed_optional_reads.add(command)
                return
            # Expire cached readings after a second consecutive missed poll.
            response = {}
        else:
            self._missed_optional_reads.discard(command)
        body = response.get("body", response)
        if query is not None:
            _, collection, group = query
            records = body if isinstance(body, dict) else {}
            devices = devices_by_serial(records.get(collection))
            if command == READ_METERS:
                devices.update(devices_by_serial(records.get("collectors")))
            self._accessories[group] = devices
        elif command == READ_OTA_VERSIONS:
            if versions := devices_by_serial(body):
                self._accessories["firmware"] = versions
        else:
            plans = body.get("storm") if isinstance(body, dict) else None
            self._weather = [plan for plan in plans if isinstance(plan, dict)] if isinstance(plans, list) else []

    async def async_read_ota_versions(self) -> list[dict[str, Any]]:
        """Read the device and module versions used by Jackery's OTA lookup."""
        response = await self._async_command(*READ_OTA_VERSIONS, {})
        versions = response.get("body")
        if not isinstance(versions, list) or not versions or not all(isinstance(item, dict) for item in versions):
            raise ProtocolError("SolarVault returned an invalid OTA module version list")
        return versions

    async def async_set_eps(self, enabled: bool) -> None:
        """Enable or disable the Off-grid/EPS output."""
        await self._async_command(*SET_EPS, {"swEps": int(enabled)})

    async def async_set_follow_meter(self, enabled: bool) -> None:
        """Enable or disable smart-meter power following."""
        await self._async_command(*SET_FOLLOW_METER, {"isFollowMeterPw": int(enabled)})

    async def async_set_feed_grid_limit(self, power_w: int) -> None:
        """Set the configured grid feed-in ceiling in watts."""
        await self._async_command(*SET_FEED_GRID_LIMIT, {"maxFeedGrid": power_w})

    async def async_bind_local_p1_meter(self, serial: str) -> None:
        """Bind a locally advertised HomeWizard-compatible meter."""
        await self._async_bind_local_meter(normalize_serial(serial), device_type=4, subtype=5, name="p1meter", phase=0, bind_key=0)

    async def async_bind_local_homey_meter(self, serial: str) -> None:
        """Bind an Energy Dongle using its four-character discovery ID."""
        await self._async_bind_local_meter(
            normalize_homey_serial(serial),
            device_type=4,
            subtype=3,
            name="homey_energy_dongle",
            phase=0,
            bind_key=0,
        )

    async def async_bind_local_3p_meter(self, serial: str, bind_key: str) -> None:
        """Bind a CT meter using aggregate power from all three phases."""
        await self._async_bind_local_meter(
            normalize_3p_serial(serial),
            device_type=3,
            subtype=5,
            name="HTO907A",
            phase=4,
            bind_key=int(normalize_bind_key(bind_key), 16),
        )

    async def _async_bind_local_meter(self, serial: str, *, device_type: int, subtype: int, name: str, phase: int, bind_key: int) -> None:
        response = await self._async_command(
            *BIND_SMART_METER,
            {"smart": [{"deviceSn": serial, "devType": device_type, "subType": subtype, "scanName": name, "param": phase, "linkType": "", "bindKey": bind_key}]},
        )
        results = response.get("smart")
        failed = binding_failures(results, serial)
        if failed:
            error_message = f"Smart-meter binding failed: {failed}"
            raise RuntimeError(error_message)
        if isinstance(results, list) and any(isinstance(item, dict) and item.get("code") == ALREADY_BOUND for item in results):
            LOGGER.info("Smart meter %s was already bound; continuing with meter following", serial)

    async def async_unbind_local_p1_meter(self, serial: str) -> None:
        """Unbind one local HomeWizard-compatible meter by serial."""
        await self._async_command(*UNBIND_SMART_METER, {"deviceSn": normalize_serial(serial)})

    async def async_unbind_local_homey_meter(self, serial: str) -> None:
        """Unbind a Homey dongle by its discovery ID."""
        await self._async_command(*UNBIND_SMART_METER, {"deviceSn": normalize_homey_serial(serial)})

    async def async_unbind_local_3p_meter(self, serial: str) -> None:
        """Unbind one local CT meter by serial."""
        await self._async_command(*UNBIND_SMART_METER, {"deviceSn": normalize_3p_serial(serial)})
