# Copyright (C) 2026 Fabian Sauter

"""Tests for local SolarVault setup and Jackery sign-in fallback."""

import asyncio
from base64 import b64encode
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import voluptuous as vol
from homeassistant import config_entries, data_entry_flow

from custom_components.offline_jackery import config_flow
from custom_components.offline_jackery.api import JackerySystem
from custom_components.offline_jackery.protocol import JACKERY_SERVICE_UUID, ProtocolError

SERIAL = "SV123"
ADDRESS = "00:11:22:33:44:55"
KEY = b64encode(bytes(16)).decode()


@pytest.fixture
def flow(monkeypatch: pytest.MonkeyPatch) -> config_flow.OfflineJackeryFlowHandler:
    instance = config_flow.OfflineJackeryFlowHandler()
    instance.hass = SimpleNamespace()
    instance.async_show_menu = lambda **kwargs: kwargs
    instance.async_show_form = lambda **kwargs: kwargs
    instance.async_create_entry = lambda **kwargs: kwargs
    instance.async_set_unique_id = AsyncMock()
    monkeypatch.setattr(instance, "_abort_if_unique_id_configured", Mock())
    monkeypatch.setattr(instance, "_async_current_ids", Mock(return_value=set()))
    monkeypatch.setattr(config_flow.bluetooth, "async_scanner_count", Mock(return_value=1), raising=False)
    monkeypatch.setattr(config_flow.bluetooth, "async_request_active_scan", AsyncMock(), raising=False)
    advertisement = SimpleNamespace(
        name=SERIAL,
        address=ADDRESS,
        service_uuids=[JACKERY_SERVICE_UUID],
        manufacturer_data={0x5302: b"V123"},
        service_data={},
    )
    monkeypatch.setattr(config_flow.bluetooth, "async_discovered_service_info", Mock(return_value=[advertisement]), raising=False)
    monkeypatch.setattr(config_flow.bluetooth, "async_ble_device_from_address", Mock(return_value=object()), raising=False)
    return instance


def test_existing_key_setup_validates_bluetooth_without_using_cloud(flow: config_flow.OfflineJackeryFlowHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    cloud = Mock()
    monkeypatch.setattr(config_flow, "JackeryCloudClient", cloud)
    client = SimpleNamespace(async_connect=AsyncMock(), async_read=AsyncMock(), async_disconnect=AsyncMock())
    factory = Mock(return_value=client)
    monkeypatch.setattr(config_flow, "SolarVaultClient", factory)

    async def exercise() -> None:
        menu = await flow.async_step_jackery()
        assert menu["menu_options"] == ["auto_bluetooth", "jackery_login", "local_key"]
        scan = await flow.async_step_local_key({"serial_number": " sv123 ", "bluetooth_key": KEY})
        assert scan["step_id"] == "bluetooth"
        confirmation = await flow.async_step_bluetooth({"address": ADDRESS})
        assert confirmation["step_id"] == "confirm"
        entry = await flow.async_step_create()
        assert entry["data"] == {"entry_type": "jackery", "address": ADDRESS, "bluetooth_key": KEY, "serial_number": SERIAL, "system_name": f"SolarVault {SERIAL}"}

    asyncio.run(exercise())
    cloud.assert_not_called()
    client.async_read.assert_awaited_once()
    client.async_disconnect.assert_awaited_once()
    flow.async_set_unique_id.assert_awaited_once_with(SERIAL)
    assert factory.call_args.args[1] == bytes(16)


def test_automatic_scan_retries_and_uses_the_selected_devices_key(flow: config_flow.OfflineJackeryFlowHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    class FlowManager(data_entry_flow.FlowManager):
        async def async_create_flow(self, _handler: str, **_kwargs: object) -> config_flow.OfflineJackeryFlowHandler:
            return flow

        async def async_finish_flow(self, _flow: config_flow.OfflineJackeryFlowHandler, result: config_entries.ConfigFlowResult) -> config_entries.ConfigFlowResult:
            return result

    del flow.async_show_menu, flow.async_show_form, flow.async_create_entry
    flow.init_step = "user"
    manager = FlowManager(flow.hass)
    scan = config_flow.bluetooth.async_discovered_service_info
    first = scan.return_value[0]
    second_address = "00:11:22:33:44:66"
    second = SimpleNamespace(**(vars(first) | {"address": second_address, "manufacturer_data": {0x5302: b"V124"}}))
    second_key = bytes(range(16))
    encoded_second_key = b64encode(second_key).decode()
    monkeypatch.setattr(config_flow, "advertised_bluetooth_key", lambda serial, _guid: {SERIAL: KEY, "SV124": encoded_second_key}.get(serial))
    cloud = Mock()
    monkeypatch.setattr(config_flow, "JackeryCloudClient", cloud)
    client = SimpleNamespace(async_connect=AsyncMock(), async_read=AsyncMock(), async_disconnect=AsyncMock())
    factory = Mock(return_value=client)
    monkeypatch.setattr(config_flow, "SolarVaultClient", factory)

    async def exercise() -> None:
        start = await manager.async_init(config_flow.DOMAIN, context={"source": "user"})
        flow_id = start["flow_id"]
        setup = await manager.async_configure(flow_id, {"next_step_id": "jackery"})
        assert setup["menu_options"][0] == "auto_bluetooth"
        scan.return_value = []
        empty = await manager.async_configure(flow_id, {"next_step_id": "auto_bluetooth"})
        assert empty["menu_options"][:2] == ["jackery_login", "auto_bluetooth"]
        scan.return_value = [second, first, second]
        form = await manager.async_configure(flow_id, {"next_step_id": "auto_bluetooth"})
        assert form["step_id"] == "auto_bluetooth_device"
        options = form["data_schema"].schema["address"].config["options"]
        assert [option["value"] for option in options] == [ADDRESS, second_address]
        factory.assert_not_called()
        ready = await manager.async_configure(flow_id, {"address": second_address})
        assert ready["description_placeholders"]["name"] == "SolarVault SV124"
        entry = await manager.async_configure(flow_id, {"next_step_id": "create"})
        assert entry["data"]["bluetooth_key"] == encoded_second_key
        assert entry["data"]["address"] == second_address

    asyncio.run(exercise())
    cloud.assert_not_called()
    assert factory.call_args.args[1] == second_key


def test_automatic_verification_failure_offers_cloud_and_suggests_the_same_serial(flow: config_flow.OfflineJackeryFlowHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_flow, "advertised_bluetooth_key", Mock(return_value=KEY))
    client = SimpleNamespace(
        async_connect=AsyncMock(),
        async_read=AsyncMock(side_effect=TimeoutError),
        async_disconnect=AsyncMock(side_effect=ConnectionError),
    )
    monkeypatch.setattr(config_flow, "SolarVaultClient", Mock(return_value=client))
    system = JackerySystem("Balcony SolarVault", SERIAL, None, "device-id", None)
    other = JackerySystem("Other SolarVault", "SV124", None, None, None)
    cloud = SimpleNamespace(async_login=AsyncMock(return_value=[other, system]), async_bluetooth_key=AsyncMock(return_value=KEY))
    monkeypatch.setattr(config_flow, "JackeryCloudClient", Mock(return_value=cloud))
    monkeypatch.setattr(config_flow, "async_get_clientsession", Mock())

    async def exercise() -> None:
        failed = await flow.async_step_auto_bluetooth()
        assert failed["step_id"] == "validate"
        assert failed["menu_options"][0] == "jackery_login"
        cloud.async_login.assert_not_awaited()
        credentials = {"login_method": "email", "account": "test@example.com", "password": "example", "region": "DE"}
        systems = await flow.async_step_jackery_login(credentials)
        assert systems["data_schema"]({}) == {"serial_number": SERIAL}
        nearby = await flow.async_step_system({"serial_number": SERIAL})
        assert nearby["data_schema"]({}) == {"address": ADDRESS}
        assert nearby["description_placeholders"] == {"serial": SERIAL}
        client.async_read.side_effect = None
        ready = await flow.async_step_bluetooth({"address": ADDRESS})
        assert ready["description_placeholders"]["name"] == system.name

    asyncio.run(exercise())
    cloud.async_bluetooth_key.assert_awaited_once_with(system)


def test_invalid_or_failed_existing_key_offers_sign_in(flow: config_flow.OfflineJackeryFlowHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    client = SimpleNamespace(async_connect=AsyncMock(), async_read=AsyncMock(side_effect=ProtocolError("Invalid response")), async_disconnect=AsyncMock())
    monkeypatch.setattr(config_flow, "SolarVaultClient", Mock(return_value=client))
    system = JackerySystem("Balcony SolarVault", SERIAL, None, "device-id", None)
    cloud = SimpleNamespace(async_login=AsyncMock(return_value=[system]), async_bluetooth_key=AsyncMock(return_value=KEY))
    monkeypatch.setattr(config_flow, "JackeryCloudClient", Mock(return_value=cloud))
    monkeypatch.setattr(config_flow, "async_get_clientsession", Mock())

    async def exercise() -> None:
        invalid = await flow.async_step_local_key({"serial_number": SERIAL, "bluetooth_key": "invalid"})
        assert "jackery_login" in invalid["menu_options"]
        await flow.async_step_local_key({"serial_number": SERIAL, "bluetooth_key": KEY})
        failure = await flow.async_step_bluetooth({"address": ADDRESS})
        assert "jackery_login" in failure["menu_options"]
        cloud.async_login.assert_not_awaited()
        credentials = {"login_method": "email", "account": "test@example.com", "password": "example", "region": "DE"}
        systems = await flow.async_step_jackery_login(credentials)
        assert systems["step_id"] == "system"
        scan = await flow.async_step_system({"serial_number": SERIAL})
        assert scan["step_id"] == "bluetooth"
        cloud.async_bluetooth_key.assert_awaited_once_with(system)
        client.async_read.side_effect = None
        ready = await flow.async_step_bluetooth({"address": ADDRESS})
        assert ready["description_placeholders"]["name"] == system.name

    asyncio.run(exercise())


def test_local_scan_requires_the_advertised_serial_and_offers_fallback(flow: config_flow.OfflineJackeryFlowHandler) -> None:
    result = asyncio.run(flow.async_step_local_key({"serial_number": "SV12", "bluetooth_key": KEY}))
    assert result["step_id"] == "bluetooth_empty"
    assert result["menu_options"] == ["bluetooth", "local_key", "jackery_login"]


def test_local_scan_does_not_offer_accessory_with_matching_serial(flow: config_flow.OfflineJackeryFlowHandler) -> None:
    scan = config_flow.bluetooth.async_discovered_service_info
    device = scan.return_value[0]
    accessory = SimpleNamespace(**(vars(device) | {"address": "00:11:22:33:44:66", "manufacturer_data": {0x5309: b"V123"}}))
    scan.return_value = [accessory, device]

    form = asyncio.run(flow.async_step_local_key({"serial_number": SERIAL, "bluetooth_key": KEY}))
    options = form["data_schema"].schema["address"].config["options"]
    assert [option["value"] for option in options] == [ADDRESS]


def test_local_setup_suggests_one_detected_serial(flow: config_flow.OfflineJackeryFlowHandler) -> None:
    form = asyncio.run(flow.async_step_local_key())
    schema = form["data_schema"]
    assert schema({"bluetooth_key": KEY})["serial_number"] == SERIAL
    assert schema({"bluetooth_key": KEY, "serial_number": "MANUAL"})["serial_number"] == "MANUAL"
    config_flow.bluetooth.async_request_active_scan.assert_awaited_once_with(flow.hass)


def test_local_setup_uses_discovered_advertisements_without_active_scan_api(flow: config_flow.OfflineJackeryFlowHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(config_flow.bluetooth, "async_request_active_scan")
    form = asyncio.run(flow.async_step_local_key())
    assert form["data_schema"]({"bluetooth_key": KEY})["serial_number"] == SERIAL


def test_local_setup_lists_multiple_serials_without_picking_one(flow: config_flow.OfflineJackeryFlowHandler) -> None:
    scan = config_flow.bluetooth.async_discovered_service_info
    first = scan.return_value[0]
    second = SimpleNamespace(**(vars(first) | {"name": "SV124", "manufacturer_data": {0x5302: b"V124"}}))
    unrelated = SimpleNamespace(**(vars(first) | {"service_uuids": []}))
    accessory = SimpleNamespace(**(vars(first) | {"manufacturer_data": {0x5309: b"METER"}}))
    scan.return_value = [second, unrelated, accessory, first, first]
    schema = asyncio.run(flow.async_step_local_key())["data_schema"]
    serial_selector = schema.schema["serial_number"]
    assert serial_selector.config["options"] == ["SV123", "SV124"]
    with pytest.raises(vol.Invalid):
        schema({"bluetooth_key": KEY})


def test_local_setup_accepts_manual_serial_when_scan_finds_no_devices(flow: config_flow.OfflineJackeryFlowHandler) -> None:
    config_flow.bluetooth.async_discovered_service_info.return_value = []
    form = asyncio.run(flow.async_step_local_key())
    assert form["data_schema"]({"bluetooth_key": KEY, "serial_number": SERIAL})["serial_number"] == SERIAL
    missing = asyncio.run(flow.async_step_local_key({"bluetooth_key": KEY, "serial_number": " "}))
    assert missing["errors"] == {"serial_number": "missing_serial"}
