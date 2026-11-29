# Copyright (C) 2026 Fabian Sauter

"""Verified SolarVault BLE fields and their Home Assistant representation."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass as DeviceClass
from homeassistant.components.sensor import SensorStateClass as StateClass
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, UnitOfEnergy, UnitOfPower, UnitOfTemperature, UnitOfTime

NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
CONTROL_PATHS = {"telemetry.swEps", "system.isFollowMeterPw", "system.maxFeedGrid"}
ACCESSORY_ID = re.compile(r"[A-Za-z0-9-]{1,32}")


@dataclass(frozen=True, slots=True)
class Field:
    """Display metadata and decoding rules for one protocol property."""

    name: str
    description: str
    icon: str
    device_class: DeviceClass | None = None
    unit: str | None = None
    state_class: StateClass | None = None
    multiplier: int = 1
    divisor: int = 1
    states: dict[int, str] | None = None
    text: bool = False
    binary: bool = False
    diagnostic: bool = False

    def decode(self, value: object) -> str | int | float | datetime | None:
        """Return a valid Home Assistant sensor value or an unknown state."""
        if self.text:
            return value if isinstance(value, str) and value.strip() else None
        number = numeric_value(value)
        if self.states is not None:
            if isinstance(value, bool):
                number = int(value)
            return self.states.get(number, "unknown") if number is not None else None
        if number is None:
            return None
        if self.device_class is DeviceClass.TIMESTAMP:
            try:
                return datetime.fromtimestamp(number, UTC) if number > 0 else None
            except OverflowError, OSError, ValueError:
                return None
        scaled = number * self.multiplier
        return scaled / self.divisor if self.divisor != 1 else scaled


def numeric_value(value: object) -> int | float | None:
    """Accept finite numbers and numeric strings without coercing flags."""
    if isinstance(value, str) and NUMBER.fullmatch(value.strip()):
        try:
            value = float(value) if "." in value or "e" in value.lower() else int(value)
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if isinstance(value, int) or math.isfinite(value) else None


def boolean_value(value: object) -> bool | None:
    """Decode the protocol's strict Boolean and 0/1 representations."""
    if isinstance(value, bool):
        return value
    number = numeric_value(value)
    return bool(number) if number in (0, 1) else None


def power(name: str, description: str, icon: str, *, setting: bool = False) -> Field:
    return Field(name, description, icon, DeviceClass.POWER, UnitOfPower.WATT, None if setting else StateClass.MEASUREMENT)


def energy(name: str, description: str, icon: str) -> Field:
    # Jackery reports hundredths of a kWh. Home Assistant keeps the existing Wh unit.
    return Field(name, description, icon, DeviceClass.ENERGY, UnitOfEnergy.WATT_HOUR, StateClass.TOTAL_INCREASING, multiplier=10)


def percentage(name: str, description: str, *, setting: bool = False) -> Field:
    return Field(name, description, "mdi:battery", None if setting else DeviceClass.BATTERY, PERCENTAGE, None if setting else StateClass.MEASUREMENT)


def temperature(name: str, description: str) -> Field:
    return Field(name, description, "mdi:thermometer", DeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, StateClass.MEASUREMENT, divisor=10)


def enumeration(name: str, description: str, icon: str, states: dict[int, str]) -> Field:
    return Field(name, description, icon, DeviceClass.ENUM, states=states)


def diagnostic(name: str, description: str, icon: str, *, text: bool = False) -> Field:
    return Field(name, description, icon, text=text, diagnostic=True)


GRID_IN = "mdi:transmission-tower-import"
GRID_OUT = "mdi:transmission-tower-export"
SOLAR = "mdi:solar-power"
BATTERY_IN = "mdi:battery-plus"
BATTERY_OUT = "mdi:battery-minus"
EPS = "mdi:power-socket-eu"
LOAD = "mdi:home-lightning-bolt"
CONFIG = "mdi:cog-outline"
CONNECTION = {0: "disconnected", 1: "connected"}
TOGGLE = {0: "disabled", 1: "enabled"}

# Only exact, documented fields produce entities. Several 1.6.0 snapshots
# contain valid JSON with truncated or duplicated key fragments.
COMMON_FIELDS: dict[str, Field] = {
    "batNum": Field("Battery pack count", "Number of battery packs reported by this scope.", "mdi:battery-multiple"),
    "batInPw": power("Battery charging power", "Power flowing into the battery.", BATTERY_IN),
    "batOutPw": power("Battery discharging power", "Power flowing out of the battery.", BATTERY_OUT),
    "batSoc": percentage("Battery state of charge", "Charge level reported by the main battery controller."),
    "soc": percentage("BMS state of charge", "Charge level reported in the combined battery data."),
    "cellTemp": temperature("Battery cell temperature", "Cell temperature reported by the battery management system."),
    "minCellTemp": temperature("Minimum cell temperature", "Lowest cell temperature reported by the battery management system."),
    "maxCellTemp": temperature("Maximum cell temperature", "Highest cell temperature reported by the battery management system."),
    "batState": diagnostic("Battery state code", "Battery state code reported by the BMS. Its full code table is unverified.", "mdi:battery-alert-variant-outline"),
    "pvPw": power("Solar PV power", "Instantaneous power from all photovoltaic inputs in this scope.", SOLAR),
    "sysTotalPvPw": power("Total system solar PV power", "Instantaneous photovoltaic power across the combined system.", SOLAR),
    "inOngridPw": power("SolarVault on-grid input power", "Power entering the unit through its grid-connected AC port.", GRID_IN),
    "outOngridPw": power("SolarVault on-grid output power", "Power leaving the grid-connected AC port, including power that local loads may consume.", GRID_OUT),
    "ongridStat": enumeration("On-grid connection", "Whether the inverter is connected on its grid side.", "mdi:transmission-tower", CONNECTION),
    "swEps": enumeration("EPS output setting", "Configured enable state of the emergency backup output.", EPS, TOGGLE),
    "swEpsState": enumeration("EPS output state", "Actual state of the emergency backup output.", EPS, {0: "off", 1: "on"}),
    "swEpsInPw": power("EPS input power", "Power entering through the emergency backup AC path.", EPS),
    "swEpsOutPw": power("EPS output power", "Power supplied through the emergency backup AC path.", EPS),
    "wip": diagnostic("Wi-Fi IPv4 address", "IPv4 address assigned to the Wi-Fi interface.", "mdi:ip-network-outline", text=True),
    "pvMaxChgPower": power("PV charge power limit", "Maximum charge power available from the photovoltaic inputs according to the controller.", SOLAR, setting=True),
}

ENERGY_FIELDS = {
    "batChgEgy": energy("Battery charge energy", "Cumulative energy charged into the battery.", BATTERY_IN),
    "batDisChgEgy": energy("Battery discharge energy", "Cumulative energy discharged from the battery.", BATTERY_OUT),
    "pvEgy": energy("Solar generation energy", "Cumulative energy produced by all photovoltaic inputs.", SOLAR),
    "inOngridEgy": energy("On-grid AC input energy", "Cumulative energy received through the grid-connected AC port.", GRID_IN),
    "outOngridEgy": energy("On-grid AC output energy", "Cumulative energy delivered through the grid-connected AC port.", GRID_OUT),
    "inEpsEgy": energy("EPS input energy", "Cumulative energy received through the emergency backup AC path.", EPS),
    "outEpsEgy": energy("EPS output energy", "Cumulative energy delivered through the emergency backup AC path.", EPS),
    "acOtBatEgy": energy("AC to battery energy", "Cumulative energy sent from the AC input to the battery.", BATTERY_IN),
    "acOtOngridEgy": energy("AC to grid energy", "Cumulative energy routed from the AC input to the on-grid output.", GRID_OUT),
    "batOtAcEgy": energy("Battery to AC load energy", "Cumulative battery energy routed to the AC load output.", BATTERY_OUT),
    "batOtGridEgy": energy("Battery to grid energy", "Cumulative battery energy routed to the on-grid output.", GRID_OUT),
    "ongridOtAcLoadEgy": energy("Grid to AC load energy", "Cumulative grid energy routed to the AC load output.", LOAD),
    "ongridOtBatEgy": energy("Grid to battery energy", "Cumulative grid energy used to charge the battery.", BATTERY_IN),
    "pvOtAcEgy": energy("Solar to AC load energy", "Cumulative solar energy routed to the AC load output.", SOLAR),
    "pvOtBatEgy": energy("Solar to battery energy", "Cumulative solar energy used to charge the battery.", SOLAR),
    "pvOtOngridEgy": energy("Solar to grid energy", "Cumulative solar energy routed to the on-grid output.", SOLAR),
    "inCtEgy": energy("CT import energy", "Cumulative grid import energy recorded by the CT meter.", GRID_IN),
    "outCtEgy": energy("CT export energy", "Cumulative grid export energy recorded by the CT meter.", GRID_OUT),
    "inMeterEgy": energy("Meter import energy", "Cumulative grid import energy reported by the linked meter.", GRID_IN),
    "outMeterEgy": energy("Meter export energy", "Cumulative grid export energy reported by the linked meter.", GRID_OUT),
}

SIGNAL = DeviceClass.SIGNAL_STRENGTH
DEVICE_FIELDS = {
    "ability": diagnostic("Device capability flags", "Bitmask advertising the hardware and features supported by the main unit.", "mdi:chip"),
    "autoStandby": enumeration("Standby mode", "Current standby mode selected on the main unit.", "mdi:sleep", {0: "invalid", 1: "standby", 2: "on"}),
    "eip": diagnostic("Ethernet IPv4 address", "IPv4 address assigned to the wired interface.", "mdi:ip-network-outline", text=True),
    "emac": diagnostic("Ethernet MAC address", "Hardware address reported by the wired interface.", "mdi:ethernet", text=True),
    "ethPort": enumeration("Ethernet link", "Link status of the wired network port.", "mdi:ethernet", CONNECTION),
    "mac": diagnostic("Wi-Fi MAC address", "Hardware address reported by the Wi-Fi interface.", "mdi:wifi", text=True),
    "wname": diagnostic("Wi-Fi network name", "SSID of the Wi-Fi network reported by the main unit.", "mdi:wifi", text=True),
    "wsig": Field("Wi-Fi signal strength", "Received Wi-Fi signal strength at the SolarVault.", "mdi:wifi", SIGNAL, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, StateClass.MEASUREMENT, diagnostic=True),
    "maxGridStdPw": power("Grid standby power limit", "Maximum grid standby power advertised by the main unit.", GRID_IN, setting=True),
    "maxInvStdPw": power("Inverter standby power limit", "Maximum inverter standby power advertised by the main unit.", "mdi:current-ac", setting=True),
    "maxIotNum": diagnostic("Accessory limit", "Maximum number of smart accessories supported by the main unit.", "mdi:devices"),
    "maxOutPw": power("Maximum device output power", "Output power ceiling reported by the main unit.", GRID_OUT, setting=True),
    "socChgLimit": percentage("Battery charge limit", "Configured upper state-of-charge limit for normal charging.", setting=True),
    "socDischgLimit": percentage("Battery discharge limit", "Configured lower state-of-charge limit for normal discharge.", setting=True),
    "socForceChg": enumeration("Forced charging", "Whether the controller requests forced battery charging.", "mdi:battery-charging", TOGGLE),
    "stackInPw": power("Inverter stack input power", "Power entering the inverter stack.", "mdi:current-ac"),
    "stackOutPw": power("Inverter stack output power", "Power leaving the inverter stack.", "mdi:current-ac"),
    "deviceSn": diagnostic("Main unit serial number", "Serial identifier reported by the main unit.", "mdi:identifier", text=True),
}

SYSTEM_FIELDS = {
    "gridInPw": power("Grid import power", "Import power reported by the system's grid meter channel.", GRID_IN),
    "gridOutPw": power("Grid export power", "Export power reported by the system's grid meter channel.", GRID_OUT),
    "inGridSidePw": power("Grid-side input power", "Power flowing into the system on its grid side.", GRID_IN),
    "outGridSidePw": power("Grid-side output power", "Power flowing out of the system on its grid side.", GRID_OUT),
    "otherLoadPw": power("Household load power", "Estimated power demand of household loads outside the SolarVault system.", LOAD),
    "energyPlanPw": power("Energy plan power", "Power target calculated by the energy management plan.", "mdi:chart-timeline-variant"),
    "chargePlanPw": power("Charge plan power", "Battery charge power target calculated by the current plan.", "mdi:battery-charging"),
    "defaultPw": power("Default household load power", "Configured fallback load power used by the control model.", LOAD, setting=True),
    "standbyPw": power("Standby power threshold", "Configured power threshold used by standby control.", "mdi:sleep", setting=True),
    "maxSysInPw": power("Maximum system input power", "Maximum permitted input power for the combined system.", GRID_IN, setting=True),
    "maxSysOutPw": power("Maximum system output power", "Maximum permitted output power for the combined system.", GRID_OUT, setting=True),
    "maxFeedGrid": power("Grid export limit", "Configured grid feed-in ceiling. Actual export depends on load, available power, and firmware limits.", GRID_OUT, setting=True),
    "isFollowMeterPw": enumeration("Follow smart meter", "Whether the SolarVault uses the configured smart meter to adjust its output.", "mdi:meter-electric", TOGGLE),
    "ctStat": enumeration("CT meter connection", "Whether the SolarVault reports a connected current-transformer meter.", "mdi:meter-electric", CONNECTION),
    "gridSate": enumeration("Grid meter link", "Whether the system reports a linked grid meter.", "mdi:meter-electric", {0: "not_linked", 1: "linked"}),
    "isAutoStandby": enumeration("Automatic standby", "Whether the system is allowed to enter standby automatically.", "mdi:sleep", TOGGLE),
    "offGridDown": enumeration("Automatic EPS shutdown", "Whether off-grid operation may shut down automatically after the configured delay.", EPS, TOGGLE),
    "offGridTime": Field("EPS shutdown delay", "Configured wait before automatic shutdown in off-grid operation.", "mdi:timer-outline", DeviceClass.DURATION, UnitOfTime.SECONDS),
    "tempUnit": enumeration("Temperature display unit", "Temperature display preference set on the device.", "mdi:thermometer", {0: "celsius", 1: "fahrenheit"}),
    "funcEnable": diagnostic("Function enable flags", "Bitmask of enabled system functions.", "mdi:flag-outline"),
    "stat": enumeration("System operating status", "Overall operating status reported by the combined system.", "mdi:state-machine", dict(enumerate(("normal", "waiting", "alarm", "fault", "standby", "low_power", "fast_charging")))),
    "workModel": enumeration("Energy management mode", "Operating strategy selected for the combined SolarVault system.", CONFIG, {2: "self_consumption", 3: "battery_priority", 4: "custom", 5: "time_of_use", 7: "dynamic_tariff", 8: "smart"}),
    "wpc": diagnostic("Storm warning location code", "Location configuration code used by the storm warning feature. Zero indicates that a location needs to be configured.", "mdi:map-marker-outline"),
    "wps": enumeration("Storm warning setting", "Whether automatic storm warnings are enabled on this SolarVault.", "mdi:weather-lightning", TOGGLE),
}

PV_FIELDS = {
    "commState": diagnostic("communication code", "Communication status code reported for this photovoltaic input.", "mdi:connection"),
    "pvPw": power("power", "Instantaneous power produced by this photovoltaic input.", SOLAR),
    "egy": energy("energy", "Cumulative energy produced by this photovoltaic input.", SOLAR),
}

ACCESSORY_FIELDS = {
    "deviceSn": diagnostic("serial number", "Serial identifier reported by this accessory.", "mdi:identifier", text=True),
    "wip": COMMON_FIELDS["wip"],
    "commMode": enumeration("communication mode", "Whether this accessory communicates over the local network or the cloud.", "mdi:lan-connect", {1: "lan", 2: "cloud"}),
    "commState": enumeration("communication state", "Whether this accessory is currently reachable by the SolarVault.", "mdi:connection", {0: "offline", 1: "online"}),
    "devType": diagnostic("device type code", "Jackery accessory device type identifier.", "mdi:devices"),
    "subType": diagnostic("device subtype code", "Jackery model subtype identifier for this accessory.", "mdi:devices"),
    "deviceName": diagnostic("name", "Name stored for this accessory.", "mdi:label-outline", text=True),
    "scanName": diagnostic("model identifier", "Discovery model identifier reported for this accessory.", "mdi:label-outline", text=True),
}
BATTERY_FIELDS = {
    **ACCESSORY_FIELDS,
    "batSoc": percentage("state of charge", "Charge level of this battery pack."),
    "cellTemp": temperature("cell temperature", "Cell temperature reported by this battery pack."),
    "inPw": power("charging power", "Power entering this battery pack.", BATTERY_IN),
    "outPw": power("discharging power", "Power leaving this battery pack.", BATTERY_OUT),
    "inEgy": energy("charge energy", "Cumulative energy charged into this battery pack.", BATTERY_IN),
    "outEgy": energy("discharge energy", "Cumulative energy discharged from this battery pack.", BATTERY_OUT),
    "version": diagnostic("firmware version", "Firmware version reported by this battery pack.", "mdi:chip", text=True),
    "isFirmwareUpgrade": Field("firmware update in progress", "Whether the battery pack reports an active firmware upgrade.", "mdi:chip", binary=True, diagnostic=True),
}
METER_FIELDS = {
    **ACCESSORY_FIELDS,
    "inPw": power("import power", "Active power measured in the import direction.", GRID_IN),
    "outPw": power("export power", "Active power measured in the export direction.", GRID_OUT),
    "inEgy": energy("import energy", "Cumulative energy measured in the import direction.", GRID_IN),
    "outEgy": energy("export energy", "Cumulative energy measured in the export direction.", GRID_OUT),
    "funForm": diagnostic("measurement mode code", "Measurement mode code reported by this meter.", CONFIG),
    "schePhase": enumeration("power-following phase", "Meter phase selected for power following.", "mdi:sine-wave", {1: "l1", 2: "l2", 3: "l3", 4: "aggregate"}),
    "enMask": diagnostic("enabled channels", "Bitmask indicating the active measurement channels on this meter.", "mdi:flag-outline"),
}
PLUG_FIELDS = {
    **ACCESSORY_FIELDS,
    "inPw": power("input power", "Power entering this smart plug.", "mdi:power-plug"),
    "outPw": power("output power", "Power supplied by this smart plug.", "mdi:power-plug"),
    "inEgy": energy("input energy", "Cumulative energy entering this smart plug.", "mdi:power-plug"),
    "outEgy": energy("output energy", "Cumulative energy supplied by this smart plug.", "mdi:power-plug"),
    "switchSta": enumeration("relay state", "Reported state of this smart plug's relay.", "mdi:power-plug", {0: "off", 1: "on"}),
    "sysSwitch": enumeration("system control", "Whether the SolarVault may control this smart plug.", CONFIG, TOGGLE),
    "socketPri": enumeration("output priority", "Whether priority is enabled for this smart plug.", CONFIG, TOGGLE),
}
FIRMWARE_FIELDS = {
    "versionId": diagnostic("firmware version identifier", "Installed version identifier reported by the SolarVault's Bluetooth OTA version query.", "mdi:chip", text=True),
    "status": diagnostic("firmware status code", "OTA version query status code for this module.", "mdi:cellphone-arrow-down"),
}
STORM_FIELDS = {
    "alertId": diagnostic("alert identifier", "Identifier of this weather alert.", "mdi:weather-lightning", text=True),
    "startTs": Field("start", "Scheduled start time of this weather plan.", "mdi:clock-start", DeviceClass.TIMESTAMP),
    "endTs": Field("end", "Scheduled end time of this weather plan.", "mdi:clock-end", DeviceClass.TIMESTAMP),
    "manual": enumeration("activation source", "Whether this weather plan was created automatically or manually.", "mdi:weather-lightning", {0: "automatic", 1: "manual"}),
    "status": diagnostic("state code", "Firmware execution status code for this weather plan.", "mdi:weather-lightning"),
}
ACCESSORY_GROUPS = {
    "battery": ("Battery pack", BATTERY_FIELDS),
    "meter": ("Smart meter", METER_FIELDS),
    "plug": ("Smart plug", PLUG_FIELDS),
    "firmware": ("Module", FIRMWARE_FIELDS),
}

# n denotes the negative/export direction. The L2 prefix is the second set
# of channels on a compatible meter, independent of the phase named L2.
for prefix, channel in (("", ""), ("l2", "secondary ")):
    for phase, phase_name in zip("abct", ("L1", "L2", "L3", "aggregate"), strict=True):
        for sign, direction, icon in (("", "import", GRID_IN), ("n", "export", GRID_OUT)):
            base = f"{phase}{sign}Phase"
            stem = prefix + (base[0].upper() + base[1:] if prefix else base)
            label = f"{channel}{phase_name} {direction}"
            METER_FIELDS[f"{stem}Pw"] = power(f"{label} power", f"Instantaneous {direction} power for the meter's {channel}{phase_name} channel.", icon)
            METER_FIELDS[f"{stem}Egy"] = energy(f"{label} energy", f"Cumulative {direction} energy for the meter's {channel}{phase_name} channel.", icon)


def _scoped_fields(scope: str, extra: dict[str, Field]) -> dict[str, Field]:
    result = {}
    for key, field in (COMMON_FIELDS | ENERGY_FIELDS | extra).items():
        path = f"{scope}.{key}"
        if scope == "system" and key not in extra:
            result[path] = replace(field, name=f"System {field.name[0].lower()}{field.name[1:]}", description=field.description + " Source is the combined-system response.")
        else:
            result[path] = field
    for index in range(1, 5):
        result[f"{scope}.pv{index}Egy"] = energy(
            f"{'System ' if scope == 'system' else ''}PV{index} energy",
            f"Cumulative energy produced by solar input {index} in the {scope} response.",
            SOLAR,
        )
        for key, field in PV_FIELDS.items():
            result[f"{scope}.pv{index}.{key}"] = replace(field, name=f"{'System ' if scope == 'system' else ''}PV{index} {field.name}", description=f"{field.description} Solar input {index}.")
    return result


FIELD_METADATA = _scoped_fields("telemetry", DEVICE_FIELDS) | _scoped_fields("system", SYSTEM_FIELDS)


def field_for(path: str) -> Field | None:
    """Look up exact or structured BLE fields without inferring units from suffixes."""
    if path in FIELD_METADATA:
        return FIELD_METADATA[path]
    match path.split("."):
        case ["accessories", group, serial, key] if group in ACCESSORY_GROUPS and ACCESSORY_ID.fullmatch(serial):
            label, fields = ACCESSORY_GROUPS[group]
            if field := fields.get(key):
                return replace(field, name=f"{label} {serial[-4:]} {field.name}")
        case ["weather", index, key] if index.isdigit() and (field := STORM_FIELDS.get(key)):
            return replace(field, name=f"Storm plan {int(index) + 1} {field.name}")
    return None


def read_fields(paths: dict[str, Any], *, binary: bool = False) -> dict[str, Field]:
    """Select verified paths for the correct Home Assistant platform."""
    return {path: field for path in paths if path not in CONTROL_PATHS and (field := field_for(path)) is not None and field.binary is binary}
