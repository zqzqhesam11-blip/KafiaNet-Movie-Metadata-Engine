#!/usr/bin/env python3
"""Build a standard GTA San Andreas Android/PC IMG version-2 archive from DFF files."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import struct
from pathlib import Path

SECTOR_SIZE = 2048
MAX_IMG_SECTORS_PER_FILE = 0xFFFF


def align_sector(value: int) -> int:
    return (value + SECTOR_SIZE - 1) // SECTOR_SIZE


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dff-dir", type=Path, required=True)
    ap.add_argument("--source", type=Path, required=True, help="Allocated GTA SA source manifest and IDE/IPL")
    ap.add_argument("--out", type=Path, required=True, help="Output path for SUNAYNAH.IMG")
    args = ap.parse_args()

    manifest = json.loads((args.source / "model_manifest.json").read_text(encoding="utf-8"))
    models = sorted(manifest["models"], key=lambda m: int(m["model_id"]))
    if not models:
        raise RuntimeError("No models are listed in model_manifest.json")
    expected = {f"{m['model_name']}.dff" for m in models}
    actual = {p.name for p in args.dff_dir.glob("*.dff")}
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise RuntimeError(f"DFF file set differs from manifest; missing={missing[:5]}, extra={extra[:5]}")

    items = []
    for model in models:
        path = args.dff_dir / f"{model['model_name']}.dff"
        name = path.name
        encoded = name.encode("ascii", errors="strict")
        if len(encoded) > 23:
            raise RuntimeError(f"IMG v2 names are limited to 23 bytes: {name}")
        data = path.read_bytes()
        if len(data) < 64 or data[:4] != b"\x10\x00\x00\x00":
            raise RuntimeError(f"{name}: unexpected DFF RenderWare clump header")
        sectors = align_sector(len(data))
        if sectors <= 0 or sectors > MAX_IMG_SECTORS_PER_FILE:
            raise RuntimeError(f"{name}: sector count outside IMG v2 uint16 range: {sectors}")
        items.append({"name": name, "path": path, "data": data, "sectors": sectors,
                      "sha256": hashlib.sha256(data).hexdigest(), "model_id": int(model["model_id"])})

    directory_bytes = 8 + 32 * len(items)
    first_data_sector = align_sector(directory_bytes)
    current_sector = first_data_sector
    for item in items:
        item["offset_sector"] = current_sector
        current_sector += item["sectors"]
    total_bytes = current_sector * SECTOR_SIZE
    if total_bytes >= 0x1_0000_0000:
        raise RuntimeError("IMG v2 archive would exceed the 4 GiB offset range")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("wb") as f:
        f.write(b"VER2")
        f.write(struct.pack("<I", len(items)))
        for item in items:
            name = item["name"].encode("ascii")
            f.write(struct.pack("<IHH24s", item["offset_sector"], item["sectors"], 0, name.ljust(24, b"\0")))
        f.write(b"\0" * (first_data_sector * SECTOR_SIZE - f.tell()))
        for item in items:
            if f.tell() != item["offset_sector"] * SECTOR_SIZE:
                raise RuntimeError(f"IMG offset misalignment while writing {item['name']}")
            f.write(item["data"])
            f.write(b"\0" * (item["sectors"] * SECTOR_SIZE - len(item["data"])))

    # Re-open the archive and validate its directory, sector offsets, names, and model payloads.
    archive = args.out.read_bytes()
    magic, count = archive[:4], struct.unpack_from("<I", archive, 4)[0]
    if magic != b"VER2" or count != len(items):
        raise RuntimeError("IMG v2 header verification failed")
    verified = []
    for i, item in enumerate(items):
        off = 8 + i * 32
        sector, stream_sectors, archive_sectors, name_bytes = struct.unpack_from("<IHH24s", archive, off)
        name = name_bytes.split(b"\0", 1)[0].decode("ascii")
        if name != item["name"] or sector != item["offset_sector"] or stream_sectors != item["sectors"] or archive_sectors != 0:
            raise RuntimeError(f"IMG directory mismatch for entry {i}: {name}")
        start = sector * SECTOR_SIZE
        size = len(item["data"])
        embedded = archive[start:start + size]
        if hashlib.sha256(embedded).hexdigest() != item["sha256"]:
            raise RuntimeError(f"IMG payload hash mismatch for {name}")
        verified.append({"name": name, "model_id": item["model_id"], "sector": sector,
                         "stream_sectors": stream_sectors, "bytes": size, "sha256": item["sha256"]})

    report = {
        "status": "success",
        "format": "GTA San Andreas IMG v2 (VER2)",
        "sector_size": SECTOR_SIZE,
        "entries": len(items),
        "directory_entry_size": 32,
        "archive_bytes": len(archive),
        "archive_sectors": len(archive) // SECTOR_SIZE,
        "first_payload_sector": first_data_sector,
        "payloads_hash_verified": len(verified) == len(items),
        "models": verified,
        "runtime_limit": "The game has a fixed eight-slot IMG table; the user's default.dat and gta.dat must be checked to confirm one free slot before registering this extra archive.",
    }
    report_path = args.out.with_suffix(".img_report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "success", "entries": len(items), "archive_bytes": len(archive),
                      "first_payload_sector": first_data_sector, "report": str(report_path)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
