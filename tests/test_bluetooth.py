# Copyright (C) 2026 Fabian Sauter

"""Tests for Jackery advertisement identification and meter binding."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from custom_components.offline_jackery.bluetooth import (
    SolarVaultClient,
    advertised_serial,
    binding_failures,
    serial_matches,
)


def test_advertised_serial_reconstructs_manufacturer_prefix() -> None:
    # Little-endian 0x5302 => category 2 followed by ASCII "S".
    assert advertised_serial({0x5302: b"V123"}) == "SV123"


def test_advertised_serial_ignores_non_jackery_category() -> None:
    assert advertised_serial({0x5301: b"V123"}) is None


def test_serial_match_is_exact_or_name_fallback() -> None:
    assert serial_matches("SV123", "sv123", None)
    assert serial_matches("SV123", None, "Jackery-SV123")
    assert not serial_matches("SV123", "SV1234", "Jackery")
    assert not serial_matches("SV123", "SV1234", "Jackery-SV1234")


def test_existing_smart_meter_binding_is_idempotent() -> None:
    assert binding_failures([{"deviceSn": "CCCF653ED203", "code": -2}], "CCCF653ED203") == []


def test_other_smart_meter_binding_errors_are_reported() -> None:
    result = [{"deviceSn": "CCCF653ED203", "code": -3}]
    assert binding_failures(result, "CCCF653ED203") == result


def test_3p_binding_selects_aggregate_ct_power(monkeypatch: pytest.MonkeyPatch) -> None:
    client = SolarVaultClient(None, b"")
    command = AsyncMock(return_value={"smart": [{"deviceSn": "abc123def456", "code": -2}]})
    monkeypatch.setattr(client, "_async_command", command)

    asyncio.run(client.async_bind_local_3p_meter("ABC123DEF456", "1234"))

    command.assert_awaited_once_with(
        3012,
        108,
        {"smart": [{"deviceSn": "ABC123DEF456", "devType": 3, "subType": 5, "scanName": "HTO907A", "param": 4, "linkType": "", "bindKey": 0x1234}]},
    )


def test_optional_ble_reads_stay_separate_from_main_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    client = SolarVaultClient(None, b"")

    async def respond(action_id: int, _message_type: int, body: dict) -> dict:
        match action_id:
            case 3011:
                return {"batSoc": 70}
            case 3019:
                return {"soc": 40}
            case 3014:
                assert body == {"devType": 1}
                return {"batteryPacks": [{"deviceSn": "PACK1", "inEgy": 9889}]}
            case 3037:
                assert body == {"devType": 2}
                return {"cts": [{"deviceSn": "CT123", "aPhaseEgy": 26899}], "collectors": [{"deviceSn": "DEEF", "inPw": 14}]}
            case 3032:
                assert body == {"devType": 6}
                raise TimeoutError
            case 3020:
                return {"storm": []}
            case 3006:
                return {"body": [{"deviceSn": "SV123", "versionId": "DIY-032", "status": 0}]}
            case _:
                pytest.fail(f"Unexpected BLE action {action_id}")

    monkeypatch.setattr(client, "_async_command", respond)

    async def exercise() -> None:
        first, second, third, _, fifth = [await client.async_read() for _ in range(5)]
        assert first == {"telemetry": {"batSoc": 70}, "system": {"soc": 40}, "accessories": {"battery": {"PACK1": {"deviceSn": "PACK1", "inEgy": 9889}}}, "weather": []}
        assert second["accessories"]["meter"]["CT123"]["aPhaseEgy"] == 26899
        assert second["accessories"]["meter"]["DEEF"]["inPw"] == 14
        assert "plug" not in third["accessories"]
        assert "plug" not in second["accessories"]
        assert fifth["accessories"]["firmware"]["SV123"]["versionId"] == "DIY-032"

    asyncio.run(exercise())


def test_optional_meter_poll_tolerates_one_miss_and_clears_expired_data(monkeypatch: pytest.MonkeyPatch) -> None:
    client = SolarVaultClient(None, b"")
    meter = {"cts": [{"deviceSn": "METER1", "inPw": 12}]}
    meter_replies = AsyncMock(side_effect=[meter, TimeoutError, TimeoutError, meter, {"cts": []}])

    async def respond(action_id: int, _message_type: int, _body: dict) -> dict:
        return await meter_replies() if action_id == 3037 else {}

    monkeypatch.setattr(client, "_async_command", respond)
    monkeypatch.setattr(client, "_optional_reads", iter([(3037, 110)] * 5))

    async def exercise() -> None:
        readings = [(await client.async_read())["accessories"]["meter"] for _ in range(5)]
        assert readings == [{"METER1": meter["cts"][0]}, {"METER1": meter["cts"][0]}, {}, {"METER1": meter["cts"][0]}, {}]

    asyncio.run(exercise())
