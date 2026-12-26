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
    # The Android engine rewrites IMG MODELS\... to TEXDB\... while loading gta.dat.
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
      "# Merge these directives into the original data/gta.dat only after checking exact game data.\\n"
      "# Keep order: IMG before IDE, IDE before COLFILE, and IPL last.\\n"
      "# Do NOT remove or replace data/default.dat's existing WEAPONS.COL directive.\\n"
      "# Android loader reads each COLFILE separately; COLL/COL2/COL3 records attach by model name.\\n"
      "# SUNAYNAH uses unique snyc* names, so it is additive; original weapon collision stays untouched.\\n"
      "# Android engine maps IMG MODELS\\\\... to TEXDB\\\\... internally.\\n"
      "IMG MODELS\\\\SUNAYNAH.IMG\\n"
      "IDE DATA\\\\MAPS\\\\SUNAYNAH\\\\SUNAYNAH.IDE\\n"
      "COLFILE 0 MODELS\\\\COLL\\\\SUNAYNAH.COL\\n"
      "IPL DATA\\\\MAPS\\\\SUNAYNAH\\\\SUNAYNAH.IPL\\n"
    )
    (a.out/"GTA.DAT.FRAGMENT.TXT").write_text(fragment,encoding="ascii")
    readme=f"""# Al-Sunaynah GTA SA Android 2.10 map staging pack

This is a map-asset staging package, not an APK and not yet proven in the running game.

## Contents
- TEXDB/SUNAYNAH.IMG: GTA SA IMG v2 archive containing the district chunk DFF assets.
- MODELS/COLL/SUNAYNAH.COL: concatenated COL3 collision records for those chunks.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IDE: model definitions.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IPL: matching world placements.
- GTA.DAT.FRAGMENT.TXT: proposed registration lines; the original weapon collision directive is preserved.

## Why the model count is smaller
The exact user-supplied GTA SA Android 2.10 OBB audit reports 13,983 stock regular OBJ model definitions, an internal engine reserve of 8, and a regular atomic-model store capacity of 14,000. That leaves **{manifest.get("atomic_store_audit",{}).get("available_regular_model_slots", "the audited available")}** additional regular atomic model definitions. This build consolidates 217 mapped building meshes, 16 road tiles and 8 terrain tiles into **{len(names)}** spatial streaming chunks. The chunking pass preserves the original source triangles, faces and per-face material assignments; it changes streaming granularity, not the mapped building footprints. See MODEL_MANIFEST.JSON and ENGINE_COMPATIBILITY_REPORT.JSON.

Each chunk is constrained to at most 60,000 visual/collision vertices and faces, and its COL3 signed-coordinate half-span is kept below 245 metres. Android runtime behavior still needs testing.

## Collision: keep WEAPONS.COL
Do not edit or delete the original data/default.dat line that loads MODELS\\COLL\\WEAPONS.COL. The package adds a separate COLFILE directive for SUNAYNAH.COL. In the pinned Android engine source, LoadLevel routes each COLFILE through CFileLoader::LoadCollisionFile at LEVEL_GENERIC; the reader accepts COLL, COL2 and COL3 record tags and resolves each record by its 24-byte model name. The five records in the original WEAPONS.COL (molotov, grenade, TearGas, missile and satchel) remain in their original archive. The new SUNAYNAH records use the unique names snyc0001 onward, so they do not replace the weapon records. Keep both files.

## Exact-game audit and install sequence
The build's capacity budget is tied to the locally verified GTA SA Android 2.10 APK/OBB fingerprints recorded in the audit JSON. The install checker must also be run against the user's extracted DATA folder and all installed mod IDE files. It checks model-ID conflicts, regular/damageable atomic capacity, IMG table occupancy and IPL capacity.

Install only on a separate, backed-up copy:
1. Copy TEXDB/SUNAYNAH.IMG into the matching TEXDB directory.
2. Copy MODELS/COLL/SUNAYNAH.COL into MODELS/COLL, leaving WEAPONS.COL untouched.
3. Copy DATA/MAPS/SUNAYNAH/ into the game's DATA tree.
4. Merge GTA.DAT.FRAGMENT.TXT into the original data/gta.dat, maintaining the specified order: IMG, IDE, COLFILE, IPL.
5. Test startup, rendering, collision, streaming, performance and driving on the duplicate copy before changing the normal installation.

The IMG declaration is registered as MODELS\\SUNAYNAH.IMG because the engine maps it internally to TEXDB\\SUNAYNAH.IMG. No automatic patching of gta.dat, APK or OBB is performed.

## Geometry accuracy
This pilot contains 217 OSM-mapped building footprints in a small Al-Sunaynah test zone, not the entire district. Positions and footprints are mapped; heights, floor counts, facade features and roof details remain estimates rather than per-building photogrammetry. Road widths are inferred; the published survey elevation datum is unspecified. No custom TXD texture atlas is included.

DFF uses DragonFF's GTA SA PC RenderWare 0x36003 profile and collision uses COL3. Android runtime compatibility, visuals, collision and performance remain unverified.

OpenStreetMap data: © OpenStreetMap contributors, ODbL. DragonFF exporter: GPL-3.0; preserve applicable notices.
"""
    (a.out/"README_INSTALL.txt").write_text(readme,encoding="utf-8")
    a.zip.parent.mkdir(parents=True,exist_ok=True)
    if a.zip.exists(): a.zip.unlink()
    def write_zip():
        with zipfile.ZipFile(a.zip,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for p in sorted(a.out.rglob("*")):
                if p.is_file(): z.write(p,p.relative_to(a.out).as_posix())
    atomic=manifest.get("atomic_store_audit",{})
    totals=manifest.get("totals",{})
    result={"status":"success","models":len(names),"streamed_district_chunks":len(names),
      "source_component_models":totals.get("input_component_models"),"building_footprints_preserved":totals.get("building_footprints_preserved"),
      "available_regular_atomic_slots":atomic.get("available_regular_model_slots"),
      "regular_atomic_slots_free_after_install":atomic.get("estimated_free_after_install"),
      "atomic_model_store_free_capacity_verified":bool(atomic.get("fits_exact_audited_game_data")),
      "dff_reference_files":len(names),"img_archive":"TEXDB/SUNAYNAH.IMG",
      "img_entries":len(names),"col3_records":len(names),"colfile_directives_required":1,
      "existing_weapons_col_preserved":True,"collision_strategy":"separate additive COLFILE; unique model names",
      "ipl_file_slots_required":1,"additional_img_slots_required":1,"engine_img_slot_availability_checked":False,
      "user_game_mod_model_id_conflicts_checked":False,"android_runtime_tested":False,"zip":str(a.zip)}
    (a.out/"ASSEMBLY_REPORT.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    write_zip()
    print(json.dumps(result,ensure_ascii=False))

if __name__=="__main__": main()
