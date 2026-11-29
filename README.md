# Offline Jackery

Do you also want to be able to run your Jackery battery completely offline without any dependence on any cloud that could go down?

Well, then this Home Assistant integration is just for you!
Normal device operation is completely local. Jackery cloud access is used when you sign in to retrieve the device-specific Bluetooth key or explicitly request firmware download URLs.

> [!WARNING]
> This integration is experimental. Commands affecting EPS output or grid export
> can affect attached equipment and regulatory compliance. Test cautiously.
>
> This project is based on reverse engineering and is not affiliated with or supported by Jackery.

## Features

### Direct Bluetooth Connection

Read live battery, solar, grid and backup power data directly from the SolarVault. The integration also reads supported battery packs, smart meters, plugs, module versions and weather plans over Bluetooth. Entity details include a description and the original protocol field. Controls are available for backup output, meter following, grid export limits and local meter selection.

![Example of a Jackery SolarVault 3 Pro in Home Assistant](setup/hass-example.png)

### Offline Mode For Shelly Pro 3EM

Up until now if you had a [Shelly Pro 3EM](https://www.shelly.com/products/shelly-pro-3em-x1) and wanted to add it to your Jackery device you had to:
1. Register it with your Shelly Cloud (booo!).
2. Link your Shelly Cloud account with your Jackery Cloud account (double booo!).

You were unable change anything since the Jackery app always went through the Jackery/Shelly Cloud. Yes, there is some kind of "offline fallback mode" where the Jackery battery talks direktly to the Shelly, but still cloud!!!!

|        |       |       |
| ------ | ----- | ----- |
| **Before** | ![Before setup with cloud](setup/Pro_3EM-P1_Meter-Bridge-Before.svg) | You need your Shelly and Jackery Cloud to be linked for it to work. |
| **After**  | ![After setup without cloud](setup/Pro_3EM-P1_Meter-Bridge-After.svg) | Home Assistant simulates a local [HomeWizard P1 Meter](https://www.homewizard.com/de-at/p1-meter/) which your battery can connect to directly without requiring a cloud. |

This is not acceptable

## Supported Devices

* [Jackery SolarVault 3 Pro](https://de.jackery.com/products/solarvault-3-pro)  (`HOME_011`, model code `3001`)
* [Shelly Pro 3EM](https://www.shelly.com/products/shelly-pro-3em-x1)

I'm open to support more devices. Those are just the ones I have access to and was able to validate my code on. Feel free to create an issue/merge request if you were able to get it running on more devices than those listed above.

## Installation with HACS

1. In HACS, open **Custom repositories**.
2. Add `https://github.com/COM8/offline-jackery` as an **Integration** repository.
3. Download **Offline Jackery** and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration** and select **Offline Jackery**.

## Setup

Choose **New Jackery SolarVault → Try automatic Bluetooth setup (recommended)**. Home Assistant scans for nearby SolarVaults, calculates the key from the device's Bluetooth advertisement, and verifies it by reading the device status. If several units are found, select yours by serial number. Choose **Add device** once verification succeeds.

If automatic setup fails, choose **Sign in to Jackery to retrieve the key**. You can also choose sign-in from the setup menu. Enter your account credentials and, for email login, your two-letter account region. Select the SolarVault from your account, then complete Bluetooth verification. Home Assistant uses the password and session token only during setup.

If you already have the Base64 key, choose **Enter an existing Bluetooth key** and select or enter the SolarVault serial number.

The Bluetooth key and selected Bluetooth address are stored in Home Assistant's config-entry storage. Protect Home Assistant backups and its `.storage` directory, because Home Assistant does not provide a general encrypted secret store for config-entry values.

### Show firmware download URLs

In **Developer Tools → Actions**, choose **Offline Jackery: Show firmware download URLs**. Select your SolarVault config entry, choose email or phone login, and enter the Jackery account and password. Email login also requires the same two-letter region code used during setup. The action returns the current and target versions, update status, and any available firmware module URLs. It only queries OTA metadata; it does not start an update or download a file.

If Jackery reports a different target version and the cloud lookup yields no URLs, the action reads the installed module versions over Bluetooth and uses them to look up the download links. Keep the SolarVault reachable from Home Assistant's Bluetooth adapter or proxy for this fallback.

The credentials and session token are used only for this call and are not stored by the integration. Use the action interactively rather than saving a password in an automation. If the device has no offered update, the `urls` field may be empty.

The following is an example response for an update from `1.5` to `1.6`:
```yaml
device_sn: HOXXXXXXXXXXXX
current_version: '1.5'
target_version: 1.6.0
update_status: 0
urls:
  DIY: https://s3.ap-southeast-1.amazonaws.com/ht-sg-iotpro/20261020/11/d60360769144deba8da8e7a5fd45d634.mhbin
  PCSAC: https://s3.ap-southeast-1.amazonaws.com/ht-sg-iotpro/20261109/11/55541962872a61b64407e576f7b63bf6.hbin
  PCSDC: https://s3.ap-southeast-1.amazonaws.com/ht-sg-iotpro/20261109/11/45fab7130ff51da3380ca238ff99491c.hbin
```


## Smart meter bridges

In Home Assistant, go to **Offline Jackery → Add device → Local Shelly Pro 3EM bridge** and choose the meter type to emulate. All three options require a local Shelly Pro 3EM. The bridge forwards its readings to the SolarVault using the selected meter protocol.

Choose **Homey Energy Dongle** for the fastest updates. It pushes fresh readings every **500 ms** when the Shelly responds in time. HomeWizard P1 and Jackery Smart Meter 3P read the Shelly every **1 second** and serve the latest reading when the SolarVault polls. The SolarVault polls the 3P meter about every **2 seconds**.

### Local Shelly Pro 3EM <-> HomeWizard P1 Meter Bridge

1. In the bridge menu, choose **HomeWizard P1 Meter bridge**.
2. Enter the Shelly's local address and the Home Assistant host's LAN IPv4 address. The latter must be reachable by your Jackery device.
3. Keep the generated virtual meter serial. SolarVault connects to TCP port **80** on the advertised IPv4 address. Use port 80 for the listener or forward that port to your configured listener.
4. On the SolarVault device page in Home Assistant, choose the P1 bridge from **Smart-meter source**. This binds the meter over the integration's Bluetooth connection. You can also add the HomeWizard P1 Meter through the Jackery app.

|     |     |
| --- | --- |
| <img src="setup/setup-1.png" height="350"> | Click on the `+` on the top right. |
| <img src="setup/setup-2.png" height="350"> | Click on `Add smart devices`. |
| <img src="setup/setup-3.png" height="350"> | Click on `Home Wizard P1 Meter`. |
| <img src="setup/setup-4.png" height="350"> | Your fake device should show up, select it and click on `Add`. |
| <img src="setup/setup-5.png" height="350"> | Click on `Complete`. |
| <img src="setup/setup-6.png" height="350"> | Under `Devices` in your Jackery app, you should be able to find the device and see the current power flow. |

Each entry polls only the Shelly's local Gen2 RPC API, serves HomeWizard API v1 over HTTP, and advertises `_hwenergy._tcp.local.` with the complete HomeWizard TXT metadata. No Shelly or Jackery cloud is involved after initial setup. If the Shelly uses authentication, its password is stored in Home Assistant's config-entry storage. Keep Home Assistant, the Shelly, and SolarVault on the same trusted LAN/VLAN; this emulated HomeWizard endpoint is intentionally unauthenticated.

### Jackery Smart Meter 3P bridge

In the bridge menu, choose **Jackery Smart Meter 3P bridge**, enter the Shelly address and the Home Assistant host's LAN IPv4 address, and keep port **80**. Use a stable virtual serial of 6–15 letters or digits and a generated hexadecimal bind key. The key is advertised on the LAN as part of the service name.

On the SolarVault device page, choose the 3P bridge from **Smart-meter source** to bind locally over Bluetooth and use the sum of all three phases. The Android app's accessory list separately depends on Jackery's cloud recognizing the serial and bind key. Existing 3P mock entries with valid serials use the new routes after reloading. A serial longer than 15 characters needs to be replaced by creating a new bridge entry because the firmware cannot read it from the TXT record.

Both bridges can share the same listener. To check them from another LAN host, request `/api/v1/data` for HomeWizard or `/device_info` followed by `/api/measurement` for 3P. Both measurement routes return HTTP 503 when Shelly data is unavailable or stale. Verify the import/export sign against a known load before relying on power following. The 3P bridge provides phase and total active power, phase voltages, and phase currents. Live operation of the 3P implementation remains to be verified with a SolarVault.

### Homey Energy Dongle bridge

1. In the bridge menu, choose **Homey Energy Dongle bridge**.
2. Enter the Shelly Pro 3EM address and the Home Assistant host’s LAN IPv4 address. Keep the generated four-character dongle ID. The default WebSocket port is **80**.
3. On the SolarVault device page, choose the Homey bridge under **Smart-meter source** to bind it over Bluetooth.

The bridge streams DSMR telegrams over `ws://<home-assistant-ip>:<port>/ws`. You can check the stream from another host on the LAN. The bridge works offline and can share the listener with the P1 and 3P bridges. [Homey Local API](https://support.homey.app/hc/en-us/articles/18985951863452-Homey-Energy-Dongle-Local-API)

## Operation

Home Assistant refreshes the device every five seconds while it is reachable.
If Bluetooth disconnects, the integration reconnects using exponential backoff, capped at 64 seconds. The standard Home Assistant entity update action can be used for an immediate refresh, and the **Refresh status** button bypasses reconnect backoff.

The currently verified writable entities are:

- **Off-grid / EPS output** switch
- **Smart-meter power following** switch
- **Maximum grid feed-in power** number (0 to the reported device maximum, in
  10 W increments)

The grid feed-in setting is a ceiling, not an instantaneous power target. Actual export still depends on PV production, battery state, local load, metering, and firmware safety rules.

Enable debug logging temporarily with:

```yaml
logger:
  logs:
    custom_components.offline_jackery: debug
```

## Development

Open this repository in the supplied dev container, then run:

```bash
scripts/setup
scripts/develop
```

Lint and test with:

```bash
scripts/lint
pytest
```

## Reverse Engineering

This project started out by reverse engineering the Jackery Android app. But for further features it relies on firmware update revere engineering.

### Android App

This section details how to get started with revere engineering the Android App <-> SolarVault 3 Pro communication and interaction.

1. Download the [`Jackery`](https://play.google.com/store/apps/details?id=com.hbxn.jackery) app from the Google Play Store. For this, you can use, for example [APK Pure](https://apkpure.com/de/jackery/com.hbxn.jackery).
2. Once downloaded unzip the downloaded file.
3. Once you have the APK, you can also use [JADX](https://github.com/skylot/jadx). Most of the code is written in Java/Kotlin, which will not be able to be decompiled from Java byte code nicely.

Once decompiled use your favorite (local) LLM and tell it to make sense out of all this (partially) obfuscated Java code.

### Update Binary

1. Wait until the Jackery app offers a firmware update for your SolarVault 3 Pro. Before installing it, run **Offline Jackery: Show firmware download URLs** in Home Assistant under **Developer Tools → Actions**. [Action setup](#show-firmware-download-urls)
2. Download the files listed under `urls` and keep their original names. Extract the `.mhbin` and `.hbin` payloads with `firmware/work/unpack.py`. [Extraction instructions](firmware/work/README.md#reproduce-the-extraction)
3. Use your favorite LLM with [REA](https://github.com/morluto/rea) to start the analysis. 
