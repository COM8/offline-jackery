# Copyright (C) 2026 Fabian Sauter

"""Configuration wizard for Offline Jackery."""

from __future__ import annotations

import ipaddress
import secrets
import socket
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from bleak.exc import BleakError
from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    JackeryApiError,
    JackeryAuthenticationError,
    JackeryCloudClient,
    JackeryConnectionError,
    JackerySystem,
)
from .bluetooth import (
    SolarVaultClient,
    advertised_bluetooth_key,
    advertised_guuid,
    advertised_serial,
    is_jackery,
    serial_matches,
)
from .bridge import (
    HOMEWIZARD_API_PORT,
    BridgeError,
    ShellySolarVaultBridge,
    homewizard_measurement,
    normalize_serial,
)
from .bridge_listener import listener_for
from .const import DOMAIN, LOGGER, PROTOCOL_HOMEWIZARD_P1, PROTOCOL_HOMEY, PROTOCOL_JACKERY_3P
from .homey import HomeyEnergyDongleBridge, homey_telegram, normalize_homey_serial
from .jackery_3p import Jackery3PDiscoveryBridge, normalize_3p_serial, normalize_bind_key
from .protocol import ProtocolError, decode_bluetooth_key

if TYPE_CHECKING:
    from collections.abc import Iterable

CONF_ADDRESS = "address"
CONF_BLUETOOTH_KEY = "bluetooth_key"
CONF_LOGIN_METHOD = "login_method"
CONF_ACCOUNT = "account"
CONF_REGION = "region"
CONF_SERIAL_NUMBER = "serial_number"
CONF_SYSTEM_NAME = "system_name"
CONF_ENTRY_TYPE = "entry_type"
ENTRY_TYPE_JACKERY = "jackery"
ENTRY_TYPE_BRIDGE = "shelly_bridge"
CONF_SHELLY_HOST = "shelly_host"
CONF_BRIDGE_SERIAL = "bridge_serial"
CONF_BRIDGE_PORT = "bridge_port"
CONF_ADVERTISE_ADDRESS = "advertise_address"
CONF_SHELLY_AUTH = "shelly_authentication"
CONF_SHELLY_USERNAME = "shelly_username"
CONF_SHELLY_PASSWORD = "shelly_password"  # noqa: S105
CONF_INVERT_POWER = "invert_power"
CONF_BRIDGE_PROTOCOL = "bridge_protocol"
CONF_3P_BIND_KEY = "jackery_3p_bind_key"
BRIDGE_LABELS = {
    PROTOCOL_HOMEWIZARD_P1: "HomeWizard P1 Meter bridge",
    PROTOCOL_JACKERY_3P: "Jackery Smart Meter 3P bridge",
    PROTOCOL_HOMEY: "Homey Energy Dongle bridge",
}
BRIDGE_STEP_IDS = {
    PROTOCOL_HOMEWIZARD_P1: "shelly_bridge",
    PROTOCOL_JACKERY_3P: "jackery_3p_bridge",
    PROTOCOL_HOMEY: "homey_bridge",
}
BRIDGE_NORMALIZERS = {
    PROTOCOL_HOMEWIZARD_P1: normalize_serial,
    PROTOCOL_JACKERY_3P: normalize_3p_serial,
    PROTOCOL_HOMEY: normalize_homey_serial,
}
ENTRY_VERSION = 3
ENTRY_MINOR_VERSION = 2
REGION_CODE_LENGTH = 2
BRIDGE_PORT_MINIMUM = 1
BRIDGE_PORT_MAXIMUM = 65535
SOLARVAULT_MODEL_CODE = 3001

VALIDATION_EXCEPTIONS = (
    BleakError,
    ConnectionError,
    TimeoutError,
    RuntimeError,
    ProtocolError,
)


def _validate_bridge_port(port: int) -> None:
    """Validate the local bridge listener port."""
    if not BRIDGE_PORT_MINIMUM <= port <= BRIDGE_PORT_MAXIMUM:
        raise ValueError("port")


class BridgeConfigError(ValueError):
    """A config-flow error with a translation key."""


def _check_port_available(port: int) -> bool:
    """Check the actual wildcard listener address used by bridge setup."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("0.0.0.0", port))
    except OSError:
        return False
    return True


async def _ensure_bridge_listener_available(hass: Any, port: int) -> None:
    if listener_for(hass, port).runner is None and not await hass.async_add_executor_job(_check_port_available, port):
        raise BridgeConfigError("listener_unavailable")


async def _validate_bridge_reading(protocol: str, common: dict, bind_key: str) -> None:
    if protocol == PROTOCOL_JACKERY_3P:
        await Jackery3PDiscoveryBridge(**common, bind_key=bind_key).async_read_shelly()
    elif protocol == PROTOCOL_HOMEY:
        reading = await HomeyEnergyDongleBridge(**common).async_read_shelly()
        homey_telegram(reading, invert_power=common["invert_power"])
    else:
        reading = await ShellySolarVaultBridge(**common).async_read_shelly()
        homewizard_measurement(reading, invert_power=common["invert_power"])


class OfflineJackeryFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Guide account login, system choice, discovery, and validation."""

    VERSION = ENTRY_VERSION
    MINOR_VERSION = ENTRY_MINOR_VERSION

    def __init__(self) -> None:
        self._cloud: JackeryCloudClient | None = None
        self._systems: dict[str, JackerySystem] = {}
        self._system: JackerySystem | None = None
        self._key = ""
        self._address = ""
        self._automatic_devices: dict[str, tuple[str, str]] = {}
        self._using_automatic_key = False

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Choose a locally controlled Jackery or a meter bridge."""
        del user_input
        return self.async_show_menu(
            step_id="user",
            menu_options={
                "jackery": "New Jackery SolarVault",
                "bridge_type": "Local Shelly Pro 3EM bridge",
            },
        )

    async def async_step_bridge_type(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Choose the meter protocol to present to the SolarVault."""
        del user_input
        return self.async_show_menu(
            step_id="bridge_type",
            menu_options={BRIDGE_STEP_IDS[protocol]: BRIDGE_LABELS[protocol] for protocol in (PROTOCOL_HOMEY, PROTOCOL_HOMEWIZARD_P1, PROTOCOL_JACKERY_3P)},
        )

    async def async_step_jackery(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Offer automatic Bluetooth setup before the other methods."""
        del user_input
        return self.async_show_menu(step_id="jackery", menu_options=["auto_bluetooth", "jackery_login", "local_key"])

    async def async_step_auto_bluetooth(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Find nearby SolarVaults that can use automatic setup."""
        del user_input
        self._automatic_devices.clear()
        if bluetooth.async_scanner_count(self.hass, connectable=True) == 0:
            return self.async_abort(reason="no_bluetooth_adapter")

        configured = {serial.casefold() for serial in self._async_current_ids(include_ignore=False) if serial}
        discoveries = await self._async_scan_bluetooth()
        options: list[selector.SelectOptionDict] = []
        for info in discoveries:
            if not is_jackery(info.service_uuids) or info.address in self._automatic_devices:
                continue
            serial = advertised_serial(dict(info.manufacturer_data), include_accessories=False)
            if not serial or serial.strip().casefold() in configured:
                continue
            key = advertised_bluetooth_key(serial, advertised_guuid(dict(info.service_data), serial))
            if key is None:
                continue
            serial = serial.strip().upper()
            self._automatic_devices[info.address] = (serial, key)
            options.append(selector.SelectOptionDict(value=info.address, label=f"{serial} — {info.address}"))

        if not options:
            return self.async_show_menu(step_id="auto_bluetooth", menu_options=["jackery_login", "auto_bluetooth", "local_key"])
        if len(options) == 1:
            return await self.async_step_auto_bluetooth_device({CONF_ADDRESS: options[0]["value"]})
        options.sort(key=lambda option: option["label"])
        return self.async_show_form(
            step_id="auto_bluetooth_device",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): selector.SelectSelector(selector.SelectSelectorConfig(options=options))}),
        )

    async def async_step_auto_bluetooth_device(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Try the calculated key for the selected address."""
        if user_input is None or user_input[CONF_ADDRESS] not in self._automatic_devices:
            return await self.async_step_auto_bluetooth()
        self._address = user_input[CONF_ADDRESS]
        serial, self._key = self._automatic_devices[self._address]
        self._cloud = None
        self._using_automatic_key = True
        self._system = JackerySystem(f"SolarVault {serial}", serial, None, None, None)
        return await self.async_step_validate()

    async def async_step_local_key(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Use an existing device key without contacting Jackery."""
        errors: dict[str, str] = {}
        if user_input is not None:
            serial = user_input[CONF_SERIAL_NUMBER].strip().upper()
            key = user_input[CONF_BLUETOOTH_KEY].strip()
            if not serial:
                errors[CONF_SERIAL_NUMBER] = "missing_serial"
            else:
                try:
                    decode_bluetooth_key(key)
                except ProtocolError:
                    return await self.async_step_local_key_invalid()
                self._cloud = None
                self._using_automatic_key = False
                self._system = JackerySystem(
                    name=user_input.get(CONF_SYSTEM_NAME, "").strip() or f"SolarVault {serial}",
                    serial_number=serial,
                    model_code=None,
                    device_id=None,
                    bluetooth_key=None,
                )
                self._key = key
                return await self.async_step_bluetooth()

        serials = []
        if bluetooth.async_scanner_count(self.hass, connectable=True):
            discoveries = await self._async_scan_bluetooth()
            serials = sorted({serial.strip().upper() for info in discoveries if is_jackery(info.service_uuids) and (serial := advertised_serial(dict(info.manufacturer_data), include_accessories=False)) and serial.strip()})
        serial_field = vol.Required(CONF_SERIAL_NUMBER, default=serials[0]) if len(serials) == 1 else vol.Required(CONF_SERIAL_NUMBER)
        serial_selector = selector.SelectSelector(selector.SelectSelectorConfig(options=serials, custom_value=True)) if serials else selector.TextSelector()
        return self.async_show_form(
            step_id="local_key",
            data_schema=vol.Schema(
                {
                    serial_field: serial_selector,
                    vol.Required(CONF_BLUETOOTH_KEY): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
                    vol.Optional(CONF_SYSTEM_NAME): selector.TextSelector(),
                }
            ),
            errors=errors,
        )

    async def async_step_local_key_invalid(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Offer key entry and sign-in after an unreadable key."""
        del user_input
        return self.async_show_menu(step_id="local_key_invalid", menu_options=["local_key", "jackery_login"])

    async def async_step_jackery_login(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Authenticate without persisting the account credentials."""
        errors: dict[str, str] = {}
        suggested_values: dict[str, str] = {}
        if user_input is not None:
            method = user_input[CONF_LOGIN_METHOD]
            account = user_input[CONF_ACCOUNT].strip()
            region = user_input.get(CONF_REGION, "").strip().upper()
            suggested_values = {CONF_LOGIN_METHOD: method, CONF_ACCOUNT: account, CONF_REGION: region}
            if method == "email" and (len(region) != REGION_CODE_LENGTH or not region.isascii() or not region.isalpha()):
                errors[CONF_REGION] = "invalid_region"
            else:
                cloud = JackeryCloudClient(async_get_clientsession(self.hass))
                try:
                    systems = await cloud.async_login(
                        account=account if method == "email" else None,
                        phone=account if method == "phone" else None,
                        password=user_input["password"],
                        region_code=region if method == "email" else None,
                    )
                except JackeryAuthenticationError:
                    errors["base"] = "invalid_auth"
                except JackeryConnectionError:
                    errors["base"] = "cannot_connect"
                except JackeryApiError:
                    LOGGER.exception("Jackery account setup failed")
                    errors["base"] = "unknown"
                else:
                    if systems:
                        self._cloud = cloud
                        self._systems = {item.serial_number: item for item in systems}
                        return await self.async_step_system()
                    errors["base"] = "no_devices"

        schema = vol.Schema(
            {
                vol.Required(CONF_LOGIN_METHOD, default="email"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=["email", "phone"],
                        translation_key="login_method",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_ACCOUNT): selector.TextSelector(),
                vol.Required("password"): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
                vol.Optional(CONF_REGION): selector.TextSelector(),
            }
        )
        return self.async_show_form(
            step_id="jackery_login",
            data_schema=self.add_suggested_values_to_schema(schema, suggested_values),
            errors=errors,
        )

    async def async_step_shelly_bridge(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Validate and create one independent Shelly bridge entry."""
        return await self._async_step_bridge(PROTOCOL_HOMEWIZARD_P1, user_input)

    async def async_step_jackery_3p_bridge(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Configure a local Smart Meter 3P bridge."""
        return await self._async_step_bridge(PROTOCOL_JACKERY_3P, user_input)

    async def async_step_homey_bridge(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Configure the local WebSocket meter bridge."""
        return await self._async_step_bridge(PROTOCOL_HOMEY, user_input)

    async def _async_step_bridge(self, protocol: str, user_input: dict[str, Any] | None) -> config_entries.ConfigFlowResult:  # noqa: PLR0912
        errors: dict[str, str] = {}
        suggested_serial = secrets.token_hex(2 if protocol == PROTOCOL_HOMEY else 6).upper()
        is_3p = protocol == PROTOCOL_JACKERY_3P
        if user_input is not None:
            try:
                try:
                    serial = BRIDGE_NORMALIZERS[protocol](user_input[CONF_BRIDGE_SERIAL])
                except ValueError as err:
                    raise BridgeConfigError("invalid_identity") from err
                try:
                    bind_key = normalize_bind_key(user_input[CONF_3P_BIND_KEY]) if is_3p else ""
                except ValueError as err:
                    raise BridgeConfigError("invalid_bind_key") from err
                try:
                    port = int(user_input[CONF_BRIDGE_PORT])
                    _validate_bridge_port(port)
                except ValueError as err:
                    raise BridgeConfigError("invalid_port") from err
                try:
                    ipaddress.IPv4Address(user_input[CONF_ADVERTISE_ADDRESS])
                except ipaddress.AddressValueError as err:
                    raise BridgeConfigError("invalid_address") from err
                common = {
                    "hass": self.hass,
                    "host": user_input[CONF_SHELLY_HOST],
                    "serial": serial,
                    "port": port,
                    "advertise_address": user_input[CONF_ADVERTISE_ADDRESS],
                    "username": user_input[CONF_SHELLY_USERNAME],
                    "password": (user_input.get(CONF_SHELLY_PASSWORD, "") if user_input[CONF_SHELLY_AUTH] else ""),
                    "invert_power": user_input.get(CONF_INVERT_POWER, False),
                }
                await _validate_bridge_reading(protocol, common, bind_key)
                await _ensure_bridge_listener_available(self.hass, port)
            except BridgeConfigError as err:
                errors["base"] = str(err)
            except BridgeError, ValueError:
                errors["base"] = "invalid_bridge"
            else:
                await self.async_set_unique_id(f"bridge:{protocol}:{serial}")
                self._abort_if_unique_id_configured()
                for entry in self._async_current_entries():
                    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_BRIDGE and entry.data.get(CONF_BRIDGE_PORT) == port and entry.data.get(CONF_BRIDGE_PROTOCOL, PROTOCOL_HOMEWIZARD_P1) == protocol:
                        errors["base"] = "port_in_use"
                        break
                if not errors:
                    data = dict(user_input)
                    data.update(
                        {
                            CONF_ENTRY_TYPE: ENTRY_TYPE_BRIDGE,
                            CONF_BRIDGE_SERIAL: serial,
                            CONF_BRIDGE_PORT: port,
                            CONF_BRIDGE_PROTOCOL: protocol,
                        }
                    )
                    if is_3p:
                        data[CONF_3P_BIND_KEY] = bind_key
                    label = BRIDGE_LABELS[protocol]
                    return self.async_create_entry(title=f"{label} {serial[-6:]}", data=data)

        fields: dict = {
            vol.Required(CONF_SHELLY_HOST): selector.TextSelector(),
            vol.Required(CONF_BRIDGE_SERIAL, default=suggested_serial): selector.TextSelector(),
            vol.Required(CONF_BRIDGE_PORT, default=HOMEWIZARD_API_PORT): selector.NumberSelector(selector.NumberSelectorConfig(min=1, max=BRIDGE_PORT_MAXIMUM, mode=selector.NumberSelectorMode.BOX)),
            vol.Required(CONF_ADVERTISE_ADDRESS): selector.TextSelector(),
            vol.Required(CONF_SHELLY_AUTH, default=False): selector.BooleanSelector(),
            vol.Required(CONF_SHELLY_USERNAME, default="admin"): selector.TextSelector(),
            vol.Optional(CONF_SHELLY_PASSWORD): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            vol.Required(CONF_INVERT_POWER, default=False): selector.BooleanSelector(),
        }
        if is_3p:
            fields[vol.Required(CONF_3P_BIND_KEY, default=f"{secrets.randbelow(0x80000000):08X}")] = selector.TextSelector()
        return self.async_show_form(
            step_id=BRIDGE_STEP_IDS[protocol],
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={"local_url": "http://shellypro3em.local"},
        )

    async def async_step_system(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Select one account system and obtain its Bluetooth key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            system = self._systems[user_input[CONF_SERIAL_NUMBER]]
            if self._cloud is None:
                raise RuntimeError("Jackery cloud client is not initialized")
            try:
                key = await self._cloud.async_bluetooth_key(system)
                decode_bluetooth_key(key)
            except JackeryApiError, ProtocolError:
                LOGGER.exception("Could not obtain a valid Jackery Bluetooth key")
                errors["base"] = "key_failed"
            else:
                await self.async_set_unique_id(system.serial_number)
                self._abort_if_unique_id_configured()
                self._system = system
                self._key = key
                self._using_automatic_key = False
                return await self.async_step_bluetooth()

        options = [
            selector.SelectOptionDict(
                value=serial,
                label=f"{system.name} — {serial}" + (" — SolarVault 3 Pro" if system.model_code == SOLARVAULT_MODEL_CODE else ""),
            )
            for serial, system in self._systems.items()
        ]
        previous_serial = self._system.serial_number if self._system else None
        suggested_serial = next((serial for serial in self._systems if serial_matches(serial, previous_serial, None)), None)
        if suggested_serial is None and len(options) == 1:
            suggested_serial = options[0]["value"]
        serial_field = vol.Required(CONF_SERIAL_NUMBER, default=suggested_serial) if suggested_serial is not None else vol.Required(CONF_SERIAL_NUMBER)
        return self.async_show_form(
            step_id="system",
            data_schema=vol.Schema({serial_field: selector.SelectSelector(selector.SelectSelectorConfig(options=options))}),
            errors=errors,
        )

    async def async_step_bluetooth(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Scan for a Jackery device matching the selected serial."""
        if self._system is None:
            return self.async_abort(reason="invalid_state")
        if bluetooth.async_scanner_count(self.hass, connectable=True) == 0:
            return self.async_abort(reason="no_bluetooth_adapter")
        if user_input is not None:
            self._address = user_input[CONF_ADDRESS]
            return await self.async_step_validate()

        discoveries = await self._async_scan_bluetooth()
        matching: list[selector.SelectOptionDict] = []
        cloud_setup = self._cloud is not None
        for info in discoveries:
            if not is_jackery(info.service_uuids):
                continue
            manufacturer_data = dict(info.manufacturer_data)
            serial = advertised_serial(manufacturer_data, include_accessories=False)
            if serial is None and advertised_serial(manufacturer_data) is not None:
                continue
            if serial_matches(self._system.serial_number, serial, info.name if cloud_setup else None):
                matching.append(selector.SelectOptionDict(value=info.address, label=f"{info.name or self._system.name} — {info.address}"))
        matching.sort(key=lambda option: option["label"])
        placeholders = {"serial": self._system.serial_number}
        if not matching:
            return self.async_show_menu(
                step_id="bluetooth_empty",
                menu_options=["bluetooth", "system"] if cloud_setup else ["bluetooth", "local_key", "jackery_login"],
                description_placeholders=placeholders,
            )
        address_field = vol.Required(CONF_ADDRESS, default=matching[0]["value"]) if len(matching) == 1 else vol.Required(CONF_ADDRESS)
        return self.async_show_form(
            step_id="bluetooth",
            data_schema=vol.Schema({address_field: selector.SelectSelector(selector.SelectSelectorConfig(options=matching))}),
            description_placeholders=placeholders,
        )

    async def _async_scan_bluetooth(self) -> Iterable[bluetooth.BluetoothServiceInfoBleak]:
        """Read advertisements from connectable Bluetooth adapters."""
        # Older Home Assistant versions expose discoveries without the active scan API.
        request_active_scan = getattr(bluetooth, "async_request_active_scan", None)
        if request_active_scan is not None:
            await request_active_scan(self.hass)
        return bluetooth.async_discovered_service_info(self.hass, connectable=True)

    async def async_step_bluetooth_empty(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Rescan if Home Assistant refreshes the empty result."""
        del user_input
        return await self.async_step_bluetooth()

    async def async_step_validate(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Connect with the key and read the first complete status snapshot."""
        del user_input
        if self._system is None:
            return self.async_abort(reason="invalid_state")
        device = bluetooth.async_ble_device_from_address(self.hass, self._address, connectable=True)
        if device is None:
            return self._show_validation_menu(reason="The selected Bluetooth device is no longer available.", details="Scan again to find the device.")
        client = SolarVaultClient(device, decode_bluetooth_key(self._key))
        reason = "Could not connect to the device over Bluetooth."
        try:
            await client.async_connect()
            reason = "Connected over Bluetooth, but the device did not return a valid status response."
            await client.async_read()
        except VALIDATION_EXCEPTIONS as err:
            LOGGER.debug("Initial Jackery Bluetooth validation failed", exc_info=True)
            details = "The device did not respond in time." if isinstance(err, TimeoutError) else str(err) or err.__class__.__name__
            return self._show_validation_menu(reason=reason, details=details)
        finally:
            try:
                await client.async_disconnect()
            except VALIDATION_EXCEPTIONS:
                LOGGER.debug("Could not disconnect after Jackery Bluetooth validation", exc_info=True)
        if self._cloud is None:
            await self.async_set_unique_id(self._system.serial_number)
            self._abort_if_unique_id_configured()
        return await self.async_step_confirm()

    def _show_validation_menu(self, *, reason: str, details: str) -> config_entries.ConfigFlowResult:
        """Show actionable retry choices after connect or read validation fails."""
        if self._using_automatic_key:
            options = ["jackery_login", "validate", "auto_bluetooth", "local_key"]
        elif self._cloud is not None:
            options = ["validate", "bluetooth", "system", "local_key", "jackery_login"]
        else:
            options = ["validate", "bluetooth", "jackery_login", "local_key"]
        return self.async_show_menu(
            step_id="validate",
            menu_options=options,
            description_placeholders={
                "reason": reason,
                "details": details,
            },
        )

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Show validation success and create the entry on Add."""
        if self._system is None:
            return self.async_abort(reason="invalid_state")
        del user_input
        return self.async_show_menu(
            step_id="confirm",
            menu_options=["create", "auto_bluetooth" if self._using_automatic_key else "bluetooth"],
            description_placeholders={"name": self._system.name},
        )

    async def async_step_create(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Create the config entry after the user confirms the validated device."""
        if self._system is None:
            return self.async_abort(reason="invalid_state")
        del user_input
        return self.async_create_entry(
            title=self._system.name,
            data={
                CONF_ENTRY_TYPE: ENTRY_TYPE_JACKERY,
                CONF_ADDRESS: self._address,
                CONF_BLUETOOTH_KEY: self._key,
                CONF_SERIAL_NUMBER: self._system.serial_number,
                CONF_SYSTEM_NAME: self._system.name,
            },
        )
