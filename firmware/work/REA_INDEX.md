# SolarVault 3 Pro 1.6.0 REA index

The Ghidra databases are packed Programs (`.gzf`). REA reads the active database for each image through `current.json` under `.rea-cache/<payload-sha256>/ghidra/`.

| Image | Extracted payload | Payload SHA-256 |
|---|---|---|
| BEMS | `HTH0011-BEMS0002.bin` | `51ec0789dc7c2ef3ccec753e07d0d6ae1bb77dcc83769e714817d875e650cece` |
| BMS | `HTP0013-BMS00002.bin` | `d907dc9e455da03ad67d751dd3c69d160685bc5fdd2f454e45500144f3e2c445` |

## Reopen and verify

Run from the repository root with Python 3.11+ and an existing `mcp_servers.rea` registration in `~/.codex/config.toml`. Pass `--config /path/to/config.toml` to use a different registration.

```sh
python3 firmware/work/rea_workspace.py verify BEMS
python3 firmware/work/rea_workspace.py verify BMS
```

Each command starts a fresh REA process, opens the cached image, requires the checkpoint restore message, and checks the saved functions, data labels, and comments. To work interactively, use `python3 firmware/work/rea_workspace.py mcp BEMS` or `mcp BMS` as the command for a separate stdio MCP server. Keep the base REA registration available for the launcher. Run `prepare BEMS` or `prepare BMS` with the same script to get the ELF path, open it with REA’s `open_binary` using the `ghidra` provider, and call `close_binary` to save changes.

Both 1.6.0 checkpoints restored in fresh REA processes without rerunning auto-analysis.

| Image | Functions | Data labels | Function comments | Verified Program SHA-256 |
|---|---:|---:|---:|---|
| BEMS | 39 | 14 | 5 | `d56f2a6a814917eebdc92aee3245a745158b21773bb99394b7b5c8591cc2b130` |
| BMS | 4 | 5 | 1 | `12afdc15c53e7523c609074270f6e6fb6acd481f62c1e998b7064e39ccb962f7` |

The wrapper maps the byte-identical payload at `0x08001000` and supplies fixed Thumb entry points. The raw payload digest selects the cache directory. The wrapper identity and REA’s import settings select the Program within it. Keep `.rea-cache/` to retain interactive edits across sessions. The directory is ignored by Git. On a new checkout, run `python3 firmware/work/rea_workspace.py label BEMS` and repeat for `BMS` to rebuild the baseline from [the annotation manifest](rea_labels.json).

For another release with the same flash mapping, put the extracted images in a versioned subdirectory of `payloads/`. Use `--manifest` to select that release’s annotation file. In that file, set `payload` to the path relative to `payloads/`, record its raw SHA-256, and confirm the entry points and labels against the new image. Edits to annotation names and comments preserve the ELF identity. Changes to the fixed `seeds` list generate a new ELF and Program.

## Findings by address

All addresses are Ghidra virtual addresses. The hardware notes and meter report describe the supporting evidence. The [annotation manifest](rea_labels.json) lists every saved name and comment.

| Image | Topic | Entry points and data |
|---|---|---|
| Both | Startup | `0x08001000` application vector table, `0x08001964` reset handler |
| BEMS | Clock setup | `0x0808e674` PLL setup, `0x0808e71c` PLL configuration word |
| BEMS | Accessory binding | `0x0803e600` scan, `0x0803e6a4` saved accessory lookup, `0x08065e94` configuration parser |
| BEMS | Jackery Smart Meter 3P | `0x08041a98` mDNS TXT parser, `0x0801bb78` HTTP polling, `0x08019fc8` measurement dispatch, `0x0801a340` three-phase parser, `0x080b59a8` request template |
| BEMS | HomeWizard P1 Meter | `0x0805ca08` mDNS handler, `0x08037734` polling, `0x0804f008` measurement parser, `0x080b57cc` request template |
| BEMS | Homey Energy Dongle | `0x08037aa8` driver initialization, `0x080379c0` WebSocket connection, `0x08037f90` telegram parser |
| BEMS | Bluetooth telemetry | `0x08045cbc` energy history serializer, `0x08046710` OTA version serializer, `0x08048a40` accessory group handler, `0x08048ed8` accessory record serializer. [BLE telemetry findings](SOLARVAULT_3_PRO_REVERSE_ENGINEERING.md#bluetooth-telemetry) |
| BEMS | Bluetooth encryption | `0x0804e7b8` command receive, `0x08075574` command decryption, `0x08078e84` response encryption. [Bluetooth key analysis](SOLARVAULT_3_PRO_BLUETOOTH_KEY.md) |
| BEMS | Cold-weather charging | `0x080088f8` thermal inputs, `0x08008894` heating request entry check, `0x08008600` pack demand, `0x08028984` charge request, `0x08028ffc` discharge reserve. [Grid draw and charging findings](SOLARVAULT_3_PRO_COLD_CHARGING.md) |
| BEMS | Shelly and EcoTracker | `0x08063314` Shelly discovery, `0x080618fc` Shelly phase parser, `0x0805e424` EcoTracker request |
| BEMS | Cloud TLS and radio | `0x080425a4` MQTT connect, `0x080861d8` TLS material initialization, `0x0808ddbc` ESP-Hosted SPI transaction |
| BMS | Clock and analog front end | `0x0804423c` PLL setup, `0x080442e4` PLL configuration word, `0x08052eee` alert label, `0x0805aa24` command label |
| BMS | Cold-temperature protection | `0x080079e0` thermal inputs, `0x08007dc0` temperature classification, `0x08007f84` selects voltage thresholds from `0x08052700`. [Grid draw and charging findings](SOLARVAULT_3_PRO_COLD_CHARGING.md) |

[Firmware layout and target hardware](README.md) · [Smart-meter and TLS findings](SOLARVAULT_3_PRO_REVERSE_ENGINEERING.md)

[Communications and backdoor assessment](SOLARVAULT_3_PRO_COMMUNICATIONS.md)
