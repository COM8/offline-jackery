# SolarVault 3 Pro 1.6.0 firmware analysis

This directory contains the three OTA files returned for the 1.6.0 release, a read-only container parser, and four extracted payloads. The versions in the table are the individual image versions recorded in the headers.

| Image | Start in DIY.mhbin | Payload bytes | Image version | Target hardware |
|---|---:|---:|---|---|
| [HTH0011-BEMS0002](payloads/HTH0011-BEMS0002.bin) | `0x0000d6` | 768,876 | `V0.00.032` | Main controller and smart-meter client. GigaDevice GD32F4xx Cortex-M4, likely GD32F470xx |
| [HTH0011-PCS00004](payloads/HTH0011-PCS00004.bin) | `0x0bbd18` | 154,844 | `V0.0.026` | DC power stage. Texas Instruments C2000 TMS320F28P55x, C28x |
| [HTH0011-PCS00002](payloads/HTH0011-PCS00002.bin) | `0x0e1aca` | 187,788 | `V0.0.026` | AC power stage. Texas Instruments C2000 TMS320F28003x, C28x |
| [HTP0013-BMS00002](payloads/HTP0013-BMS00002.bin) | `0x10f92c` | 427,564 | `V0.00.032` | Battery management controller. GigaDevice GD32F4xx Cortex-M4, likely GD32F470xx |

The second and third entries are byte-for-byte copies of the standalone `PCSDC.hbin` and `PCSAC.hbin`, including their headers. [The manifest](manifest.json) records the file and payload hashes and the offsets and CRCs for each embedded container.

See the [REA checkpoint index](REA_INDEX.md) for the saved BEMS and BMS databases, the address index, and instructions for reopening them.

See the [communications and backdoor assessment](SOLARVAULT_3_PRO_COMMUNICATIONS.md) for the cloud, local network, and Bluetooth paths and their verified security boundaries.

## Target hardware and board roles

The table describes the firmware build targets in OTA release 1.6.0. The identification comes from the shipped bytes and vendor manuals. Installed part markings, package suffixes, PCB revisions, and physical wiring remain unverified.

| Controller | Evidence in the OTA payloads |
|---|---|
| BEMS | Two DHCP log strings identify the board as GD32. The main image contains the local smart-meter HTTP and DNS-SD client, Ethernet MAC and PHY handling, and CAN handling for PCS and BMS traffic. Look for `CAN0_RX_PCS` at payload offset `0xa9b34`, `BmsCanComMTimer` at `0xb4ac8`, and `PcsCanSndTimer` at `0xb4ad8`. The [smart-meter report](SOLARVAULT_3_PRO_REVERSE_ENGINEERING.md) traces the meter client in this image. |
| BMS | Its startup and interrupt layout closely match BEMS. This image contains battery-management code and analog front-end references such as `AFEALERT` at payload offset `0x51eee` and `BSPAFECommands` at `0x59a24`. The analog front-end part number remains unresolved. |
| PCSAC | The HBIN label is `HTH011_PCSAC`. The UTF-16LE path at payload offset `0x2cae0` ends in `driverlib/f28003x/driverlib/flash.h`. Grid relay, inverter and EPS fault strings support the AC-stage assignment. |
| PCSDC | The HBIN label is `HTH011_PCSDC`. The UTF-16LE path at payload offset `0x2734` ends in `driverlib/f28p55x/driverlib/cmpss.h`. PV input, DC bus and battery charge/discharge fault strings support the DC-stage assignment. |
| ESP32 companion | BEMS names an OTA target `HTH0011-ESP32001` at payload offset `0x2df90`. It includes ESP OTA and firmware-version messages, protobuf control symbols such as `CtrlMsg_Event_ESPInit`, and a host SPI routine at `0x0808ddbc` identified by `spi_transaction_v2`. These support an ESP-Hosted-style wireless coprocessor on the main unit. BMS also contains the string `HTH0013-ESP32001`. That string alone leaves the radio population of a battery board unresolved. The four extracted members contain no identified ESP32 app image, so the Espressif chip variant, module and radio firmware version remain unknown. [Espressif ESP-Hosted documentation](https://github.com/espressif/esp-hosted) |

### GD32 clock and memory evidence

BEMS and BMS both enable floating-point coprocessor access via CPACR at `0xe000ed88`, access the reset and clock unit at `0x40023800`, and use the same initial stack pointer `0x2006fe18`. The stack address lies in the additional SRAM region documented for GD32F450xx and GD32F470xx. The shared Cortex-M Thumb-2 vector table and the GD32 peripheral addresses support the GD32F4xx identification for both images. [GD32F4xx user manual](https://www.gd32mcu.com/data/documents/userManual/GD32F4xx_User_Manual_Rev3.3.pdf) · [GD32F450xx datasheet](https://www.gd32mcu.com/data/documents/datasheet/GD32F450xx_Datasheet_Rev2.9.pdf) · [GD32F470xx datasheet](https://www.gd32mcu.com/data/documents/datasheet/GD32F470xx_Datasheet_Rev1.4.pdf)

Both startup routines write `0x0a407819` to `RCU_PLL` at `0x40023804`. The write instructions are at `0x0808e6ce` in BEMS and `0x08044296` in BMS. The value selects the external high-speed clock, divides by 25, multiplies by 480, then divides by 2 for the system clock. With the 25 MHz input implied by that configuration, the nominal system clock is 240 MHz. GigaDevice rates the GD32F470xx at 240 MHz and the GD32F450xx at 200 MHz. This makes GD32F470xx the stronger match for both images. The oscillator frequency and exact part remain inferences from the build. [GD32F4xx user manual, RCU_PLL and RCU_CFG0](https://www.gd32mcu.com/data/documents/userManual/GD32F4xx_User_Manual_Rev3.3.pdf) · [GigaDevice family comparison, AN030](https://www.gd32mcu.com/data/documents/applicationNote/AN030%20Differences%20between%20GD32F47xF42x%20and%20GD32F45xF40x%20products_Rev1.3.pdf)

## Reproduce the extraction

From this directory, run:

```sh
sha256sum --check SHA256SUMS
python3 unpack.py DIY.mhbin PCSAC.hbin PCSDC.hbin --extract payloads > manifest.json
```

The extractor verifies observed header lengths, member boundaries, and checksums. It accepts identical existing output files and reports an error if an existing payload differs. Omit `--extract` to inspect files and print the manifest without writing payloads.

## Container layout

Offsets are relative to the start of the container. Multibyte integers are little-endian. Both formats have a six-byte prefix, a `0xd0`-byte header body, and the image data at `0xd6`.

| Offset | Bytes | Observed field |
|---|---:|---|
| `0x00` | 2 | Magic `55 aa` for HBIN or `5a aa` for MHBIN |
| `0x02` | 2 | CRC-16/MODBUS of bytes `[0x06, 0xd6)` |
| `0x04` | 2 | Header body size `0xd0`, counted from `0x06` |
| `0x06` | 28 | NUL-padded ASCII image ID |
| `0x22` | 16 | NUL-padded ASCII version |
| `0x32` | 2 | Number of entries in MHBIN. Value `1` in each observed HBIN |
| `0x34` | 12 per entry | HBIN stores an address field, payload length, and payload CRC-32/MPEG-2. MHBIN stores the member offset relative to `0xd6`, its full HBIN length, and CRC-32/MPEG-2 of the full HBIN |
| `0x88` | 12 | Metadata bytes with unresolved field definitions |
| `0x94` | Up to 66 | NUL-terminated label |
| `0xd6` | Variable | HBIN payload or concatenated MHBIN members |

CRC-16/MODBUS uses reflected polynomial `0xa001` and initial value `0xffff`. CRC-32/MPEG-2 uses non-reflected polynomial `0x04c11db7` and initial value `0xffffffff`. Neither applies a final XOR. These checks establish byte consistency with the stored fields. Firmware authenticity and device-side verification rules remain unverified.

## Disassembly notes

### BEMS and BMS

Import each raw payload as little-endian ARM Cortex-M Thumb at byte address `0x08001000`. Both begin with the initial stack pointer `0x2006fe18` and reset vector `0x08001965`. Clearing the Thumb bit gives the entry address `0x08001964`, at payload offset `0x964`. Capstone decoded the same reset stub in both files. [Arm vector-table documentation](https://documentation-service.arm.com/static/5f04abc8dbdee951c1cdc9f7)

```text
08001964  ldr r0, [pc, #0x18]
08001966  blx r0
08001968  ldr r0, [pc, #0x18]
0800196a  bx  r0
```

The first branch-and-link target is `0x0806859a` in BEMS and `0x0802da1a` in BMS. The final branch goes to `0x080011ac` in both. The [REA import procedure](SOLARVAULT_3_PRO_REVERSE_ENGINEERING.md#6-reproduce-the-static-analysis) applies to either ARM payload with no extra function seeds for the checks here. Use REA `read_bytes` to inspect the vector table at `0x08001000` and the clock literal pools at `0x0808e714` (BEMS) and `0x080442dc` (BMS). Inspect the clock write instructions listed above in Thumb mode. Ghidra's ELF importer uses a generic ARM language profile, so use the reset code and memory map for core identification.

| REA observation | BEMS evidence | BMS evidence |
|---|---|---|
| Initial stack pointer and reset vector | `ev_358160faa1713b1427ca25d2d17d50a3c940765a8da66d26961c536506fc88ad` | `ev_784e5312058fc788939d36ec241fa3e005ce5504a867c88a37a4946387428d15` |
| PLL literal pool | `ev_134d8f5e8643960354cf20e0b4fd762c5941660c83087a142da8e13421279220` | `ev_633766344e009d2fb437f05a3101d469f12c08d11ba40a2ae5ac369eff51d98e` |
| Store to `0x40023804` | `ev_3bb802b17c5e4fb56f9d2fc63a4fcec7e7616c28f51a4faa16bfb88a85ffe610` | `ev_1a767c8a2cffbacbd4294e5250b94227ab8259e521bf7656db6b9151d0003fce` |

### PCSAC and PCSDC

Both HBIN headers carry the C28x flash word address `0x00080000`. That address matches a documented flash boot entry on both families. The first two little-endian words in each payload encode a C28x long branch (`LB`).

| Payload | First two words | Branch destination, C28x word address | Payload byte offset assuming contiguous flash |
|---|---|---|---:|
| PCSAC | `0049 18d9` | `0x000918d9` | `0x231b2` |
| PCSDC | `0049 118d` | `0x0009118d` | `0x2231a` |

Compute the destination as `((word0 & 0x3f) << 16) | word1`. For a contiguous image, the corresponding payload byte offset is `2 * (destination - 0x00080000)`. Both calculated offsets fall within their payloads. The branch and family-specific driver paths independently support the C28x identification. Full segment layouts and exact chip variants remain unresolved. [TI C28x instruction set, LB](https://www.ti.com/lit/ug/spru430f/spru430f.pdf) · [TI flash boot and family comparison](https://www.ti.com/lit/ug/spruj59b/spruj59b.pdf)

```sh
strings -e l -n 12 payloads/HTH0011-PCS00002.bin | rg driverlib
strings -e l -n 12 payloads/HTH0011-PCS00004.bin | rg driverlib
```
