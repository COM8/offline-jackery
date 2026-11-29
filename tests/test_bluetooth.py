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
