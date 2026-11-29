#!/usr/bin/env python3
"""Inspect and extract Jackery HBIN and MHBIN firmware containers."""

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

HBIN_MAGIC = b"\x55\xaa"
MHBIN_MAGIC = b"\x5a\xaa"
PREFIX_SIZE = 6
HEADER_SIZE = 0xD6
DESCRIPTOR_OFFSET = 0x34
LABEL_OFFSET = 0x94
DESCRIPTOR = struct.Struct("<III")


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def crc32_table() -> tuple[int, ...]:
    entries = []
    for value in range(256):
        crc = value << 24
        for _ in range(8):
            crc = ((crc << 1) & 0xFFFFFFFF) ^ (0x04C11DB7 if crc & 0x80000000 else 0)
        entries.append(crc)
    return tuple(entries)


CRC32_TABLE = crc32_table()


def crc32_mpeg2(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for value in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ CRC32_TABLE[(crc >> 24) ^ value]
    return crc


def read_text(data: bytes) -> str:
    return data.split(b"\0", 1)[0].decode("ascii")


def read_header(data: bytes, magic: bytes) -> dict:
    if len(data) < HEADER_SIZE or data[:2] != magic:
        raise ValueError("unexpected magic or truncated header")
    crc, header_length = struct.unpack_from("<HH", data, 2)
    if PREFIX_SIZE + header_length != HEADER_SIZE:
        msg = f"unsupported header length {header_length:#x}"
        raise ValueError(msg)
    if crc16_modbus(data[PREFIX_SIZE:HEADER_SIZE]) != crc:
        raise ValueError("header CRC-16/MODBUS mismatch")
    return {
        "image_id": read_text(data[PREFIX_SIZE:0x22]),
        "version": read_text(data[0x22:0x32]),
        "label": read_text(data[LABEL_OFFSET:HEADER_SIZE]),
        "header_crc16": f"{crc:04x}",
    }


def read_hbin(data: bytes) -> tuple[dict, bytes]:
    info = read_header(data, HBIN_MAGIC)
    address, size, crc = DESCRIPTOR.unpack_from(data, DESCRIPTOR_OFFSET)
    payload = data[HEADER_SIZE:]
    if len(payload) != size:
        msg = f"payload length mismatch for {info['image_id']}"
        raise ValueError(msg)
    if crc32_mpeg2(payload) != crc:
        msg = f"payload CRC-32/MPEG-2 mismatch for {info['image_id']}"
        raise ValueError(msg)
    info.update(
        address_field=f"0x{address:08x}",
        payload_bytes=size,
        payload_crc32=f"{crc:08x}",
        payload_sha256=hashlib.sha256(payload).hexdigest(),
    )
    return info, payload


def inspect(data: bytes) -> tuple[dict, list[tuple[dict, bytes]]]:
    if data[:2] == HBIN_MAGIC:
        info, payload = read_hbin(data)
        return {"format": "HBIN"}, [(dict(info, offset="0x0"), payload)]

    info = read_header(data, MHBIN_MAGIC)
    count = struct.unpack_from("<H", data, 0x32)[0]
    if not 0 < count <= (LABEL_OFFSET - DESCRIPTOR_OFFSET) // DESCRIPTOR.size:
        raise ValueError("invalid MHBIN entry count")
    images = []
    expected_start = HEADER_SIZE
    for entry in range(count):
        relative_offset, size, crc = DESCRIPTOR.unpack_from(data, DESCRIPTOR_OFFSET + entry * DESCRIPTOR.size)
        start = HEADER_SIZE + relative_offset
        end = start + size
        if start != expected_start or size < HEADER_SIZE or end > len(data):
            msg = f"invalid MHBIN entry bounds at entry {entry}"
            raise ValueError(msg)
        member = data[start:end]
        if crc32_mpeg2(member) != crc:
            msg = f"MHBIN entry {entry} CRC-32/MPEG-2 mismatch"
            raise ValueError(msg)
        child, payload = read_hbin(member)
        child.update(
            offset=hex(start),
            container_bytes=size,
            container_crc32=f"{crc:08x}",
            container_sha256=hashlib.sha256(member).hexdigest(),
        )
        images.append((child, payload))
        expected_start = end
    if expected_start != len(data):
        raise ValueError("unexpected trailing data in MHBIN")
    return dict(info, format="MHBIN"), images


def save_payload(directory: Path, name: str, payload: bytes) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        msg = f"invalid image ID {name!r}"
        raise ValueError(msg)
    path = directory / f"{name}.bin"
    try:
        with path.open("xb") as stream:
            stream.write(payload)
    except FileExistsError:
        if path.read_bytes() != payload:
            msg = f"existing file differs from extracted payload: {path}"
            raise ValueError(msg) from None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+")
    parser.add_argument("--extract", type=Path, metavar="DIRECTORY")
    args = parser.parse_args()
    report = {}
    try:
        for source in args.sources:
            data = source.read_bytes()
            info, images = inspect(data)
            if args.extract:
                args.extract.mkdir(parents=True, exist_ok=True)
                for image, payload in images:
                    save_payload(args.extract, image["image_id"], payload)
            report[source.name] = dict(
                info,
                file_bytes=len(data),
                file_sha256=hashlib.sha256(data).hexdigest(),
                images=[image for image, _ in images],
            )
    except (ValueError, OSError) as error:
        parser.exit(1, f"{source}: {error}\n")
    sys.stdout.write(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
