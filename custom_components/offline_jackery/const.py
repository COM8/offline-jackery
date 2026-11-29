# Copyright (C) 2026 Fabian Sauter

"""Constants for Offline Jackery."""

import logging

DOMAIN = "offline_jackery"
MANUFACTURER = "Jackery"
MODEL_SOLARVAULT_3_PRO = "SolarVault 3 Pro"
UPDATE_INTERVAL_SECONDS = 5
MAX_RETRY_INTERVAL_SECONDS = 64
CONF_SELECTED_BRIDGE_SERIAL = "selected_bridge_serial"
CONF_SELECTED_BRIDGE_IS_3P = "selected_bridge_is_3p"
CONF_SELECTED_BRIDGE_PROTOCOL = "selected_bridge_protocol"
PROTOCOL_HOMEWIZARD_P1 = "homewizard_p1"
PROTOCOL_JACKERY_3P = "jackery_3p"
PROTOCOL_HOMEY = "homey_energy_dongle"

LOGGER = logging.getLogger(__package__)


def selected_bridge_protocol(options: dict) -> str:
    """Resolve the stored protocol, including selections from older versions."""
    return options.get(CONF_SELECTED_BRIDGE_PROTOCOL) or (PROTOCOL_JACKERY_3P if options.get(CONF_SELECTED_BRIDGE_IS_3P) else PROTOCOL_HOMEWIZARD_P1)
