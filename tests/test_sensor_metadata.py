# Copyright (C) 2026 Fabian Sauter

"""Tests for firmware-backed SolarVault entity metadata."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.helpers import entity_registry as er

from custom_components.offline_jackery import async_migrate_entry
from custom_components.offline_jackery.sensor import OfflineJackerySensor
from custom_components.offline_jackery.telemetry import FIELD_METADATA, boolean_value, field_for, numeric_value, read_fields


def test_known_fields_have_names_descriptions_and_valid_icons() -> None:
    for field in FIELD_METADATA.values():
        assert field.name
        assert len(field.description.split()) >= 5
        assert field.icon.startswith("mdi:")


@pytest.mark.parametrize(
    ("path", "raw", "expected"),
    [
        ("system.pvEgy", 35811, 358110),
        ("telemetry.pv1Egy", "17228", 172280),
        ("accessories.meter.ABCD.aPhaseEgy", 26899, 268990),
        ("accessories.battery.ABCD.inEgy", 9889, 98890),
        ("telemetry.cellTemp", 96, 9.6),
        ("system.ongridStat", 1, "connected"),
        ("system.ongridStat", 99, "unknown"),
        ("system.workModel", "2", "self_consumption"),
        ("telemetry.wname", "001234", "001234"),
        ("telemetry.pvPw", "missing", None),
        ("telemetry.pvPw", float("nan"), None),
    ],
)
def test_decode_ble_fields(path: str, raw: object, expected: object) -> None:
    field = field_for(path)
    assert field is not None
    assert field.decode(raw) == expected


def test_classes_match_verified_field_semantics() -> None:
    delay = FIELD_METADATA["system.offGridTime"]
    assert (delay.device_class, delay.unit, delay.state_class) == (SensorDeviceClass.DURATION, "s", None)
    limit = FIELD_METADATA["telemetry.socChgLimit"]
    assert (limit.device_class, limit.unit, limit.state_class) == (None, "%", None)
    energy = FIELD_METADATA["telemetry.pv1Egy"]
    assert (energy.device_class, energy.unit, energy.state_class) == (SensorDeviceClass.ENERGY, "Wh", SensorStateClass.TOTAL_INCREASING)
    assert FIELD_METADATA["telemetry.batSoc"].device_class is SensorDeviceClass.BATTERY


def test_discovery_ignores_malformed_keys_and_preserves_control_entities() -> None:
    paths = {
        "system.standbyPw": 25,
        "system.standbyPww": 25,
        "system.pvEgy": 10,
        "system.pvEEgy": 10,
        "system.maxFeedGrid": 800,
        "telemetry.swEps": True,
        "accessories.battery.PACK1.isFirmwareUpgrade": 0,
        "accessories.meter.1234.aPhaseEgy": 2,
        "accessories.meter.1234.bindKey": 100,
    }
    assert read_fields(paths).keys() == {"system.standbyPw", "system.pvEgy", "accessories.meter.1234.aPhaseEgy"}
    assert read_fields(paths, binary=True).keys() == {"accessories.battery.PACK1.isFirmwareUpgrade"}


@pytest.mark.parametrize(("raw", "expected"), [(True, True), ("1", True), (0, False), ("0", False), (2, None), ("off", None)])
def test_boolean_codes(raw: object, expected: bool | None) -> None:
    assert boolean_value(raw) is expected


def test_number_coercion_rejects_untyped_and_nonfinite_inputs() -> None:
    assert numeric_value("123") == 123
    assert numeric_value("12.5") == 12.5
    assert numeric_value("not a number") is None
    assert numeric_value("1e1000") is None


def test_existing_sensor_keeps_its_unique_id_and_metadata() -> None:
    coordinator = SimpleNamespace(
        address="00:11:22:33:44:55",
        config_entry=SimpleNamespace(data={"serial_number": "SV123", "system_name": "SolarVault"}),
        data={"telemetry": {"pv1Egy": 17228}},
    )
    entity = OfflineJackerySensor(coordinator, "telemetry.pv1Egy", FIELD_METADATA["telemetry.pv1Egy"])

    assert entity.unique_id == "SV123_telemetry_pv1Egy"
    assert entity.native_value == 172280
    assert entity.native_unit_of_measurement == "Wh"
    assert entity.extra_state_attributes["protocol_field"] == "telemetry.pv1Egy"


def test_migration_disables_only_retired_solarvault_sensors(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = Mock()
    entry = SimpleNamespace(entry_id="entry", data={"serial_number": "SV123"}, version=3, minor_version=1)
    hass = SimpleNamespace(config_entries=Mock())

    def sensor(suffix: str, *, domain: str = "sensor", disabled: bool = False) -> SimpleNamespace:
        return SimpleNamespace(entity_id=f"{domain}.{suffix}", unique_id=f"SV123_{suffix}", platform="offline_jackery", domain=domain, disabled=disabled)

    malformed = sensor("system_ongridOtAcLo")
    old_status = sensor("accessories_firmware_SV123_status")
    monkeypatch.setattr(er, "async_get", lambda _: registry)
    monkeypatch.setattr(
        er,
        "async_entries_for_config_entry",
        lambda *_: [
            malformed,
            old_status,
            sensor("system_ongridOtAcLoadEgy"),
            sensor("accessories_firmware_SV123_versionId"),
            sensor("accessories_meter_METER1_aPhaseEgy"),
            sensor("bluetooth_connection", domain="binary_sensor"),
            sensor("legacy", disabled=True),
        ],
    )

    assert asyncio.run(async_migrate_entry(hass, entry))
    assert [args.args[0] for args in registry.async_update_entity.call_args_list] == [malformed.entity_id, old_status.entity_id]
    assert all(args.kwargs == {"disabled_by": er.RegistryEntryDisabler.INTEGRATION} for args in registry.async_update_entity.call_args_list)
    hass.config_entries.async_update_entry.assert_called_once_with(entry, data=entry.data, version=3, minor_version=2)
