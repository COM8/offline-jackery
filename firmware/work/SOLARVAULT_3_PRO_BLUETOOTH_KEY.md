# SolarVault 3 Pro 1.6.0 Bluetooth key

The main controller assembles the **16-byte Bluetooth AES key locally at startup**. The inputs are the device serial number and a second device identity string that the firmware labels `guuid`. Jackery's HTTPS API supplies a matching key to the app or Home Assistant. The firmware trace establishes how the unit obtains its own key. Jackery's server-side implementation remains unverified.

## On the SolarVault

1. The BEMS Bluetooth task initializes its local protocol state before handling incoming commands. The initializer obtains the serial number and `guuid` from the device's saved identity data. The identity getters check for populated records with valid markers. The serial getter also accepts an older record layout. The fallback branches format identity bytes from the main controller's factory-programmed unique-device-ID registers. [GigaDevice GD32F4xx user manual, section 1.6.2](https://www.gd32mcu.com/data/documents/userManual/GD32F4xx_User_Manual_Rev3.3.pdf)
2. The initializer at `0x0803af9c` builds a 16-byte key as ASCII: lowercase serial characters 1–4, followed by lowercase serial characters 12–15, followed by `guuid` characters 5–12. In zero-based Python slices, this is `(serial[:4] + serial[11:15]).lower() + guuid[4:12].lower()`. The serial conversion at `0x080350b8` only changes ASCII `A`–`Z` to lowercase. This is deterministic identity assembly, not AES key derivation; the same inputs produce the same key across restarts.
3. Both the receive wrapper at `0x08075574` and the response wrapper at `0x08078e84` pass the same buffer to the AES setup routine. Its 16-byte input and 176-byte schedule identify AES-128. The BLE frame's separate initialization vector is passed separately to AES-CBC. It varies by frame and leaves the main key unchanged.

## In the app and Home Assistant

The Android app's `DeviceBluetoothApi` asks Jackery for `device/bluetoothKey` with `deviceSn` and `guid`. The official app's Bluetooth scan flow supplies a GUID from its scan result. The Home Assistant setup logs in, reads the account's systems with `device/system/list`, and supplies the system's API device ID as the `guid` in the dedicated key lookup. It can also use the `bluetoothKey` returned in the system list. The client Base64-decodes the response and uses the bytes as the AES key. The firmware's `guuid` string and the API's `guid` parameter appear in different interfaces. Home Assistant's use of the API device ID does not establish that they contain the same bytes. [Home Assistant API client](../../custom_components/offline_jackery/api.py) · [BLE codec](../../custom_components/offline_jackery/protocol.py) · [Android API class](../../jackery-app/jadex/sources/com/hbxn/jackery/http/api/home/DeviceBluetoothApi.java)

This explains why an already configured integration can keep using Bluetooth without internet access. The server is involved in obtaining the key for the client. The SolarVault can initialize its side using local identity data.

## What the Bluetooth broadcast exposes

BEMS passes the serial and the same `guuid` data used for key assembly to the Bluetooth coprocessor in its broadcast setup. The Android app 2.1.1 obtains the serial and decodes a GUID from Bluetooth scan data locally, before it asks Jackery for a key. The app uses the decoded GUID for that request. Together these traces indicate that passive Bluetooth information is sufficient in principle on firmware 1.6.0. The broadcast can encode its fields, so a generic scan showing only the device name, Bluetooth address, and serial is insufficient evidence of what the full scan data contains. [Android scan parser](../../jackery-app/jadex/sources/za/C20472e.java)

## Evidence and limits

The analysis used REA's Ghidra provider on the 1.6.0 BEMS payload, SHA-256 `51ec0789dc7c2ef3ccec753e07d0d6ae1bb77dcc83769e714817d875e650cece`. The diagnostic strings for Bluetooth initialization, failed command decryption, and failed response encryption anchored the trace. I followed the calls to the two identity getters and the shared AES setup, then checked the Thumb instructions for the hardware-ID fallback and AES inputs. The Android app inspected was version 2.1.1. [REA index and payload](REA_INDEX.md)

The derivation's inputs are device identifiers, so the AES key's length does not establish the secrecy of the underlying inputs. This review did not capture the radio traffic of a production unit or compare a derived key with a server-issued one. Exact over-the-air coverage on the user's unit, differences across firmware versions, and whether the backend stores or derives the key remain unverified.
