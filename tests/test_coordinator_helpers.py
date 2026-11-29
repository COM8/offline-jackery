# Copyright (C) 2026 Fabian Sauter

"""Pure tests for reconnect scheduling and telemetry flattening."""

import asyncio
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

from custom_components.offline_jackery.const import CONF_SELECTED_BRIDGE_IS_3P, CONF_SELECTED_BRIDGE_SERIAL, PROTOCOL_HOMEY
from custom_components.offline_jackery.coordinator import (
    ExponentialBackoff,
    OfflineJackeryDataUpdateCoordinator,
    scalar_values,
)


def test_binary_exponential_backoff_caps_at_64_seconds() -> None:
    backoff = ExponentialBackoff()
    assert [backoff.failed(0) for _ in range(9)] == [1, 2, 4, 8, 16, 32, 64, 64, 64]
    assert not backoff.ready(63)
    assert backoff.ready(64)
    backoff.reset()
    assert backoff.failures == 0


def test_scalar_values_includes_nested_objects_and_lists() -> None:
    assert scalar_values({"telemetry": {"pv": [{"power": 123}], "online": True}}) == {
        "telemetry.pv.0.power": 123,
        "telemetry.online": True,
    }


def test_switching_meter_protocol_unbinds_the_previously_selected_bridge() -> None:
    async def exercise() -> None:
        serial = "AABBCCDDEEFF"
        client = AsyncMock()
        entry = SimpleNamespace(options={CONF_SELECTED_BRIDGE_SERIAL: serial, CONF_SELECTED_BRIDGE_IS_3P: True})

        def update_entry(_entry: object, *, options: dict) -> None:
            entry.options = options

        coordinator = SimpleNamespace(
            config_entry=entry,
            hass=SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=update_entry)),
            connected=True,
            _client=client,
            _meter_selection_lock=asyncio.Lock(),
            async_force_refresh=AsyncMock(),
        )
        coordinator._store_selected_bridge = partial(OfflineJackeryDataUpdateCoordinator._store_selected_bridge, coordinator)  # noqa: SLF001
        select = OfflineJackeryDataUpdateCoordinator.async_select_meter_bridge
        await select(coordinator, "DEEF", protocol=PROTOCOL_HOMEY)
        await select(coordinator, serial)
        await select(coordinator, None)
        assert client.mock_calls == [
            call.async_unbind_local_3p_meter(serial),
            call.async_bind_local_homey_meter("DEEF"),
            call.async_set_follow_meter(True),
            call.async_unbind_local_homey_meter("DEEF"),
            call.async_bind_local_p1_meter(serial),
            call.async_set_follow_meter(True),
            call.async_unbind_local_p1_meter(serial),
            call.async_set_follow_meter(True),
        ]
        assert entry.options[CONF_SELECTED_BRIDGE_SERIAL] is None

    asyncio.run(exercise())
