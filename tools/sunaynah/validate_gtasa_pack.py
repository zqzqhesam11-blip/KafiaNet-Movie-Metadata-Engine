#!/usr/bin/env python3
"""Validate chunked GTA SA DFF/COL3, IDE/IPL, IMG and exact-data capacity outputs."""
from __future__ import annotations
import argparse, json, struct
from pathlib import Path

SECTOR=2048


def rows(path, section, fields):
    active=False; out=[]
    for raw in path.read_text(encoding="ascii").splitlines():
        line=raw.strip()
        if not line or line.startswith("#"): continue
        if line.lower()==section: active=True; continue
        if line.lower()=="end": active=False; continue
        if active:
            parts=[p.strip() for p in line.split(",")]
            if len(parts)!=fields: raise RuntimeError(f"{path.name}: malformed {section} row: {line}")
            out.append(parts)
    return out


def col_record(path, expected_id):
    b=path.read_bytes()
    if len(b)<32 or b[:4]!=b"COL3": raise RuntimeError(f"{path.name}: invalid COL3 header")
    size=struct.unpack_from("<I",b,4)[0]
    if size+8!=len(b): raise RuntimeError(f"{path.name}: COL3 record length mismatch")
    mid=struct.unpack_from("<H",b,30)[0]
    if mid!=expected_id: raise RuntimeError(f"{path.name}: COL3 id {mid} != IDE id {expected_id}")
    return b


def validate_img(path, expected, dff_dir):
    b=path.read_bytes()
    if len(b)<8 or b[:4]!=b"VER2": raise RuntimeError("Expected GTA SA IMG v2 (VER2)")
    count=struct.unpack_from("<I",b,4)[0]
    if count!=len(expected): raise RuntimeError(f"IMG count {count} != expected {len(expected)}")
    directory_end=8+count*32
    if directory_end>len(b): raise RuntimeError("IMG directory exceeds archive")
    names=set(); ranges=[]
    for i in range(count):
        off=8+i*32
        sector,stream,archive,nameb=struct.unpack_from("<IHH24s",b,off)
        name=nameb.split(b"\0",1)[0].decode("ascii")
        if not name or name in names: raise RuntimeError(f"Empty/duplicate IMG entry {name!r}")
        names.add(name)
        if archive!=0 or stream==0: raise RuntimeError(f"{name}: invalid IMG v2 sector fields")
        start=sector*SECTOR; end=start+stream*SECTOR
        if start<directory_end or end>len(b): raise RuntimeError(f"{name}: invalid IMG payload range")
        payload=(dff_dir/name).read_bytes()
        if b[start:start+len(payload)]!=payload: raise RuntimeError(f"{name}: IMG payload differs from DFF")
        ranges.append((start,end,name))
    if names!=set(expected): raise RuntimeError("IMG entry names differ from DFF manifest")
    ranges.sort()
    for left,right in zip(ranges,ranges[1:]):
        if left[1]>right[0]: raise RuntimeError(f"IMG entries overlap: {left[2]} and {right[2]}")
    return {"format":"VER2","entries":count,"archive_bytes":len(b),"sector_size":SECTOR,"payloads_checked":count}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--source",type=Path,required=True)
    ap.add_argument("--export",type=Path,required=True)
    ap.add_argument("--img",type=Path,required=True)
    a=ap.parse_args()
    manifest=json.loads((a.source/"model_manifest.json").read_text(encoding="utf-8"))
    compat=json.loads((a.source/"engine_compatibility_report.json").read_text(encoding="utf-8"))
    export_report=json.loads((a.export/"renderware_export_report.json").read_text(encoding="utf-8"))
    models=manifest["models"]
    expected={m["model_name"]:int(m["model_id"]) for m in models}
    if len(expected)!=len(models) or len(set(expected.values()))!=len(models):
        raise RuntimeError("Duplicate model names or IDs")
    limit=int(compat.get("model_id_limit_exclusive",0))
    if compat.get("status")!="passed_static_source_checks" or limit<=0:
        raise RuntimeError("Static pinned-engine source check failed")
    if min(expected.values())<0 or max(expected.values())>=limit:
        raise RuntimeError("Custom IDs outside pinned engine range")
    if manifest.get("ids",{}).get("engine_model_limit_exclusive")!=limit:
        raise RuntimeError("Manifest/engine model limit mismatch")
    if compat.get("conflicts_with_pinned_ModelIds_h")!=0 or compat.get("colfile_target_slot")!=0:
        raise RuntimeError("Pinned stock-ID or COLFILE routing check failed")

    capacity=manifest.get("atomic_store_audit",{})
    available=int(capacity.get("available_regular_model_slots",-1))
    if not capacity.get("fits_exact_audited_game_data") or available<0 or len(models)>available:
        raise RuntimeError("Chunk models exceed the exact audited regular atomic-model capacity")
    if not compat.get("atomic_model_store",{}).get("fits_exact_audited_game_data",True):
        raise RuntimeError("Engine compatibility report says atomic-model capacity is blocked")

    ide=rows(a.source/"sunaynah.ide","objs",5)
    ipl=rows(a.source/"sunaynah.ipl","inst",11)
    if {x[1]:int(x[0]) for x in ide}!=expected:
        raise RuntimeError("IDE records differ from model manifest")
    if {x[1]:int(x[0]) for x in ipl}!=expected:
        raise RuntimeError("IPL records differ from model manifest")

    # Check every combined chunk before Blender export: DFF and COL3 indices are 16-bit.
    total_components=0
    total_buildings=0
    for model in models:
        doc=json.loads((a.source/"models"/(model["model_name"]+".json")).read_text(encoding="utf-8"))
        visual=doc["visual"]; collision=doc["collision"]
        counts=(len(visual["vertices"]),len(visual["faces"]),len(collision["vertices"]),len(collision["faces"]))
        if counts[0]>60000 or counts[2]>60000 or counts[1]>60000 or counts[3]>60000:
            raise RuntimeError(f"{model['model_name']}: chunk exceeds conservative RenderWare/COL3 geometry limits")
        vmax=max(abs(float(v)) for point in visual["vertices"]+collision["vertices"] for v in point)
        if vmax*128.0>32000.0:
            raise RuntimeError(f"{model['model_name']}: COL3 signed-coordinate limit exceeded")
        total_components+=int(model.get("source",{}).get("component_models",0))
        total_buildings+=int(model.get("source",{}).get("building_footprints_preserved",0))
    if total_components!=int(manifest.get("totals",{}).get("input_component_models",-1)):
        raise RuntimeError("Not all source mesh components were retained in chunks")
    if total_buildings!=int(manifest.get("totals",{}).get("building_footprints_preserved",-1)):
        raise RuntimeError("Not all mapped building footprints were retained in chunks")

    dff_dir=a.export/"models"; col_dir=a.export/"collision"
    if {p.name for p in dff_dir.glob("*.dff")}!={n+".dff" for n in expected}:
        raise RuntimeError("DFF file set mismatch")
    if {p.name for p in col_dir.glob("*.col")}!={n+".col" for n in expected}:
        raise RuntimeError("COL3 file set mismatch")
    combined=col_dir/"SUNAYNAH.COL"
    with combined.open("wb") as out:
        for name,mid in sorted(expected.items(),key=lambda x:x[1]):
            dff=(dff_dir/(name+".dff")).read_bytes()
            if len(dff)<64 or dff[:4]!=b"\x10\x00\x00\x00":
                raise RuntimeError(f"{name}: invalid DFF clump signature")
            out.write(col_record(col_dir/(name+".col"),mid))
    blob=combined.read_bytes(); offset=0; seen={}
    while offset<len(blob):
        if offset+32>len(blob) or blob[offset:offset+4]!=b"COL3":
            raise RuntimeError(f"Invalid combined COL at {offset}")
        size=struct.unpack_from("<I",blob,offset+4)[0]; end=offset+8+size
        if end>len(blob) or end<=offset: raise RuntimeError("Invalid combined COL record length")
        name=blob[offset+8:offset+30].split(b"\0",1)[0].decode("ascii")
        mid=struct.unpack_from("<H",blob,offset+30)[0]
        if expected.get(name)!=mid or name in seen:
            raise RuntimeError(f"Combined COL name/ID mismatch: {name}/{mid}")
        seen[name]=mid; offset=end
    if offset!=len(blob) or seen!=expected:
        raise RuntimeError("Combined COL records incomplete")
    img=validate_img(a.img,{n+".dff":mid for n,mid in expected.items()},dff_dir)
    if export_report.get("models_exported")!=len(expected) or export_report.get("dff_files")!=len(expected) or export_report.get("col_files")!=len(expected):
        raise RuntimeError("RenderWare export report counts mismatch")

    result={
      "status":"success","streamed_chunks":len(expected),"ide_instances":len(ide),"ipl_instances":len(ipl),
      "dff_files":len(expected),"col3_records":len(expected),"combined_col_records":len(seen),
      "source_component_models":total_components,"building_footprints_preserved":total_buildings,
      "regular_atomic_store":{"capacity":capacity["regular_atomic_capacity"],
        "stock_regular_objs_count":capacity["stock_regular_objs_count"],
        "engine_internal_reserve":capacity["engine_internal_reserve"],
        "chunk_models":len(expected),"free_after_install":available-len(expected),"fits":True},
      "img_archive":img,"allocated_model_id_range":[min(expected.values()),max(expected.values())],
      "engine_model_id_limit_exclusive":limit,"stock_ids_checked_against_pinned_header":True,
      "user_installed_game_mod_ids_checked":False,"img_slot_availability_checked":False,
      "android_runtime_tested":False,
      "collision_integration":"Existing default.dat WEAPONS.COL remains untouched; SUNAYNAH.COL is registered as a separate additive COLFILE and contains unique snyc* model names."
    }
    (a.export/"package_validation.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__": main()
