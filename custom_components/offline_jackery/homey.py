# Copyright (C) 2026 Fabian Sauter

"""Local Homey Energy Dongle emulation backed by a Shelly Pro 3EM."""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any

from aiohttp import WSCloseCode, web
from homeassistant.core import HomeAssistant
from zeroconf import ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from .bridge import HomeWizardZeroconf
from .bridge_listener import listener_for
from .const import LOGGER
from .shelly_reader import STALE_SECONDS, BridgeError, ShellyReader, required_number

HOMEY_SERVICE_TYPE = "_energydongle._tcp.local."
HOMEY_PATH = "/ws"
HOMEY_POLL_SECONDS = 0.5
HOMEY_SERIAL_LENGTH = 4


def normalize_homey_serial(value: str) -> str:
    """Match the four-character ID copied from the PTR target by BEMS."""
    serial = value.strip().upper()
    if len(serial) != HOMEY_SERIAL_LENGTH or any(char not in "0123456789ABCDEF" for char in serial):
        message = "Homey dongle ID must contain exactly four hexadecimal digits"
        raise ValueError(message)
    return serial


def homey_service_info(*, serial: str, address: str, port: int) -> ServiceInfo:
    """Advertise the exact instance name and WebSocket path used for discovery."""
    serial = normalize_homey_serial(serial)
    return ServiceInfo(
        HOMEY_SERVICE_TYPE,
        f"Homey Energy Dongle {serial}.{HOMEY_SERVICE_TYPE}",
        addresses=[ipaddress.IPv4Address(address).packed],
        port=port,
        properties={"p": HOMEY_PATH, "v": "1"},
        server=f"energydongle-{serial.lower()}.local.",
    )


def homey_telegram(shelly: dict[str, Any], *, invert_power: bool = False) -> bytes:
    """Encode both power directions and the cumulative counters as DSMR."""
    kw = required_number(shelly, "total_act_power") / 1000 * (-1 if invert_power else 1)
    imported = required_number(shelly, "total_act") / 1000
    exported = required_number(shelly, "total_act_ret") / 1000
    body = (f"/XMX5\r\n\r\n1-3:0.2.8(50)\r\n1-0:1.7.0({max(0.0, kw):06.3f}*kW)\r\n1-0:2.7.0({max(0.0, -kw):06.3f}*kW)\r\n1-0:1.8.1({imported:010.3f}*kWh)\r\n1-0:2.8.1({exported:010.3f}*kWh)\r\n!").encode("ascii")
    crc = 0
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return body + f"{crc:04X}\r\n".encode("ascii")


class HomeyEnergyDongleBridge:
    """Push one complete telegram for each successful Shelly sample."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        host: str,
        serial: str,
        port: int,
        advertise_address: str,
        username: str = "admin",
        password: str = "",
        invert_power: bool = False,
    ) -> None:
        self.hass = hass
        self.reader = ShellyReader(hass, host, username, password)
        self.serial = normalize_homey_serial(serial)
        self.address = str(ipaddress.IPv4Address(advertise_address))
        self.port = port
        self.invert_power = invert_power
        self._listener = listener_for(hass, port)
        self._route_owner = f"homey:{self.serial}"
        self._routes_claimed = False
        self._zeroconf: AsyncZeroconf | None = None
        self._task: asyncio.Task[None] | None = None
        self._clients: dict[web.WebSocketResponse, asyncio.Queue[bytes]] = {}
        self._frame: bytes | None = None
        self._updated = 0.0

    async def async_read_shelly(self) -> dict[str, Any]:
        """Read and validate the configured Shelly."""
        return await self.reader.read()

    async def async_start(self) -> None:
        """Serve a fresh first telegram before advertising the WebSocket."""
        self.reader.start()
        try:
            await self._async_update_frame()
            await self._listener.claim(self._route_owner, {("GET", HOMEY_PATH): self._websocket})
            self._routes_claimed = True
            service = homey_service_info(serial=self.serial, address=self.address, port=self.port)
            self._zeroconf = AsyncZeroconf(zc=HomeWizardZeroconf(interfaces=[self.address]))
            self._task = self.hass.async_create_background_task(self._poll(), f"offline_jackery_homey_{self.serial}")
            await (await self._zeroconf.async_register_service(service))
        except Exception, asyncio.CancelledError:
            await self.async_stop()
            raise

    async def async_stop(self) -> None:
        """Withdraw discovery and release the poller, sockets, and HTTP route."""
        try:
            if self._zeroconf is not None:
                instance, self._zeroconf = self._zeroconf, None
                await instance.async_close()
        finally:
            claimed, self._routes_claimed = self._routes_claimed, False
            if self._task is not None:
                self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
                self._task = None
            self._frame = None
            await asyncio.gather(*(ws.close(code=WSCloseCode.GOING_AWAY, drain=False) for ws in tuple(self._clients)))
            if claimed:
                await self._listener.release(self._route_owner)
            await self.reader.close()

    async def _poll(self) -> None:
        loop = asyncio.get_running_loop()
        failed = False
        delay = HOMEY_POLL_SECONDS
        while True:
            await asyncio.sleep(delay)
            started = loop.time()
            try:
                await self._async_update_frame()
            except BridgeError as err:
                if not failed:
                    LOGGER.warning("Homey bridge %s: %s", self.serial, err)
                failed = True
            else:
                failed = False
            delay = max(0.0, HOMEY_POLL_SECONDS - (loop.time() - started))

    async def _async_update_frame(self) -> None:
        frame = homey_telegram(await self.async_read_shelly(), invert_power=self.invert_power)
        self._frame = frame
        self._updated = asyncio.get_running_loop().time()
        for queue in self._clients.values():
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(frame)

    async def _websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(compress=False, max_msg_size=2048, timeout=1)
        await ws.prepare(request)
        if not self._routes_claimed:
            await ws.close(code=WSCloseCode.GOING_AWAY)
            return ws
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=1)
        if self._frame is not None and asyncio.get_running_loop().time() - self._updated < STALE_SECONDS:
            queue.put_nowait(self._frame)
        self._clients[ws] = queue
        receiver = asyncio.create_task(self._receive(ws))
        writer = asyncio.create_task(self._stream(ws, queue))
        try:
            done, _ = await asyncio.wait((receiver, writer), return_when=asyncio.FIRST_COMPLETED)
            if writer in done:
                writer.result()
        finally:
            del self._clients[ws]
            receiver.cancel()
            writer.cancel()
            await asyncio.gather(receiver, writer, return_exceptions=True)
            await ws.close(code=WSCloseCode.TRY_AGAIN_LATER, drain=False)
        return ws

    @staticmethod
    async def _receive(ws: web.WebSocketResponse) -> None:
        async for _ in ws:
            pass  # aiohttp answers control pings and handles disconnects.

    async def _stream(self, ws: web.WebSocketResponse, queue: asyncio.Queue[bytes]) -> None:
        try:
            while True:
                frame = await asyncio.wait_for(queue.get(), STALE_SECONDS)
                await asyncio.wait_for(ws.send_bytes(frame), 2)
        except TimeoutError, ConnectionError:
            return
