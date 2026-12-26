#!/usr/bin/env python3
"""Assemble RenderWare assets into a GTA SA Android map staging package."""
from __future__ import annotations
import argparse, json, shutil, struct, zipfile
from pathlib import Path

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--source",type=Path,required=True)
    ap.add_argument("--export",type=Path,required=True)
    ap.add_argument("--img",type=Path,required=True)
    ap.add_argument("--out",type=Path,required=True)
    ap.add_argument("--zip",type=Path,required=True)
    a=ap.parse_args()
    if a.out.exists(): shutil.rmtree(a.out)
    manifest=json.loads((a.source/"model_manifest.json").read_text(encoding="utf-8"))
    models=manifest["models"]; names=[m["model_name"] for m in models]
    ids=[int(m["model_id"]) for m in models]; expected={m["model_name"]:int(m["model_id"]) for m in models}
    limit=int(manifest["ids"]["engine_model_limit_exclusive"])
    if len(set(names))!=len(names) or len(set(ids))!=len(ids) or min(ids)<0 or max(ids)>=limit:
        raise RuntimeError("Duplicate or out-of-range model names/IDs")
    dff_dir=a.export/"models"; col_dir=a.export/"collision"
    if {p.name for p in dff_dir.glob("*.dff")}!={n+".dff" for n in names}: raise RuntimeError("DFF files differ from manifest")
    if {p.name for p in col_dir.glob("*.col")}!={n+".col" for n in names}: raise RuntimeError("COL3 files differ from manifest")
    if not a.img.is_file() or a.img.read_bytes()[:4]!=b"VER2": raise RuntimeError("IMG v2 archive missing/invalid")
    models_out=a.out/"MODELS"; coll_out=models_out/"COLL"
    data_out=a.out/"DATA"/"MAPS"/"SUNAYNAH"; texdb_out=a.out/"TEXDB"; loose=models_out/"DFF_REFERENCE"
    for d in (coll_out,data_out,texdb_out,loose): d.mkdir(parents=True,exist_ok=True)
    # The Android engine rewrites IMG MODELS\\... to TEXDB\\... while loading gta.dat.
    shutil.copy2(a.img,texdb_out/"SUNAYNAH.IMG")
    for name in names: shutil.copy2(dff_dir/(name+".dff"),loose/(name+".dff"))
    combined=bytearray()
    for name in sorted(names,key=lambda n:expected[n]):
        b=(col_dir/(name+".col")).read_bytes()
        if len(b)<32 or b[:4]!=b"COL3" or struct.unpack_from("<H",b,30)[0]!=expected[name]:
            raise RuntimeError(f"{name}: COL3 header/model ID does not match IDE")
        if struct.unpack_from("<I",b,4)[0]+8!=len(b): raise RuntimeError(f"{name}: COL3 record length is invalid")
        combined.extend(b)
    if combined.count(b"COL3")!=len(names): raise RuntimeError("Combined COL archive count mismatch")
    (coll_out/"SUNAYNAH.COL").write_bytes(combined)
    shutil.copy2(a.source/"sunaynah.ide",data_out/"SUNAYNAH.IDE")
    shutil.copy2(a.source/"sunaynah.ipl",data_out/"SUNAYNAH.IPL")
    for name in ("model_manifest.json","engine_compatibility_report.json"):
        shutil.copy2(a.source/name,a.out/name.upper())
    for name in ("renderware_export_report.json","package_validation.json"):
        shutil.copy2(a.export/name,a.out/name.upper())
    img_report=a.img.with_suffix(".img_report.json")
    if img_report.exists(): shutil.copy2(img_report,a.out/"IMG_BUILD_REPORT.json")
    fragment=(
      "# Merge these directives into the original data/gta.dat only after checking exact game data.\n"
      "# Keep order: IMG before IDE, IDE before COLFILE, and IPL last.\n"
      "# The Android engine maps IMG MODELS\\\\... to TEXDB\\\\... internally.\n"
      "IMG MODELS\\\\SUNAYNAH.IMG\n"
      "IDE DATA\\\\MAPS\\\\SUNAYNAH\\\\SUNAYNAH.IDE\n"
      "COLFILE 0 MODELS\\\\COLL\\\\SUNAYNAH.COL\n"
      "IPL DATA\\\\MAPS\\\\SUNAYNAH\\\\SUNAYNAH.IPL\n"
    )
    (a.out/"GTA.DAT.FRAGMENT.TXT").write_text(fragment,encoding="ascii")
    readme="""# Al-Sunaynah GTA SA Android 2.10 map staging pack

This is a map-asset staging package, not an APK and not yet proven in the running game.

## Contents
- TEXDB/SUNAYNAH.IMG: GTA SA IMG v2 archive containing the DFF assets.
- MODELS/COLL/SUNAYNAH.COL: concatenated COL3 collision records with matching model IDs.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IDE: model definitions.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IPL: matching world placements.
- GTA.DAT.FRAGMENT.TXT: proposed registration lines. Preserve their order.

## Engine limits and required pre-install audit
The pinned engine model-info range is 0-19999, with TXD resources beginning at 20000. The generated IDs are allocated from the first contiguous free range after the pinned stock ModelIds.h IDs. This build's allocated range is in MODEL_MANIFEST.JSON and ENGINE_COMPATIBILITY_REPORT.JSON. The exact installed game and mods still need a separate audit.

The engine has a fixed eight-entry IMG table, 256 IPL slots and 255 collision slots. This map needs one extra IMG archive, one extra IPL entry and one COLFILE declaration. The Android LoadLevel implementation routes COLFILE into generic collision slot 0; it does not allocate a new collision slot for each declaration.

Run tools/sunaynah/check_gtasa_install.py on the extracted DATA folder from the user's own GTA SA Android 2.10 OBB, using the pinned engine checkout and this package's IDE and manifest. It checks installed IDE model-ID conflicts, standard and damageable atomic-model capacity, IMG entries (fixed table of eight), and IPL entries. Do not install if the report blocks it. Static checks do not replace a game runtime test.

## Install only on a separate, backed-up copy
1. Extract a legitimate copy of the original Android 2.10 OBB.
2. Run the install audit. Model IDs must not conflict with exact game IDE files or installed mods; IMG/IPL/atomic capacities must fit.
3. Copy TEXDB/SUNAYNAH.IMG into the game's matching TEXDB directory.
4. Copy MODELS/COLL/SUNAYNAH.COL into MODELS/COLL.
5. Copy DATA/MAPS/SUNAYNAH/ into the game's DATA tree.
6. Merge directives from GTA.DAT.FRAGMENT.TXT into the original data/gta.dat, maintaining order. IMG must be available before IDE resolves model streaming images; IDE definitions must exist before COLFILE records attach collision; IPL is last so placements resolve.
7. Test only on the duplicate game copy. Verify startup, rendering, collisions, streaming, performance and driving before replacing any normal game installation.

The IMG declaration is registered as MODELS\\SUNAYNAH.IMG because this engine maps it internally to TEXDB\\SUNAYNAH.IMG. No automatic patching of gta.dat or installed OBB is done.

## Geometry accuracy
This pilot contains 217 OSM-mapped building footprints and 24 OSM road centre-lines, represented as individual building models and tiled shared road/terrain meshes. It covers the test zone, not all Al-Sunaynah. Building positions and footprints are mapped; heights, floor counts and façade details are estimates, not exact per-building photo reconstructions. Road widths are inferred. Survey elevation datum is unspecified.

No custom TXD texture atlas is included. DFF models were serialized with DragonFF's GTA SA PC RenderWare 0x36003 profile and collision is COL3; Android runtime compatibility remains unverified.

OpenStreetMap data: © OpenStreetMap contributors, ODbL. DragonFF exporter: GPL-3.0; preserve applicable license notices.
"""
    (a.out/"README_INSTALL.txt").write_text(readme,encoding="utf-8")
    a.zip.parent.mkdir(parents=True,exist_ok=True)
    if a.zip.exists(): a.zip.unlink()
    def write_zip():
        with zipfile.ZipFile(a.zip,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for p in sorted(a.out.rglob("*")):
                if p.is_file(): z.write(p,p.relative_to(a.out).as_posix())
    result={"status":"success","models":len(names),"dff_reference_files":len(names),"img_archive":"TEXDB/SUNAYNAH.IMG",
      "img_entries":len(names),"col3_records":len(names),"colfile_directives_required":1,"colfile_target_slot":0,
      "ipl_file_slots_required":1,"additional_img_slots_required":1,"engine_img_slot_availability_checked":False,
      "user_game_mod_model_id_conflicts_checked":False,"atomic_model_store_free_capacity_verified":False,
      "android_runtime_tested":False,"zip":str(a.zip)}
    (a.out/"ASSEMBLY_REPORT.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    write_zip()
    print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__": main()
