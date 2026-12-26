#!/usr/bin/env python3
"""Spatially enrich OSM building footprints using Overture geometry and attributes."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path
from shapely.geometry import LineString, Polygon, shape
from shapely.ops import transform, unary_union

EARTH=6371008.8
LAT=15.35866
LON=44.17268
MLAT=math.pi/180.0*EARTH
MLON=MLAT*math.cos(math.radians(LAT))

def local(geometry):
    return transform(lambda x,y,z=None:((x-LON)*MLON,(y-LAT)*MLAT),shape(geometry)).buffer(0)

def load(path):
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("features",[])

def num(value):
    try:
        value=float(str(value).strip().replace("m",""))
        return value if math.isfinite(value) and 0<value<=150 else None
    except (ValueError,TypeError):
        return None

def source_names(props):
    return sorted({str(s["dataset"]) for s in props.get("sources",[]) if isinstance(s,dict) and s.get("dataset")})

def polygons(geom):
    if geom.is_empty:
        return []
    if geom.geom_type=="Polygon":
        return [geom]
    return [p for p in getattr(geom,"geoms",[]) if p.geom_type=="Polygon" and not p.is_empty]

def make_parts(feature,parent):
    try:
        geom=local(feature["geometry"])
    except Exception:
        return []
    props=feature.get("properties",{}) or {}
    out=[]
    for raw in polygons(geom):
        pieces=polygons(raw.intersection(parent))
        if not pieces:
            continue
        p=max(pieces,key=lambda x:x.area)
        if p.area<1:
            continue
        points=list(p.exterior.coords)[:-1]
        if len(points)<3:
            continue
        if len(points)>160:
            points=points[::max(1,len(points)//120)]
        out.append({
            "id":str(feature.get("id","")),
            "polygon":[{"x":round(x,3),"y":round(y,3)} for x,y in points],
            "height":num(props.get("height")) or 0.0,
            "min_height":num(props.get("min_height")) or 0.0,
            "num_floors":int(num(props.get("num_floors")) or 0),
            "min_floor":int(num(props.get("min_floor")) or 0),
            "facade_color":str(props.get("facade_color","")),
            "facade_material":str(props.get("facade_material","")),
            "roof_shape":str(props.get("roof_shape","")),
            "roof_color":str(props.get("roof_color","")),
            "roof_material":str(props.get("roof_material","")),
            "sources":source_names(props),
        })
    return out

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--map",required=True,type=Path)
    parser.add_argument("--buildings",required=True,type=Path)
    parser.add_argument("--parts",required=True,type=Path)
    parser.add_argument("--segments",required=True,type=Path)
    parser.add_argument("--report",required=True,type=Path)
    args=parser.parse_args()
    data=json.loads(args.map.read_text(encoding="utf-8"))
    overture=[]
    for feature in load(args.buildings):
        if not feature.get("geometry"):
            continue
        try:
            geom=local(feature["geometry"])
        except Exception:
            continue
        if not geom.is_empty:
            overture.append((feature,geom,feature.get("properties",{}) or {}))
    parents={}
    used_overture_ids=set()
    for part in load(args.parts):
        parent=str((part.get("properties",{}) or {}).get("building_id",""))
        if parent:
            parents.setdefault(parent,[]).append(part)

    report={"overture_buildings_downloaded":len(overture),"overture_parts_downloaded":len(load(args.parts)),"overture_segments_downloaded":len(load(args.segments)),"matched_buildings":0,"height_enriched":0,"parts_attached":0,"parts_complete":0,"unmatched_buildings":0}
    for building in data.get("buildings",[]):
        coords=[(float(p["x"]),float(p["y"])) for p in building.get("polygon",[])]
        if len(coords)<3:
            continue
        footprint=Polygon(coords).buffer(0)
        if footprint.is_empty or footprint.area<=0:
            continue
        best=None
        for feature,geom,props in overture:
            if str(feature.get("id","")) in used_overture_ids:
                continue
            if not footprint.buffer(6).intersects(geom) or geom.area<=0:
                continue
            ratio=geom.area/footprint.area
            if not 0.3<=ratio<=3.0:
                continue
            iou=footprint.intersection(geom).area/max(1e-9,footprint.union(geom).area)
            delta=footprint.centroid.distance(geom.centroid)
            if iou<0.24 and not (delta<1.5 and 0.65<ratio<1.5):
                continue
            score=iou-delta*0.004
            if best is None or score>best[0]:
                best=(score,feature,props,iou,delta,ratio)
        if best is None:
            building["verification_status"]="unverified_placeholder"
            building["height_source"]="unverified_single_storey_placeholder"
            building["height"]=3.0
            building["levels"]=1
            building["parts"]=[]
            building["parts_complete"]=False
            building["parts_coverage"]=0.0
            report["unmatched_buildings"]+=1
            continue
        _,feature,props,iou,delta,ratio=best
        feature_id=str(feature.get("id",""))
        used_overture_ids.add(feature_id)
        building["overture_match"]={"id":feature_id,"iou":round(iou,4),"centroid_distance_m":round(delta,2),"area_ratio":round(ratio,3),"sources":source_names(props)}
        report["matched_buildings"]+=1
        source=str(building.get("height_source",""))
        osm_measured=source in ("osm_height","osm_building_levels")
        height=num(props.get("height"))
        floors=num(props.get("num_floors"))
        if not osm_measured:
            if height is not None:
                building["height"]=round(height,2)
                building["levels"]=max(1,int(floors or round(height/3.0)))
                building["height_source"]="overture_height_attribute"
                report["height_enriched"]+=1
            elif floors is not None:
                building["levels"]=max(1,int(floors))
                building["height"]=building["levels"]*3.0
                building["height_source"]="overture_floor_count"
                report["height_enriched"]+=1
        dataset=[s.lower() for s in source_names(props)]
        building["verification_status"]="tagged_osm" if osm_measured else (
            "overture_remote_sensing_attribute" if (height is not None or floors is not None) and any("lidar" in s or "survey" in s for s in dataset)
            else ("overture_source_attribute_unverified" if height is not None or floors is not None else "unverified_placeholder")
        )
        for key in ("facade_color","facade_material","roof_color","roof_material","roof_shape","roof_direction","roof_orientation"):
            if props.get(key) not in (None,""):
                building["overture_"+key]=props[key]
        part_records=[]
        part_shapes=[]
        for part in parents.get(feature_id,[]):
            for record in make_parts(part,footprint):
                part_records.append(record)
                part_shapes.append(Polygon([(p["x"],p["y"]) for p in record["polygon"]]))
        if part_shapes:
            coverage=unary_union(part_shapes).intersection(footprint).area/footprint.area
            building["parts"]=part_records
            building["parts_coverage"]=round(coverage,4)
            has_vertical_data=all(record["height"]>0 or record["num_floors"]>0 for record in part_records)
            has_vertical_data=all(record["height"]>0 or record["num_floors"]>0 for record in part_records)
            building["parts_complete"]=len(part_records)>=2 and coverage>=0.65 and has_vertical_data and has_vertical_data
            report["parts_attached"]+=len(part_records)
            report["parts_complete"]+=int(building["parts_complete"])
        else:
            building["parts"]=[]
            building["parts_coverage"]=0.0
            building["parts_complete"]=False

    report["height_evidence"]=dict(Counter(str(b.get("verification_status","unknown")) for b in data.get("buildings",[])))
    data["overture_enrichment"]=report
    data["height_policy"]="Tagged OSM or spatially matched Overture attributes; all other heights explicitly unverified"
    args.map.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
