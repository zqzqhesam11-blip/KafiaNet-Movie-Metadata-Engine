#!/usr/bin/env python3
"""Static install audit for a user-owned GTA SA Android 2.10 DATA tree."""
from __future__ import annotations
import argparse, json, re
from pathlib import Path

MODEL_SECTIONS={"objs","tobj","hier","anim","cars","peds","weap"}

def define(path,name):
    m=re.search(rf"^\s*#define\s+{re.escape(name)}\s+(\d+)\b",path.read_text(errors="replace"),re.M)
    if not m: raise RuntimeError(f"Engine define missing: {name}")
    return int(m.group(1))

def unique_file(root,name):
    found=[p for p in root.rglob("*") if p.is_file() and p.name.lower()==name.lower()]
    canonical=[p for p in found if p.parent.name.lower()=="data"]
    if len(canonical)==1: return canonical[0]
    if len(found)==1: return found[0]
    if not found: raise RuntimeError(f"Missing {name} under {root}")
    raise RuntimeError(f"Multiple {name} files; specify the DATA directory: {found}")

def parse_ide(path):
    active=None; ids={}; regular=damage=0
    for no,raw in enumerate(path.read_text(encoding="latin-1",errors="replace").splitlines(),1):
        line=raw.strip()
        if not line or line.startswith("#"): continue
        low=line.lower()
        if low=="end": active=None; continue
        if low in MODEL_SECTIONS or low in {"2dfx","path","txdp","mlo"}: active=low; continue
        if active not in MODEL_SECTIONS: continue
        parts=[x.strip() for x in line.split(",")]
        try: mid=int(parts[0],0)
        except (ValueError,IndexError): continue
        ids.setdefault(mid,[]).append({"file":str(path),"line":no,"section":active,"entry":line})
        if active=="objs":
            flags=0
            if len(parts)>=5:
                try: flags=int(parts[4],0)
                except ValueError:
                    try: flags=int(parts[4],16)
                    except ValueError: flags=0
            if flags & 0x1000: damage+=1
            else: regular+=1
    return ids,regular,damage

def dat_directives(path):
    result={"IMG":[],"IDE":[],"IPL":[],"COLFILE":[]}
    for raw in path.read_text(encoding="latin-1",errors="replace").splitlines():
        line=raw.strip()
        if not line or line.startswith("#"): continue
        upper=line.upper()
        for key in result:
            if upper.startswith(key+" "):
                result[key].append(line[len(key):].strip()); break
    return result

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--game-data-root",type=Path,required=True,help="Extracted DATA folder from the user's own GTA SA Android 2.10 OBB")
    ap.add_argument("--engine-root",type=Path,required=True,help="Pinned gtasa-android-matching source checkout")
    ap.add_argument("--sunaynah-ide",type=Path,required=True)
    ap.add_argument("--sunaynah-model-manifest",type=Path,required=True)
    a=ap.parse_args()
    root=a.game_data_root.resolve(); engine=a.engine_root.resolve()
    mh=engine/"src/Code/ModelInfo/ModelInfo.h"
    sh=engine/"src/Code/Renderer/Streaming.h"
    mi=engine/"src/Code/ModelInfo/ModelInfo.cpp"
    limit=min(define(mh,"NUM_MODEL_INFOS"),define(sh,"RESOURCE_ID_TXD"))
    atomic_cap=define(mh,"NUM_ATOMIC_MODEL_INFOS")
    damage_cap=define(mh,"NUM_DAMAGE_ATOMIC_MODEL_INFOS")
    sm=sh.read_text(errors="replace")
    im=re.search(r"\bms_files\s*\[\s*(\d+)\s*\]",sm)
    if not im: raise RuntimeError("Could not read fixed IMG table size")
    img_cap=int(im.group(1))
    mit=mi.read_text(errors="replace")
    init=re.search(r"void\s+CModelInfo::Initialise\s*\(\s*\)(.*?)void\s+CModelInfo::PrintModelInfoStoreUsage",mit,re.S)
    if not init: raise RuntimeError("Cannot inspect CModelInfo::Initialise atomic model reserve")
    internal_reserve=len(re.findall(r"\bAddAtomicModel\s*\(",init.group(1)))

    ide_files=sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower()==".ide")
    if not ide_files: raise RuntimeError(f"No IDE files found under {root}")
    stock_ids={}; stock_regular=stock_damage=0
    for path in ide_files:
        ids,reg,dam=parse_ide(path); stock_regular+=reg; stock_damage+=dam
        for mid,entries in ids.items(): stock_ids.setdefault(mid,[]).extend(entries)

    manifest=json.loads(a.sunaynah_model_manifest.read_text(encoding="utf-8"))
    custom=manifest["models"]; mids=[int(m["model_id"]) for m in custom]
    names=[m["model_name"].lower() for m in custom]
    if not mids: raise RuntimeError("No custom models in manifest")
    if len(mids)!=len(set(mids)) or len(names)!=len(set(names)): raise RuntimeError("Duplicate custom model IDs/names")
    out_of_range=[i for i in mids if i<0 or i>=limit]
    conflicts={i:stock_ids[i] for i in mids if i in stock_ids}

    default_dat=unique_file(root,"default.dat"); gta_dat=unique_file(root,"gta.dat")
    directives={k:[] for k in ("IMG","IDE","IPL","COLFILE")}
    for path in (default_dat,gta_dat):
        parsed=dat_directives(path)
        for key,values in parsed.items():
            directives[key].extend({"file":str(path),"value":v} for v in values)
    # InitImageList reserves GTA3.IMG and GTA_INT.IMG; LoadLevel skips the GTA_INT entry.
    dat_img=sum(1 for x in directives["IMG"]
                if x["value"].replace("/","\\").strip().upper()!="MODELS\\GTA_INT.IMG")
    img_used=2+dat_img; img_after=img_used+1
    img_already=any(x["value"].replace("/","\\").upper().endswith("SUNAYNAH.IMG") for x in directives["IMG"])
    ipl_names={x["value"].replace("/","\\").strip().upper() for x in directives["IPL"]}
    ipl_used=1+len(ipl_names); ipl_after=ipl_used+1
    atomic_after=stock_regular+internal_reserve+len(custom)
    atomic_fits=atomic_after<=atomic_cap
    damage_fits=stock_damage<=damage_cap
    img_fits=img_after<=img_cap and not img_already
    ipl_cap=define(engine/"src/Code/Buildings/IplStore.cpp","NUM_IPL_FILES")
    ipl_fits=ipl_after<=ipl_cap
    blocked=bool(out_of_range or conflicts or not atomic_fits or not damage_fits or not img_fits or not ipl_fits)
    result={
      "status":"blocked" if blocked else "passed",
      "game_data_root":str(root),"ide_files_checked":len(ide_files),"stock_model_ids":len(stock_ids),
      "custom_models":len(custom),"custom_model_id_range":[min(mids),max(mids)],
      "engine_model_id_limit_exclusive":limit,"out_of_range_ids":out_of_range,"stock_model_id_conflicts":conflicts,
      "atomic_model_store":{"capacity":atomic_cap,"stock_regular_objs_count":stock_regular,
        "engine_internal_atomic_reserve_from_Initialise":internal_reserve,"sunaynah_regular_objs_count":len(custom),
        "estimated_used_after_install":atomic_after,"free_after_install":atomic_cap-atomic_after,"fits":atomic_fits},
      "damage_atomic_model_store":{"capacity":damage_cap,"stock_damage_objs_count":stock_damage,"fits":damage_fits},
      "img_archive_slots":{"capacity":img_cap,"engine_builtin_slots":2,"dat_img_directives_counted":dat_img,
        "currently_used_estimate":img_used,"additional_sunaynah_archives_required":1,"estimated_after_install":img_after,
        "sunaynah_already_registered":img_already,"fits":img_fits,"default_dat":str(default_dat),"gta_dat":str(gta_dat)},
      "ipl_slots":{"capacity":ipl_cap,"generic_slot":1,"unique_existing_ipl_names":len(ipl_names),
        "estimated_after_install":ipl_after,"fits":ipl_fits},
      "collision_file":{"custom_directives_required":1,"target":"generic collision slot 0",
        "existing_colfile_directives":len(directives["COLFILE"])},
      "audit_type":"static files only; Android runtime launch/render/collision test is still required"}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if blocked: raise SystemExit(2)

if __name__=="__main__": main()
