# Copyright (C) 2026 Fabian Sauter

"""Tests for the Homey Energy Dongle LAN and Bluetooth contracts."""

import asyncio
from itertools import chain, repeat
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientSession, WSCloseCode, WSMsgType

from custom_components.offline_jackery import homey
from custom_components.offline_jackery.bluetooth import SolarVaultClient
from custom_components.offline_jackery.bridge_listener import listener_for
from custom_components.offline_jackery.homey import homey_service_info, homey_telegram
from custom_components.offline_jackery.shelly_reader import BridgeError


def test_homey_advertises_its_websocket_and_serial() -> None:
    service = homey_service_info(serial="DEEF", address="192.0.2.10", port=8080)

    assert service.name == "Homey Energy Dongle DEEF._energydongle._tcp.local."
    assert service.properties[b"p"] == b"/ws"
    assert service.port == 8080
    assert service.parsed_addresses() == ["192.0.2.10"]


@pytest.mark.parametrize(
    ("invert", "imports", "exports"),
    [(False, b"00.000", b"01.234"), (True, b"01.234", b"00.000")],
)
def test_homey_telegram_sends_both_power_directions(
    invert: bool,
    imports: bytes,
    exports: bytes,
) -> None:
    telegram = homey_telegram(
        {"total_act_power": -1234, "total_act": 12345, "total_act_ret": 6789},
        invert_power=invert,
    )

    assert telegram.startswith(b"/XMX5")
    assert b"1-0:1.7.0(" + imports + b"*kW)\r\n" in telegram
    assert b"1-0:2.7.0(" + exports + b"*kW)\r\n" in telegram
    assert b"1-0:1.8.1(000012.345*kWh)\r\n" in telegram
    assert b"1-0:2.8.1(000006.789*kWh)\r\n" in telegram
    data, checksum = telegram.rsplit(b"!", 1)
    # CRC-16/ARC reference implementation, LSB first.
    crc = 0
    for byte in data + b"!":
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    assert int(checksum, 16) == crc


def test_homey_binding_uses_dongle_meter_head_subtype(monkeypatch: pytest.MonkeyPatch) -> None:
    client = SolarVaultClient(None, b"")
    command = AsyncMock(return_value={"smart": [{"deviceSn": "DEEF", "code": 0}]})
    monkeypatch.setattr(client, "_async_command", command)

    asyncio.run(client.async_bind_local_homey_meter("deef"))

    command.assert_awaited_once_with(
        3012,
        108,
        {"smart": [{"deviceSn": "DEEF", "devType": 4, "subType": 3, "scanName": "homey_energy_dongle", "param": 0, "linkType": "", "bindKey": 0}]},
    )


def test_websocket_pushes_new_readings_answers_ping_and_closes_when_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broadcast() -> None:
        pass

    zc = SimpleNamespace(
        async_register_service=AsyncMock(side_effect=lambda _service: broadcast()),
        async_close=AsyncMock(),
    )
    monkeypatch.setattr(homey, "HomeWizardZeroconf", lambda **_kwargs: None)
    monkeypatch.setattr(homey, "AsyncZeroconf", lambda **_kwargs: zc)
    monkeypatch.setattr(homey, "STALE_SECONDS", 0.8)

    async def exercise() -> None:
        hass = SimpleNamespace(data={}, async_create_background_task=lambda coro, _name: asyncio.create_task(coro))
        bridge = homey.HomeyEnergyDongleBridge(hass, host="192.0.2.14", serial="DEEF", advertise_address="127.0.0.1", port=0)
        first = {"total_act_power": 250, "total_act": 12345, "total_act_ret": 6789}
        second = {**first, "total_act_power": -420}
        read = AsyncMock(side_effect=chain((first, second), repeat(BridgeError("Shelly offline"))))
        monkeypatch.setattr(bridge, "async_read_shelly", read)

        def register(_service: object) -> object:
            read.assert_awaited_once()
            return broadcast()

        zc.async_register_service.side_effect = register
        await bridge.async_start()
        try:
            port = listener_for(hass, 0).runner.addresses[0][1]
            async with ClientSession() as session, session.ws_connect(f"http://127.0.0.1:{port}/ws", autoping=False) as ws:
                assert await ws.receive_bytes(timeout=2) == homey_telegram(first)
                await ws.ping(b"jackery")
                pong = await ws.receive(timeout=2)
                assert pong.type == WSMsgType.PONG
                assert pong.data == b"jackery"
                assert await ws.receive_bytes(timeout=2) == homey_telegram(second)
                close = await ws.receive(timeout=2)
                assert close.type == WSMsgType.CLOSE
                assert close.data == WSCloseCode.TRY_AGAIN_LATER
        finally:
            await bridge.async_stop()
        assert listener_for(hass, 0).runner is None

    asyncio.run(exercise())


def test_bridge_does_not_advertise_before_a_valid_shelly_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    zeroconf = AsyncMock()
    monkeypatch.setattr(homey, "AsyncZeroconf", zeroconf)

    async def exercise() -> None:
        hass = SimpleNamespace(data={}, async_create_background_task=lambda coro, _name: asyncio.create_task(coro))
        bridge = homey.HomeyEnergyDongleBridge(hass, host="192.0.2.14", serial="DEEF", advertise_address="127.0.0.1", port=0)
        monkeypatch.setattr(bridge, "async_read_shelly", AsyncMock(side_effect=BridgeError("Shelly offline")))
        monkeypatch.setattr(bridge.reader, "close", AsyncMock())
        with pytest.raises(BridgeError, match="Shelly offline"):
            await bridge.async_start()
        zeroconf.assert_not_called()
        bridge.reader.close.assert_awaited_once()
        assert listener_for(hass, 0).runner is None

    asyncio.run(exercise())
