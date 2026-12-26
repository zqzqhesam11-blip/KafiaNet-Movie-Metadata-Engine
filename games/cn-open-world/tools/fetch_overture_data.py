#!/usr/bin/env python3
"""Download Overture building, building_part, and transportation segment data for the map bounding box."""
import argparse
import json
import math
import shutil
import subprocess
from pathlib import Path

EARTH=6371008.8

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",type=Path,required=True)
    parser.add_argument("--output-dir",type=Path,required=True)
    args=parser.parse_args()
    cli=shutil.which("overturemaps")
    if not cli:
        raise RuntimeError("Install overturemaps with pip before running this tool")
    cfg=json.loads(args.config.read_text(encoding="utf-8"))
    lat=float(cfg["center_latitude"])
    lon=float(cfg["center_longitude"])
    radius=float(cfg["radius_m"])+35.0
    dlat=math.degrees(radius/EARTH)
    dlon=math.degrees(radius/(EARTH*math.cos(math.radians(lat))))
    bbox=",".join(f"{v:.8f}" for v in [lon-dlon,lat-dlat,lon+dlon,lat+dlat])
    args.output_dir.mkdir(parents=True,exist_ok=True)
    manifest={"provider":"Overture Maps Foundation","release":"latest STAC at build time","bbox":bbox,"features":{}}
    for feature_type in ("building","building_part","segment"):
        output=args.output_dir/f"overture_{feature_type}.geojson"
        cmd=[cli,"download",f"--bbox={bbox}","-f","geojson","--type",feature_type,"-o",str(output)]
        result=subprocess.run(cmd,text=True,capture_output=True)
        if result.returncode:
            if feature_type=="building":
                raise RuntimeError(result.stderr[-4000:])
            output.write_text(json.dumps({"type":"FeatureCollection","features":[]})+"\n",encoding="utf-8")
        payload=json.loads(output.read_text(encoding="utf-8"))
        manifest["features"][feature_type]={"file":output.name,"count":len(payload.get("features",[]))}
        print(feature_type,manifest["features"][feature_type]["count"],flush=True)
    (args.output_dir/"overture_sources.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
