#!/usr/bin/env python3
"""Tile shared meshes and allocate model IDs within the pinned GTA SA engine limits."""
from __future__ import annotations
import argparse, json, re
from pathlib import Path
import numpy as np

def define(path, name):
    m = re.search(rf"^\s*#define\s+{re.escape(name)}\s+(\d+)\b", path.read_text(errors="replace"), re.M)
    if not m: raise RuntimeError(f"Missing engine define {name}: {path}")
    return int(m.group(1))

def engine_limits(root):
    model_h=root/"src/Code/ModelInfo/ModelInfo.h"
    stream_h=root/"src/Code/Renderer/Streaming.h"
    col_h=root/"src/Code/Collision/ColStore.h"
    ipl_cpp=root/"src/Code/Buildings/IplStore.cpp"
    ids_h=root/"src/Code/Core/ModelIds.h"
    for p in (model_h,stream_h,col_h,ipl_cpp,ids_h):
        if not p.is_file(): raise RuntimeError(f"Missing pinned engine source: {p}")
    lim=min(define(model_h,"NUM_MODEL_INFOS"),define(stream_h,"RESOURCE_ID_TXD"))
    sm=stream_h.read_text(errors="replace")
    im=re.search(r"\bms_files\s*\[\s*(\d+)\s*\]",sm)
    if not im: raise RuntimeError("Cannot determine fixed IMG slot capacity")
    used=set(map(int,re.findall(r"^\s*#define\s+(?:MODEL|MODELID)_[A-Z0-9_]+\s+(\d+)\b",ids_h.read_text(errors="replace"),re.M)))
    used.update(map(int,re.findall(r"^\s*#define\s+MODELID_[A-Z0-9_]+\s+(\d+)\b",model_h.read_text(errors="replace"),re.M)))
    if not used or max(used)>=lim: raise RuntimeError("Pinned stock model IDs invalid or outside model-info range")
    return {"limit":lim,"used":used,"max":max(used),
            "model_infos":define(model_h,"NUM_MODEL_INFOS"),
            "atomic_infos":define(model_h,"NUM_ATOMIC_MODEL_INFOS"),
            "damage_atomic_infos":define(model_h,"NUM_DAMAGE_ATOMIC_MODEL_INFOS"),
            "txd_start":define(stream_h,"RESOURCE_ID_TXD"),
            "img_slots":int(im.group(1)),"col_slots":define(col_h,"NUM_COL_SLOTS"),
            "ipl_slots":define(ipl_cpp,"NUM_IPL_FILES")}

def tile_mesh(payload,size):
    v=np.asarray(payload["vertices"],dtype=float); f=np.asarray(payload["faces"],dtype=np.int64)
    if v.ndim!=2 or v.shape[1]!=3 or f.ndim!=2 or f.shape[1]!=3 or not len(f):
        raise RuntimeError("Expected non-empty triangular mesh with Nx3 vertices/faces")
    if f.min()<0 or f.max()>=len(v): raise RuntimeError("Mesh face index outside vertices")
    centres=v[f][:,:,:2].mean(axis=1)
    keys=np.floor((centres-v[:,:2].min(axis=0))/size).astype(int)
    buckets={}
    for i,(x,y) in enumerate(keys.tolist()): buckets.setdefault((x,y),[]).append(i)
    mats=payload.get("materials_rgba",[]); fm=payload.get("face_materials",[])
    if fm and len(fm)!=len(f): raise RuntimeError("Face/material count mismatch")
    out=[]
    for key,indices in sorted(buckets.items()):
        fi=np.asarray(indices,dtype=np.int64); sf=f[fi]
        used,inv=np.unique(sf.reshape(-1),return_inverse=True)
        nf=inv.reshape((-1,3)); nv=v[used].copy()
        cx=float((nv[:,0].min()+nv[:,0].max())/2); cy=float((nv[:,1].min()+nv[:,1].max())/2)
        nv[:,0]-=cx; nv[:,1]-=cy
        off=float(np.abs(nv).max())
        if off*128>32000: raise RuntimeError(f"COL3 tile {key} coordinate range too large: {off:.2f}m")
        out.append((key,cx,cy,{"vertices":np.round(nv,5).tolist(),"faces":nf.tolist(),
                              "materials_rgba":mats,"face_materials":[fm[i] for i in fi] if fm else []}))
    return out

def write_ide_ipl(root,models):
    ide=["objs"]; ipl=["inst"]
    for m in sorted(models,key=lambda x:int(x["model_id"])):
        mid=int(m["model_id"]); name=m["model_name"]; x,y,z=m["position_xyz"]
        ide.append(f"{mid}, {name}, generic, {float(m.get('draw_distance',300)):.1f}, 0")
        ipl.append(f"{mid}, {name}, 0, {float(x):.4f}, {float(y):.4f}, {float(z):.4f}, 0.000000, 0.000000, 0.000000, 1.000000, -1")
    (root/"sunaynah.ide").write_text("\n".join(ide+["end"])+"\n",encoding="ascii")
    (root/"sunaynah.ipl").write_text("\n".join(ipl+["end"])+"\n",encoding="ascii")

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--source",type=Path,required=True)
    ap.add_argument("--engine-root",type=Path,required=True)
    ap.add_argument("--tile-size",type=float,default=160.0)
    a=ap.parse_args()
    if a.tile_size<=0: raise RuntimeError("tile size must be positive")
    md=a.source/"models"; mp=a.source/"model_manifest.json"
    manifest=json.loads(mp.read_text(encoding="utf-8")); e=engine_limits(a.engine_root)
    shared=(("snyroad","snyr","roads"),("snyterr","snyt","terrain"))
    exists=[(md/f"{old}.json").is_file() for old,_,_ in shared]
    if any(exists) and not all(exists): raise RuntimeError("Only one shared road/terrain source mesh exists")
    if all(exists):
        models=[m for m in manifest["models"] if m["model_name"] not in {x[0] for x in shared}]
        counts={"roads":0,"terrain":0}
        for old,prefix,kind in shared:
            p=md/f"{old}.json"; original=json.loads(p.read_text(encoding="utf-8"))
            tiles=tile_mesh(original["visual"],a.tile_size)
            if not tiles or len(tiles)>=100: raise RuntimeError(f"Unexpected {kind} tile count {len(tiles)}")
            for n,(key,ox,oy,payload) in enumerate(tiles,1):
                name=f"{prefix}{n:04d}"; model=dict(original)
                model.update({"model_name":name,"position_xyz":[float(original["position_xyz"][0])+ox,float(original["position_xyz"][1])+oy,float(original["position_xyz"][2])],
                              "visual":payload,"collision":{"vertices":payload["vertices"],"faces":payload["faces"]}})
                model["source"]=dict(original.get("source",{}))
                model["source"].update({"tile":f"{key[0]:02d}_{key[1]:02d}","tile_size_m":a.tile_size,
                                        "col3_note":"Spatially tiled for signed 16-bit 1/128m collision coordinates"})
                (md/f"{name}.json").write_text(json.dumps(model,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
                models.append({k:model[k] for k in ("model_id","model_name","kind","position_xyz","draw_distance","source")})
            counts[kind]=len(tiles); p.unlink()
    else:
        models=list(manifest["models"])
        counts={"roads":sum(m.get("kind")=="road" for m in models),"terrain":sum(m.get("kind")=="terrain" for m in models)}
        if not counts["roads"] or not counts["terrain"]: raise RuntimeError("No shared meshes or tiled road/terrain models found")
    models.sort(key=lambda m:(0 if m["kind"]=="building" else 1 if m["kind"]=="road" else 2,m["model_name"]))
    names=[m["model_name"] for m in models]
    if len(names)!=len(set(names)): raise RuntimeError("Duplicate model names")
    start=e["max"]+1
    while start+len(models)<=e["limit"] and any(i in e["used"] for i in range(start,start+len(models))): start+=1
    if start+len(models)>e["limit"]: raise RuntimeError(f"No contiguous block for {len(models)} models below {e['limit']}")
    ids=list(range(start,start+len(models)))
    for m,mid in zip(models,ids):
        p=md/f"{m['model_name']}.json"; full=json.loads(p.read_text(encoding="utf-8"))
        full["model_id"]=mid; full.setdefault("source",{})["model_id_allocation"]="first free contiguous range after pinned stock ModelIds.h"
        p.write_text(json.dumps(full,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
        m.update({k:full[k] for k in ("model_id","model_name","kind","position_xyz","draw_distance","source")})
    if set(ids)&e["used"] or max(ids)>=e["limit"]: raise RuntimeError("Allocated IDs conflict with stock IDs or engine limit")
    manifest["models"]=models
    manifest["totals"]={"buildings":sum(m["kind"]=="building" for m in models),"roads":counts["roads"],"terrain":counts["terrain"],"models":len(models)}
    manifest["ids"]={"model_id_start":min(ids),"model_id_end":max(ids),"engine_model_limit_exclusive":e["limit"],
                     "stock_model_id_max":e["max"],"stock_model_ids_checked_against_pinned_header":True,"user_installed_mod_ids_checked":False}
    manifest["engine_constraints"]={"num_model_infos":e["model_infos"],"num_atomic_model_infos":e["atomic_infos"],
        "num_damage_atomic_model_infos":e["damage_atomic_infos"],"resource_id_txd":e["txd_start"],"col_file_slots":e["col_slots"],
        "ipl_file_slots":e["ipl_slots"],"img_archive_slots":e["img_slots"],"custom_colfile_directives_required":1,
        "custom_colfile_target_slot":0,"custom_ipl_files_required":1,"fits_static_engine_ranges":True,
        "atomic_store_free_capacity_tested_at_runtime":False}
    manifest["tiling"]={"tile_size_m":a.tile_size,"road_tiles":counts["roads"],"terrain_tiles":counts["terrain"],
                        "reason":"COL3 signed 16-bit vertices at 1/128m"}
    mp.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    write_ide_ipl(a.source,models)
    report={"status":"passed_static_source_checks","custom_models":len(models),"allocated_model_id_range":[min(ids),max(ids)],
        "model_id_limit_exclusive":e["limit"],"stock_model_id_max":e["max"],"conflicts_with_pinned_ModelIds_h":0,
        "custom_colfile_directives_required":1,"colfile_target_slot":0,"col_file_slots_capacity":e["col_slots"],
        "custom_ipl_files_required":1,"ipl_file_slots_capacity":e["ipl_slots"],"img_archive_slots_capacity":e["img_slots"],
        "additional_img_archives_required":1,"atomic_model_store_capacity":e["atomic_infos"],"damage_atomic_model_store_capacity":e["damage_atomic_infos"],
        "atomic_model_store_free_capacity_verified":False,"user_installed_game_mod_ids_verified":False,"android_runtime_load_tested":False,
        "pinned_engine_root":str(a.engine_root)}
    (a.source/"engine_compatibility_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"buildings":manifest["totals"]["buildings"],"road_tiles":counts["roads"],"terrain_tiles":counts["terrain"],
        "models":len(models),"allocated_ids":[min(ids),max(ids)],"engine_model_limit_exclusive":e["limit"]},ensure_ascii=False))

if __name__=="__main__": main()
