# SolarVault 3 Pro 1.6.0 firmware and smart meters

The mock behavior described in the original findings below predates the bridge fixes. The [bridge setup instructions](../../README.md#local-shelly-pro-3em---homewizard-p1-meter-bridge) describe the current implementation.

The BEMS firmware has a local client for Jackery smart meters. The existing 3P mock advertises an instance name the Android app can parse, but its empty TXT record gives the SolarVault firmware none of the identity and address fields it uses. The mock also lacks the initial `GET /device_info` route and returns HTTP 503 for `GET /api/measurement`. These are three independent gaps. The app adds a separate cloud lookup for the serial and bind key before it displays an accessory.

The local meter client uses plain HTTP. BEMS also ships two RSA private keys and three X.509 certificates. The observed use of one certificate and its paired key is in an MQTT TLS connection path. Their presence does not explain the local 3P mock failure.

## Scope and artifact identity

The analyzed OTA release is 1.6.0. The primary image is [HTH0011-BEMS0002.bin](payloads/HTH0011-BEMS0002.bin), internal version `V0.00.032`, 768,876 bytes, SHA-256 `51ec0789dc7c2ef3ccec753e07d0d6ae1bb77dcc83769e714817d875e650cece`. The BMS and both PCS images received a focused static marker scan. The detailed network call trace is from BEMS. The [container notes](README.md) and [manifest](manifest.json) record the four payloads, CRCs, and board architecture evidence. The three OTA file hashes and the regenerated manifest matched the existing records. The BEMS image refers to a companion ESP32 upgrade target, but the four extracted members contain no identified ESP32 app image.

This is static analysis with no physical 3P trace. It establishes client behavior in the selected build. It does not establish what a particular accessory publishes on the LAN, whether the production backend will accept a particular identity, or whether this code matches the firmware currently running on a given unit. Addresses below are flash virtual addresses unless labeled as file offsets. Function names such as `FUN_0801bb78` are Ghidra labels.

## 1. App discovery and binding

I compared the BEMS results against the separately supplied, already decompiled Android app in `jackery-app/jadex/sources`. The Android scanning logic is independent of the BEMS TXT callback.

- `ScanJackerySmartAccessoriesVM.processMdnsBatch` browses `_jackery_power._tcp.` and `_jackery_plug._tcp.`. It splits the service instance name on hyphens, takes component 2 as `deviceSn`, and parses component 3 with signed `Integer.parseInt(value, 16)` as `bindKey`. This path checks the component count and does not compare the first component to a fixed prefix. The physical meter's exact instance prefix remains unverified.
- The app sends `{deviceSn, bindKey}` pairs to `device/accessories/exists` in `deviceSnInfos`. It populates the list with returned accessories whose status is 0 or 2. Successful LAN resolution therefore does not guarantee that the item appears in the app. A generated serial/key pair may fail the cloud lookup even when its DNS-SD packet is valid.
- The app identifies the multi-phase product as `ACC_CT_907`, model code **4003**, or scan name `HTO907A`. `ACC_CT_906` is 4002. The code uses an energy-phase selection dialog for model 4003. `DeviceAccessoriesBindApi` defines `device/accessories/bind` with the parent identity and accessory items that include `deviceSn`, `modelCode`, `devType`, `subType`, `scanName`, `params`, and `bindKey`. This documents the app request. The firmware's local search requires a pre-existing binding.
- BEMS `0x08065e94` parses `deviceSn`, `devType`, `subType`, `linkType`, `scanName`, `param`, and `bindKey` into an accessory configuration record. This routine stores `param` and `bindKey` in 16-bit fields. An end-to-end 3P provisioning command remains unverified. The repo's existing P1 Bluetooth binding helper covers the HomeWizard path.

App reference locations under `jackery-app/jadex/sources` are `com/hbxn/jackery/p056ui/activity/home/add/ScanJackerySmartAccessoriesVM.java` (lines 392 and 477), `ScanJackerySmartAccessoriesActivity.java` in the same directory (lines 170 and 432–453), `com/hbxn/jackery/p056ui/activity/accessory/meter/SmartElectricityMeterPanelActivity.java` (line 403), `p049cb/EnumC6003b.java` (lines 82–88), and the two API classes above in `com/hbxn/jackery/http/api` and its `home` subdirectory.

## 2. SolarVault discovery on the LAN

BEMS `0x0801bb78` issues a `_jackery_power` discovery request via `0x08041d18` with protocol argument 1 and callback Thumb pointer `0x08041a99`. The code schedules discovery around 5 seconds while inactive and 60 seconds after the state machine advances. These are scheduled intervals. Interface availability and scheduler state affect when packets actually go out.

The callback at `0x08041a98` checks DNS RR type 16 (TXT) and consumes the length-prefixed TXT items. The prefixes are case-sensitive byte comparisons.

| TXT key | Static behavior |
|---|---|
| `sn` | Copies up to 15 value bytes. A nonempty serial is required and subsequently matched to the saved accessory serial. |
| `type` | Parses a decimal accessory model value. The callback accepts the range 4001–4008, then the downstream dispatch excludes 4007. The app identifies 4003 as the 3P model. |
| `ip` | Parses the text as an IPv4 address and requires a nonzero parsed value. The connection uses this address. |
| `mac` | Recognized and copied if the value is shorter than 24 bytes. The callback does not increment its required item count for MAC. The genuine formatting remains unverified. |

The callback requires at least three counted items. The items that increment the count are accepted `sn`, `type`, and `ip` entries. It hands the record to `0x0801b778`, which maps 4002, 4003 and 4008 to IoT category 7, 4001/4005/4006 to category 23, and 4004 to category 6. `0x0803e6a4` searches the existing IoT list by category and serial. When the matching record has an allocated meter context, discovery can populate or update that record's IP. On a local IP change, the routine can close and reinitialize the HTTP path. The core address lookup uses `ip=` in TXT. A DNS-SD SRV port or A record alone does not supply that field.

## 3. Local HTTP and measurement parsing

The connection opener at `0x0801b4d8` formats `http://<IPv4>`, with no explicit port. The resulting HTTP default is TCP 80. The request templates share `Accept: */*`, `User-Agent: DIY`, an IP-based `Host`, and `Connection: Keep-Alive`. There is no Authorization header, bind-key header, or TLS handshake in this traced local GET path.

| Stage | Request and effect |
|---|---|
| Identify | `GET /device_info`. The callback passes the response body to `0x0801b270`. The CT helper `0x0801b34c` looks up root keys `name`, `type`, `sn`, `version`, `ssid`, `rssi`, `mac`, and `ip`. A string `version` can be stored. The helper returns success even when the lookups are missing, so an empty JSON object is a static minimum candidate, and `{"version":"0.0.1"}` is a diagnostic fixture. A successful return advances the client to measurements. |
| Poll | `GET /api/measurement`. The device-info and measurement requests use separate states of `0x0801bb78`. Each has a nominal 2-second send interval. `0x08019fc8` parses the HTTP message body as JSON, then chooses a parser based on the configured internal device type. A successful measurement marks the device online and clears retry counters. |
| Retry | The device-info and measurement states use thresholds of three and eleven send attempts respectively. Repeated failures can reconnect or mark the device offline. The state machine also includes 30- and 60-second cloud retry or fallback paths. |
| Plug control | `POST /api/ctrl_set` and `POST /api/ctrl_unset` are adjacent templates, with no body in the observed sender. The periodic resend branch specifically checks internal type 6, mapped to the 4004 smart plug. These endpoints are not part of the traced CT read sequence. |

The 3-phase parser at `0x0801a340` is selected for internal driver type 3 or 7. For IoT category 7, the initializer at `0x080199e4` maps stored subtypes 4, 5, and 6 to driver types 2, 3, and 7 respectively. Driver type 2 uses the single-phase parser at `0x0801a05c`. For the 3-phase branches the initializer copies `param` values 1–4 to the active-power selector and defaults that selector to 0 otherwise. The app model code 4003 groups into category 7 and the app presents it as the 3-phase model. The server-to-firmware translation that produces the stored subtype and phase selector for a real binding remains unverified.

| Root keys | Use in the parser |
|---|---|
| `power1`, `power2`, `power3`, `power` | Per-phase and aggregate active power candidates. The parser checks that the field for the configured phase selector is present. Selector 1/2/3 maps to the corresponding phase and 4 uses aggregate `power`. The chosen sample is negated before the system meter-power write. |
| `volt1`, `volt2`, `volt3`, `volt`; `curr1`, `curr2`, `curr3`, `curr` | Voltage and current values. Each lookup is conditional on the key being present. |
| `ap1`, `ap2`, `ap3`, `ap`; `freq`; `fact1`, `fact2`, `fact3`, `fact`; `rssi` | Apparent power, frequency, power factor, and signal strength fields, inferred from names and storage groups. |
| `engy1`, `engy2`, `engy3`, `engy`; `engyo1`, `engyo2`, `engyo3`, `engyo` | Two energy counter groups. Units and direction on the wire remain to be confirmed with a known load. |
| `enMask` and `l2*` | The internal type 7 branch reads `enMask`. Mask bit 1 enables the second set of measurements, including `l2power1` through `l2power3`, `l2power`, and corresponding current, apparent power, frequency, power factor, and energy fields. |

No enclosing JSON object such as `result` is traversed in this parser. A minimal example to validate against an HTTP fixture with power following disabled is `{"power1":0,"power2":0,"power3":0,"power":0}`. In a physical comparison, correlate a known, small load change with the reported number and then with the SolarVault display to verify sign and units before using the mock for control. The fact that the firmware negates the value before storing it is not sufficient to establish the correct Shelly-to-3P sign mapping.

### Other supported meter paths visible in BEMS

| Family | Evidence |
|---|---|
| HomeWizard P1 | `0x08037734` schedules `_hwenergy` discovery, then uses the HomeWizard request helper `0x0805e3e4`. The request template at payload offset `0xb47cc` is `GET %s/data`. The existing bridge advertises `path=/api/v1` and serves `/api/v1/data`. `0x0804f008` parses fields including `active_power_w` and import/export kWh totals. |
| Shelly | `0x08063314` references `_shelly` and `_http`. Distinct BEMS code contains `Shelly.GetStatus`, `Sys.GetConfig`, and `EM.SetConfig`, model strings such as `shellypro3em`, and `rpc_udp` configuration. The parser at `0x080618fc` reads `a_act_power`, `b_act_power`, `c_act_power`, and `total_act_power`. This is a separate client/parser path from the Jackery 3P HTTP client. A complete Shelly setup and fallback trace is outside the evidence collected here. |
| Homey Energy Dongle | BEMS discovers `_energydongle._tcp` and connects to the advertised IP, port, and path by WebSocket. See the [Homey bridge findings](#homey-energy-dongle) below. |
| Other meter candidates | There is a `GET /v1/json` template at payload offset `0xb45c4`. The app lists EverHome EcoTracker among supported meters. The exact request-to-model link was not traced here. |

### Homey Energy Dongle

| Address | Finding in BEMS 1.6.0 |
|---|---|
| `0x08037aa8`, `0x08037d50` | The accessory is serviced on a nominal 500 ms interval. Discovery queries run every 5 seconds before connection and every 20 seconds once active. |
| `0x08041edc` | PTR arms discovery and copies four bytes after `Dongle ` from the instance name. The SRV record supplies the port, and TXT key `p` supplies the WebSocket path. The IPv4 A record triggers the type-23 saved-accessory lookup once the path and port are present. |
| `0x080379c0`, `0x08037df8`, `0x08038240` | BEMS opens the local WebSocket, consumes unsolicited frames up to 2,048 bytes, and refreshes a five-second receive deadline on each data frame. The connected state also sends periodic WebSocket pings. |
| `0x08037f90`, `0x0804eef8` | The parser recognizes `/XMX5` and reads `1-0:1.7.0` and `1-0:2.7.0` as import and export kW. Send both fields on every frame, including zero for the inactive direction. The parser converts to watts, uses export as negative, and publishes the negated value to the internal power-following input. It also reads tariff-1 energy counters `1-0:1.8.1` and `1-0:2.8.1`. |

The 2.1.1 Android app identifies the dongle as meter head `devType=4` with `subType=3` and scan name `homey_energy_dongle`. BEMS maps external type 4 to internal type 23 at `0x0804ab20`. The bridge uses this mapping to bind locally over Bluetooth and uses `/ws` as in the vendor’s WebSocket example. The observed 500 ms service timer establishes a target cadence for the bridge. Inverter output response remains unmeasured. [Athom’s WebSocket example](https://github.com/athombv/node-dsmr-parser/blob/master/examples/homey-energy-dongle-ws.js)

### Bluetooth telemetry

BEMS and the Android app distinguish the main unit, the combined system, and attached devices. The integration uses these read operations on the same local GATT connection.

| BLE action and type | Scope and response |
|---|---|
| `3011 / 106` | Main-unit power, state of charge, temperature, PV inputs, settings and network state |
| `3019 / 120` | Combined-system power flows, energy counters, battery data, operating mode and grid and EPS settings |
| `3014 / 110` | `devType=1` returns `batteryPacks`, indexed by each pack's `deviceSn` |
| `3037 / 110` | `devType=2` returns `cts` and `collectors`, including per-phase import and export when supported |
| `3032 / 110` | `devType=6` returns `plugs` when paired |
| `3020 / 23` | Weather plan records, when supported, using the app's `storm` response schema |
| `3006 / 100` | Installed-version records. BEMS serializes `deviceSn`, `versionId` and `status`. |

REA decompiled the BEMS group handler at `0x08048a40`, the record builder at `0x08048ed8` and the version serializer at `0x08046710`. The app's `HomeCmdAction` and `HomeDeviceController` identify the corresponding request IDs and type selectors. The combined and main-unit field names appear in the BEMS string pool at `0x080b5c34`–`0x080b66b0`.

The energy history serializer at `0x08045cbc` scales kWh by 100. The same scale matches the live counter comparison between the two Home Assistant integrations. The raw PV total `35811` corresponds to 358.11 kWh, and the CT phase counter `26899` to 268.99 kWh. The integration publishes both in Wh by multiplying each count by 10. Cell temperature is in tenths of a degree Celsius, power is in W, the EPS shutdown delay is in seconds and Wi-Fi signal strength is in dBm.

The live registry also contained malformed names such as `standbyPww` and `ongridOtAcLoadEgyEgy`. Their exact origin was unverified. The integration now admits only recognized fields and discards partial frames when a command ends. Individual accessory records stay separate from the combined-system snapshot. Accessory and weather results depend on what the installed firmware and connected equipment return. [Field definitions](../../custom_components/offline_jackery/telemetry.py)

## 4. Credentials and certificates

An OpenSSL check of complete PEM blocks found three parseable X.509 certificates and two parseable RSA private keys in the BEMS payload. The two keys' public components each match a different certificate. BMS contains generic PEM marker strings in wolfSSL-related code, but no complete PEM certificate or RSA key block matched this scan. Neither PCS payload yielded a complete block. The scan covers PEM text and does not inventory every possible binary credential encoding or unit-specific flash setting.

| BEMS payload offset | Certificate subject and issuer | Validity (UTC) | SHA-256 fingerprint | Embedded matching key |
|---|---|---|---|---|
| `0xb2884` | EMQX **Server certificate**, issued by EMQX **home** | 2023-08-21 to 2033-08-18 | `F5:91:87:BC:C8:93:B9:5B:62:31:57:9D:66:01:26:71:23:0E:AE:6D:DA:25:61:B6:4B:88:D9:59:FB:48:25:84` | Yes |
| `0xb2daa` | EMQX **client**, issued by EMQX **SelfCA** | 2023-11-29 to 2033-11-26 | `83:67:A1:CB:D3:80:C8:87:D7:BC:B1:19:6C:44:20:61:61:D8:32:2E:8C:EF:40:15:02:A1:39:24:F6:7E:D0:9B` | Yes |
| `0xb3228` | **ca.jackery.com**, subject and issuer names match | 2022-12-23 to 2077-09-25 | `48:4A:F7:62:9E:BD:74:6E:E7:EA:40:B6:6B:0A:A0:CB:57:6A:A4:1A:0A:27:43:69:AF:3F:2D:A5:E4:15:2E:85` | No match in this PEM scan |

- The `MqttConnect` path at `0x080425a4` conditionally supplies the Jackery CA, the EMQX **Server certificate**, and its matching key to the TLS initializer, then calls the MQTT connector. Despite that certificate's subject name, the code supplies it on the initiating side of the MQTT connection. Deployment, broker acceptance, and use of the second matching key remain unverified.
- BEMS includes a test MQTT-over-TLS URL and separate user/password configuration field names, alongside an HA MQTT configuration path. These are firmware artifacts. The scan did not establish a usable username/password pair or establish which configuration is active on a given unit.
- The app bind key comes from discovery/BLE metadata and participates in accessory registration. The traced SolarVault TXT and GET paths do not consume it as an HTTP credential. Sharing a physical meter's serial or bind key is unnecessary for verifying the local request and parser behavior on a bench fixture.
- Ship-wide private key material is present in the supplied image. This warrants vendor review of which environments still trust the matching identities and whether those identities need retirement. The certificate fingerprints identify the finding without embedding secret material in this report.

## 5. Diagnose the current mock

1. **App never lists the mock.** First verify that a second LAN host resolves the service instance, SRV target, A record, and TCP port. In the app path, separately check whether the cloud accessory lookup returned a recognized item. The current prefix/serial/hex format meets the parser shape, but a synthetic identity can still fail the app's lookup.
2. **Accessory is saved but SolarVault never connects.** Compare the announced TXT data to the physical meter's `sn`, `type`, `ip`, and `mac` fields. The current [mock](../../custom_components/offline_jackery/jackery_3p.py) sets `properties={}`. The SolarVault discovery handler has no serial or IP to match in that case. Check that the saved serial matches the TXT serial and watch for a SolarVault TCP SYN to the advertised IP on port 80.
3. **SolarVault connects but never asks for measurements.** Check the `/device_info` response. The mock claims only `/api/measurement`, so it cannot currently complete the observed device-info stage. Compare the requests and responses on the same TCP connection.
4. **SolarVault requests measurements but stays offline.** The mock returns 503 with a diagnostic JSON body, which contains none of the power fields. A local, isolated fixture can use a 200 response with the root power fields above to check parser acceptance. For a faithful bridge, map the fresh Shelly readings to phase and total JSON fields and verify their sign and units against a known load. The HomeWizard JSON keys in the P1 bridge use a different contract.

The current [3P tests](../../tests/test_3p_discovery.py) assert empty TXT properties and exercise the discovery-only scaffold. A successful LAN run would independently demonstrate app listing, a saved accessory, TXT/IP matching, HTTP device-info advancement, and accepted measurements. A sanitized capture can distinguish these stages by preserving DNS question/answer types, TXT key names, ports, HTTP status and body structure, and polling cadence.

## 6. Reproduce the static analysis

From `firmware/work`, verify the original containers and the extracted data.

```sh
sha256sum --check SHA256SUMS
python3 unpack.py DIY.mhbin PCSAC.hbin PCSDC.hbin | cmp - manifest.json
sha256sum payloads/*.bin
strings -a -t x -n 4 payloads/HTH0011-BEMS0002.bin |
  rg 'jackery_power|Mdns find|/device_info|/api/measurement|/api/ctrl_(un)?set|_hwenergy|_energydongle|_shelly'
```

REA 6.10.1 with Ghidra 12.2 rejected `open_binary` with `format=raw-binary`, `architecture=arm`, and the odd Thumb reset vector `0x08001965`. That mode decodes ARM state only. I wrapped the payload in an analysis-only ELF32 ARM executable with an unchanged load segment. The BEMS container establishes base `0x08001000`. The vector table supplies the Thumb entry at `0x08001965`. The payload starts at wrapper file offset `0x1000`, so a flash address maps to original payload offset `address - 0x08001000`, and to wrapper offset `address - 0x08001000 + 0x1000`.

The following creates the seeded analysis wrapper. The extra symbols label four entries recovered from existing callback pointers or call instructions. They preserve the Thumb bit and help Ghidra recover code that its initial pass left unlabeled. Running the same Python with the seed argument list removed reproduces the first, reset-only wrapper.

```sh
python3 - payloads/HTH0011-BEMS0002.bin /tmp/offline-jackery-bems-seeded.elf \
  0801b3f0 08041a98 080425a4 08037d50 <<'PY'
import struct
import sys
from pathlib import Path

image = Path(sys.argv[1]).read_bytes()
base = 0x08001000
entry = struct.unpack_from("<I", image, 4)[0]
file_offset = 0x1000
names = b"\0.image\0.symtab\0.strtab\0.shstrtab\0"
strings = b"\0$t\0Reset_Handler\0"
symbols = bytes(16)
symbols += struct.pack("<IIIBBH", 1, entry & ~1, 0, 0, 0, 1)
symbols += struct.pack("<IIIBBH", 4, entry, 0, 0x12, 0, 1)
for seed in sys.argv[3:]:
    address = int(seed, 16)
    symbols += struct.pack("<IIIBBH", len(strings), address | 1, 0, 0x12, 0, 1)
    strings += f"seed_{address:08x}".encode() + b"\0"
sym = (file_offset + len(image) + 3) & ~3
st = sym + len(symbols)
shst = st + len(strings)
sh = (shst + len(names) + 3) & ~3
header = struct.pack("<16sHHIIIIIHHHHHH", b"\x7fELF\x01\x01\x01", 2, 40, 1,
                     entry, 52, sh, 0x05000200, 52, 32, 1, 40, 5, 4)
program = struct.pack("<8I", 1, file_offset, base, base, len(image), len(image),
                      5, 0x1000)
sections = [
    (0,) * 10,
    (1, 1, 6, base, file_offset, len(image), 0, 0, 4, 0),
    (8, 2, 0, 0, sym, len(symbols), 3, 2, 4, 16),
    (16, 3, 0, 0, st, len(strings), 0, 0, 1, 0),
    (24, 3, 0, 0, shst, len(names), 0, 0, 1, 0),
]
out = (header + program).ljust(file_offset, b"\0") + image
out = out.ljust(sym, b"\0") + symbols + strings + names
out = out.ljust(sh, b"\0") + b"".join(struct.pack("<10I", *s) for s in sections)
assert out[file_offset:file_offset + len(image)] == image
Path(sys.argv[2]).write_bytes(out)
PY
readelf -h -l -s /tmp/offline-jackery-bems-seeded.elf
sha256sum /tmp/offline-jackery-bems-seeded.elf
```

The SHA-256 of the reset-only wrapper is `78e72c2952a8317a6fc205aeec963523e07b284fcd46ca758ed2cb114c752c77`. The seeded wrapper is `aa3513b4dc97b8f75cc8ebf1928502224164254caefd6f7f3a2580982520760d`.

In the connected REA session, use `open_binary` with the absolute ELF path and `provider_id=ghidra`. Use `binary_session` to verify the provider. Search or cross-reference the anchor strings, resolve each instruction to its containing procedure, then use `procedure_pseudo_code` and `procedure_assembly`. The seeded names can be passed directly as `procedure` values. For unresolved Thumb labels in the first wrapper, I independently decoded the instruction ranges with Capstone 5 in Thumb mode and traced PC-relative operands and jump-table bytes. The selected address and artifact hash make each lookup reproducible after closing the ephemeral REA session.

| REA operation and selector | Observation | Evidence ID |
|---|---|---|
| `xrefs 0x0801bf00` | `_jackery_power` reference at `0x0801bbea` | `ev_40027f1ab0f13b52b7ab0c8ec9f13f6342725d496dfeab903fd2304439c297cd` |
| `xrefs 0x080b59a8` | Measurement request reference at `0x0801be42` | `ev_ea5e2217d197f2e9b4c777e7ec29ddeba0874b73fd5f94f3837375969588a867` |
| `procedure_pseudo_code 0x0801bb78` | Request and retry state machine | `ev_ba600205ddb60e84b82b55ab06f1630c2a0241e792d6f631c2551be430debfb5` |
| `procedure_pseudo_code seed_08041a98` | Length-prefixed mDNS TXT parser | `ev_472c5bc43c6daa70c9501a75776d0c7da9c8f86941d89d93851d5aaa37823729` |
| `procedure_pseudo_code 0x0801b778` | Model grouping and saved accessory IP update | `ev_dd6d8731aa8a8fd874cb708e2bb672a1df0b2ef7a4d94de2349836063b5d789b` |
| `procedure_pseudo_code 0x0803e6a4` | IoT category and serial lookup | `ev_f1d5b7b10cdc09eafea89ead0ff20bdd4dbfe04ac4392fbc8167feb604b9f167` |
| `procedure_pseudo_code 0x0801b4d8` | HTTP URL and callback registration | `ev_b6fbaae2096df3238f217276adf2824402b4224fc826b564d33ef47bfc9c4250` |
| `procedure_pseudo_code seed_0801b3f0` | HTTP response dispatch and online state | `ev_7581d4e751c0f7d9db15c60935ff966a86f82d72f76beb711dbee463dc41532d` |
| `procedure_pseudo_code 0x0801b270`, `0x0801b34c` | Device-info parser and CT helper | `ev_fe3399b62dd22aa7f4d0525adfe4aacc43b50a97a395f8e77b92ca323b654dce`, `ev_7b737c4e4ff4b13301176b6ca0d2997725d2a6c97361f77a44bc92094acf8bb9` |
| `procedure_pseudo_code 0x08019fc8`, `0x0801a340` | Measurement dispatch and 3-phase field decoding | `ev_e1c4d8bc10fce416505e7d9915b1d52a1d877d5d8ec4cf77c8536c81f2a832c7`, `ev_c9d40291ba34394b6145fb6ed806f6f410c39dbc216a8504415841cb05629f4b` |
| `procedure_pseudo_code seed_080425a4`, `0x080861d8` | MQTT connection and TLS initializer | `ev_23ff4b5e961c493ff0818c805ae1b231267038dffe69087d6b162cdb38d565e5`, `ev_3f11a9900f4ee475f6a0df9b1c48989e34352282d32f2b9f1c73eefcc186622c` |

REA's `audit_release_exposure` on the reset-only ELF returned `text.credential_markers: not_applicable` for this binary (`ev_7d869c17747e17287c14cea565915fbd1ff4af5a545105625964d3a7371c2345`). I separately scanned each payload for complete, type-matched PEM blocks and passed them in memory to OpenSSL. I used `openssl x509 -noout -subject -issuer -dates -sha256 -fingerprint` for certificate metadata. I compared public components returned by `openssl x509 -pubkey -noout` and `openssl pkey -pubout` and recorded only the match results. A search for marker strings alone would count the format strings in the TLS library as certificates or keys.

I directly invoked three existing mock checks for advertisement shape, registration and withdrawal, and the reserved 503 route. All passed. The pytest runner stopped at a Home Assistant async fixture setup error, so these are targeted checks without a full test-suite result. The firmware work was static. I did not run a live SolarVault, physical meter, or cloud account test.

## Follow-up findings used in the bridge fixes

- HomeWizard callback `0x0805ca08` first recognizes the `_hwenergy` PTR, then reads `serial`, `path`, and `api_enabled` from TXT, and attempts the lookup on a subsequent IPv4 A record. The lookup matches a saved category-23 accessory and requires a nonempty path and serial. The P1 bridge sends PTR and TXT before A in its discovery response. REA evidence `ev_bb18ed1f6eb1d1acb3f20f2e7ea14400d7e0908b242827c48d1c68329691b700`.
- The accessory command parser passes a translation flag to `0x08065e94`. The conversion at `0x0804ab20` maps external device type 3 to IoT category 7 and external type 4 to category 23. The local 3P Bluetooth bind uses type 3, subtype 5 and phase selector 4 to request aggregate power. Its scan name is the app's `HTO907A`. The P1 payload continues to use external type 4 and scan name `p1meter`. REA type-conversion evidence `ev_5da5e83bcef2f2a851b6108626ef9b4abb8132d3119c10b2f305bf1e58905dc4`.
