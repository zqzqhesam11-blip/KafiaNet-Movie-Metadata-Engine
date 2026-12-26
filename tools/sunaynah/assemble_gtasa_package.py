#!/usr/bin/env python3
"""Assemble DFF/COL/IDE/IPL outputs into a cautious GTA SA staging package."""
from __future__ import annotations
import argparse, json, shutil, zipfile
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--export", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--zip", type=Path, required=True)
    a = ap.parse_args()

    if a.out.exists():
        shutil.rmtree(a.out)
    model_manifest = json.loads((a.source / "model_manifest.json").read_text(encoding="utf-8"))
    names = [m["model_name"] for m in model_manifest["models"]]
    if len(names) != len(set(names)):
        raise RuntimeError("Duplicate model names in manifest")

    dffs = a.export / "models"
    cols = a.export / "collision"
    if len(list(dffs.glob("*.dff"))) != len(names):
        raise RuntimeError("DFF file count does not match manifest")
    if len(list(cols.glob("*.col"))) != len(names):
        raise RuntimeError("COL file count does not match manifest")

    models_out = a.out / "models"
    coll_out = models_out / "coll"
    data_out = a.out / "DATA" / "MAPS" / "SUNAYNAH"
    models_out.mkdir(parents=True, exist_ok=True)
    coll_out.mkdir(parents=True, exist_ok=True)
    data_out.mkdir(parents=True, exist_ok=True)

    for name in names:
        shutil.copy2(dffs / f"{name}.dff", models_out / f"{name}.dff")

    # GTA COL archives contain concatenated COL model records.
    col_archive = coll_out / "SUNAYNAH.COL"
    col_bytes = bytearray()
    for name in names:
        chunk = (cols / f"{name}.col").read_bytes()
        if chunk[:4] != b"COL3":
            raise RuntimeError(f"{name}: invalid COL3 header")
        col_bytes.extend(chunk)
    col_archive.write_bytes(col_bytes)
    if col_bytes.count(b"COL3") != len(names):
        raise RuntimeError("Combined COL archive record count mismatch")

    shutil.copy2(a.source / "sunaynah.ide", data_out / "SUNAYNAH.IDE")
    shutil.copy2(a.source / "sunaynah.ipl", data_out / "SUNAYNAH.IPL")
    fragment = (
        "# Add these lines to the installed game's data/gta.dat only after checking model ID conflicts.\n"
        "IDE DATA\\MAPS\\SUNAYNAH\\SUNAYNAH.IDE\n"
        "IPL DATA\\MAPS\\SUNAYNAH\\SUNAYNAH.IPL\n"
        "COLFILE 0x0 MODELS\\COLL\\SUNAYNAH.COL\n"
    )
    (data_out / "GTA.DAT.FRAGMENT.TXT").write_text(fragment, encoding="ascii")

    shutil.copy2(a.source / "model_manifest.json", a.out / "MODEL_MANIFEST.json")
    shutil.copy2(a.export / "renderware_export_report.json", a.out / "RENDERWARE_EXPORT_REPORT.json")
    shutil.copy2(a.export / "package_validation.json", a.out / "PACKAGE_VALIDATION.json")

    readme = """# Al-Sunaynah GTA SA RenderWare staging pack

This is a first-stage asset pack, not an installable APK and not a proven in-game map.

## Contents
- models/*.dff: individual RenderWare building, road and terrain models.
- models/coll/SUNAYNAH.COL: concatenated COL3 collision records.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IDE and SUNAYNAH.IPL: model definitions and map placements.
- DATA/MAPS/SUNAYNAH/GTA.DAT.FRAGMENT.TXT: registration lines to review and add manually.

## Before installation
1. Back up the original game files.
2. Run tools/sunaynah/check_gtasa_stock_ids.py against the original game's data directory and this pack's SUNAYNAH.IDE. The allocated IDs remain provisional until checked against the exact installed game and mod set.
3. The loose DFF files here are staging files. Stock GTA SA normally loads models from an IMG archive or a compatible mod loader; this pack does not inject them into gta3.img.
4. Copy the IDE/IPL files into data/maps/SUNAYNAH/, then manually append the reviewed IDE, IPL and COLFILE lines to data/gta.dat.
5. Test on a backed-up, user-owned GTA SA Android 2.10 installation. The DFF files were serialized with DragonFF's GTA SA PC profile 0x36003 and the collision records use COL3. Android runtime compatibility has not yet been proven.

## Accuracy and limitations
Building positions and footprints come from OpenStreetMap. Heights, floors and facade details are estimates, not per-building photo-verified reconstructions. Road widths are inferred. The terrain uses published survey control points whose vertical datum is unspecified. No custom TXD textures are included; diffuse face colours are used.

OpenStreetMap data: © OpenStreetMap contributors (ODbL). Exporter: DragonFF, GPL-3.0, pinned by the build workflow.
"""
    (a.out / "README_INSTALL.txt").write_text(readme, encoding="utf-8")

    a.zip.parent.mkdir(parents=True, exist_ok=True)
    if a.zip.exists():
        a.zip.unlink()

    result = {
        "status": "success",
        "models": len(names),
        "dff_loose_files": len(names),
        "col3_records": len(names),
        "combined_col_bytes": len(col_bytes),
        "ide": str((data_out / "SUNAYNAH.IDE").relative_to(a.out)),
        "ipl": str((data_out / "SUNAYNAH.IPL").relative_to(a.out)),
        "zip": str(a.zip),
        "runtime_tested": False,
        "stock_ids_checked": False,
    }
    (a.out / "ASSEMBLY_REPORT.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with zipfile.ZipFile(a.zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(a.out.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(a.out).as_posix())
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
