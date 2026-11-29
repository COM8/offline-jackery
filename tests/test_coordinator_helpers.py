# Copyright (C) 2026 Fabian Sauter

"""Pure tests for reconnect scheduling and telemetry flattening."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

from custom_components.offline_jackery.const import CONF_SELECTED_BRIDGE_IS_3P, CONF_SELECTED_BRIDGE_SERIAL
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
        entry = SimpleNamespace(options={CONF_SELECTED_BRIDGE_SERIAL: serial})

        def store(selected: str | None, *, is_3p: bool = False) -> None:
            entry.options.update({CONF_SELECTED_BRIDGE_SERIAL: selected, CONF_SELECTED_BRIDGE_IS_3P: is_3p})

        coordinator = SimpleNamespace(
            config_entry=entry,
            connected=True,
            _client=client,
            _meter_selection_lock=asyncio.Lock(),
            _store_selected_bridge=Mock(side_effect=store),
            async_force_refresh=AsyncMock(),
        )
        select = OfflineJackeryDataUpdateCoordinator.async_select_meter_bridge
        await select(coordinator, serial, bind_key="00001234")
        await select(coordinator, None)
        assert client.mock_calls == [
            call.async_unbind_local_p1_meter(serial),
            call.async_bind_local_3p_meter(serial, "00001234"),
            call.async_set_follow_meter(True),
            call.async_unbind_local_3p_meter(serial),
            call.async_set_follow_meter(True),
        ]
        assert entry.options[CONF_SELECTED_BRIDGE_SERIAL] is None

    asyncio.run(exercise())
