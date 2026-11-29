# Copyright (C) 2026 Fabian Sauter

"""Tests for user-facing SolarVault entity icons."""

from custom_components.offline_jackery.telemetry import FIELD_METADATA, field_for


def test_sensor_icons_match_the_measurement_domain() -> None:
    assert FIELD_METADATA["telemetry.batInPw"].icon == "mdi:battery-plus"
    assert FIELD_METADATA["telemetry.batOutPw"].icon == "mdi:battery-minus"
    assert FIELD_METADATA["telemetry.pv1Egy"].icon == "mdi:solar-power"
    assert FIELD_METADATA["system.gridInPw"].icon == "mdi:transmission-tower-import"
    assert FIELD_METADATA["system.gridOutPw"].icon == "mdi:transmission-tower-export"
    assert FIELD_METADATA["telemetry.wsig"].icon == "mdi:wifi"


def test_communication_and_unknown_fields() -> None:
    assert FIELD_METADATA["telemetry.pv1.commState"].icon == "mdi:connection"
    assert field_for("telemetry.pv1.unverifiedStatus") is None
