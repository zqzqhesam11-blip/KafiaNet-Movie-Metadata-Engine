#!/usr/bin/env python3
"""Inventory nearby KartaView street photos as references; never packages source photos."""
import argparse
import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

EARTH=6371008.8
API="https://api.kartaview.org/2.0/photo/"

def haversine(a_lat,a_lon,b_lat,b_lon):
    p1,p2=math.radians(a_lat),math.radians(b_lat)
    dp,dl=math.radians(b_lat-a_lat),math.radians(b_lon-a_lon)
    value=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*EARTH*math.asin(math.sqrt(value))

def bearing(a_lat,a_lon,b_lat,b_lon):
    p1,p2=math.radians(a_lat),math.radians(b_lat)
    dl=math.radians(b_lon-a_lon)
    y=math.sin(dl)*math.cos(p2)
    x=math.cos(p1)*math.sin(p2)-math.sin(p1)*math.cos(p2)*math.cos(dl)
    return (math.degrees(math.atan2(y,x))+360)%360

def angle_delta(a,b):
    return abs((a-b+180)%360-180)

def query(lat,lon,radius):
    params={"lat":f"{lat:.7f}","lng":f"{lon:.7f}","zoomLevel":"18","join":"sequence","radius":f"{radius:.0f}","orderBy":"distance","orderDirection":"asc"}
    request=urllib.request.Request(API+"?"+urllib.parse.urlencode(params),headers={"User-Agent":"KafiaNet-Open-World/0.5","Accept":"application/json"})
    with urllib.request.urlopen(request,timeout=25) as response:
        data=json.loads(response.read().decode("utf-8")).get("result",{}).get("data",[])
    if isinstance(data,dict):
        data=data.get("photos",data.get("items",[]))
    return data if isinstance(data,list) else []

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--map",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--radius-m",type=float,default=330)
    args=parser.parse_args()
    data=json.loads(args.map.read_text(encoding="utf-8"))
    center=data.get("center",{})
    lat=float(center.get("latitude",15.35866))
    lon=float(center.get("longitude",44.17268))
    radius=float(args.radius_m)
    dy=radius*.42/111320
    dx=radius*.42/(111320*math.cos(math.radians(lat)))
    locations=[(lat,lon),(lat+dy,lon),(lat-dy,lon),(lat,lon+dx),(lat,lon-dx)]
    records={}
    errors=[]
    for qlat,qlon in locations:
        try:
            for item in query(qlat,qlon,radius*.72):
                nested=item.get("data",{}) if isinstance(item.get("data"),dict) else {}
                photo_id=str(item.get("id",nested.get("id","")))
                try:
                    plat=float(item.get("lat",nested.get("lat")))
                    plon=float(item.get("lng",item.get("lon",nested.get("lng",nested.get("lon")))))
                except (TypeError,ValueError):
                    continue
                distance=haversine(lat,lon,plat,plon)
                if distance>radius:
                    continue
                if not photo_id:
                    photo_id=f"{plat:.7f},{plon:.7f}"
                sequence=item.get("sequence",{}) if isinstance(item.get("sequence"),dict) else {}
                records[photo_id]={
                    "id":photo_id,"latitude":plat,"longitude":plon,
                    "distance_m":round(distance,1),
                    "heading":float(item.get("heading",nested.get("heading",0)) or 0),
                    "fov":float(item.get("fieldOfView",nested.get("fieldOfView",0)) or 0),
                    "shot_date":str(item.get("shotDate",nested.get("shotDate",item.get("dateAdded","")))),
                    "sequence_id":str(item.get("sequenceId",nested.get("sequenceId",sequence.get("id","")))),
                    "image_url":str(item.get("fileurl",nested.get("fileurl",item.get("fileUrl","")))),
                    "thumbnail_url":str(item.get("fileurlTh",nested.get("fileurlTh",""))),
                }
        except Exception as exc:
            errors.append(f"{qlat:.6f},{qlon:.6f}: {type(exc).__name__}: {exc}")
        time.sleep(.15)
    photos=sorted(records.values(),key=lambda item:item["distance_m"])
    matched=0
    for building in data.get("buildings",[]):
        point=building.get("center",{})
        east,north=float(point.get("x",0)),float(point.get("y",0))
        target_lat=lat+math.degrees(north/EARTH)
        target_lon=lon+math.degrees(east/(EARTH*math.cos(math.radians(lat))))
        refs=[]
        for photo in photos:
            dist=haversine(photo["latitude"],photo["longitude"],target_lat,target_lon)
            if dist>45:
                continue
            direction=bearing(photo["latitude"],photo["longitude"],target_lat,target_lon)
            fov=photo["fov"]
            visible=180 if fov>=300 else max(25,fov/2 if fov else 50)
            delta=angle_delta(photo["heading"],direction)
            if delta<=visible:
                refs.append({"photo_id":photo["id"],"sequence_id":photo["sequence_id"],"distance_m":round(dist,1),"heading_delta_degrees":round(delta,1),"shot_date":photo["shot_date"],"image_url":photo["image_url"]})
        refs.sort(key=lambda item:(item["distance_m"],item["heading_delta_degrees"]))
        building["visual_references"]=refs[:4]
        building["visual_reference_status"]="street_frame_candidate" if refs else "no_public_frame_found_in_query"
        matched+=bool(refs)
    report={
        "provider":"KartaView public street-level imagery API",
        "status":"queried" if not errors else ("partial" if photos else "api_unavailable"),
        "center":{"latitude":lat,"longitude":lon},
        "radius_m":radius,
        "photo_count":len(photos),
        "unique_sequences":len({p["sequence_id"] for p in photos if p["sequence_id"]}),
        "buildings_with_candidate_frames":matched,
        "total_buildings":len(data.get("buildings",[])),
        "buildings_without_candidate_frames":len(data.get("buildings",[]))-matched,
        "api_errors":errors,
        "photos":photos,
        "licensing_note":"Reference inventory only: verify photo-specific licences and attribution before distributing or baking source photos into textures."
    }
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    args.map.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="photos"},ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
