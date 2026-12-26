#!/usr/bin/env python3
"""Convert the existing Al-Sunaynah GLB/OSM pilot into GTA SA DFF/COL source meshes + IDE/IPL."""
from __future__ import annotations
import argparse, json
from pathlib import Path
from typing import Any
import numpy as np
import trimesh
from pyproj import Transformer
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient
from shapely.ops import triangulate

ORIGIN_E, ORIGIN_N = 411100.0, 1698070.0
BUILDING_ID_BASE, ROAD_ID, TERRAIN_ID = 60000, 60300, 60400
TRANSFORM = Transformer.from_crs("EPSG:4326", "EPSG:32638", always_xy=True)


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def ground_height(e: float, n: float, controls: list[tuple[float,float,float]], base: float) -> float:
    points = np.asarray(controls, dtype=float)
    distances = np.hypot(points[:,0]-e, points[:,1]-n)
    if distances.min() < 0.01:
        return float(points[distances.argmin(),2] - base)
    idx = np.argsort(distances)[:4]
    weights = 1.0 / np.maximum(distances[idx], 0.01) ** 2
    return float(np.sum(points[idx,2] * weights) / np.sum(weights) - base)


def palette_for(mesh: trimesh.Trimesh) -> tuple[list[list[int]], list[int]]:
    raw = np.asarray(mesh.visual.face_colors, dtype=np.uint8)
    if raw.ndim != 2 or raw.shape[0] != len(mesh.faces):
        raw = np.tile(np.array([[190, 180, 160, 255]], dtype=np.uint8), (len(mesh.faces), 1))
    colors: list[list[int]] = []
    lookup: dict[tuple[int,int,int,int],int] = {}
    face_materials: list[int] = []
    for rgba in raw:
        key = tuple(int(v) for v in rgba[:4])
        if key not in lookup:
            lookup[key] = len(colors)
            colors.append(list(key))
        face_materials.append(lookup[key])
    return colors, face_materials


def mesh_payload(mesh: trimesh.Trimesh, center_e_local: float, center_n_local: float, ground_z: float) -> dict[str, Any]:
    # The source GLB uses East/Up/North. GTA SA / Blender use East/North/Up.
    v = np.asarray(mesh.vertices, dtype=float)
    converted = np.column_stack((v[:,0]-center_e_local, v[:,2]-center_n_local, v[:,1]-ground_z))
    colors, face_materials = palette_for(mesh)
    return {
        "vertices": np.round(converted, 5).tolist(),
        "faces": np.asarray(mesh.faces, dtype=np.int64).tolist(),
        "materials_rgba": colors,
        "face_materials": face_materials,
    }


def building_collision(poly: Polygon, center_e: float, center_n: float, height: float) -> tuple[list, list]:
    ring = list(poly.exterior.coords)[:-1]
    count = len(ring)
    verts = [[float(x-center_e), float(y-center_n), 0.0] for x,y in ring]
    verts.extend([[float(x-center_e), float(y-center_n), float(height)] for x,y in ring])
    faces: list[list[int]] = []
    for i in range(count):
        j=(i+1)%count
        faces.extend(([i,j,count+j],[i,count+j,count+i]))
    index={(round(float(x),7),round(float(y),7)):i for i,(x,y) in enumerate(ring)}
    for tri in triangulate(poly):
        if not poly.covers(tri.representative_point()):
            continue
        coords=list(tri.exterior.coords)[:3]
        try: ids=[index[(round(float(x),7),round(float(y),7))] for x,y in coords]
        except KeyError: continue
        faces.append([count+ids[0],count+ids[1],count+ids[2]])
        faces.append([ids[2],ids[1],ids[0]])
    return verts,faces


def write_model(out_dir: Path, model: dict[str,Any], ide: list[str], ipl: list[str]) -> None:
    name=model["model_name"]
    (out_dir/"models").mkdir(parents=True,exist_ok=True)
    (out_dir/"models"/f"{name}.json").write_text(json.dumps(model,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
    ide.append(f"{model['model_id']}, {name}, generic, {model['draw_distance']:.1f}, 0")
    x,y,z=model["position_xyz"]
    ipl.append(f"{model['model_id']}, {name}, 0, {x:.4f}, {y:.4f}, {z:.4f}, 0.000000, 0.000000, 0.000000, 1.000000, -1")


def main() -> None:
    ap=argparse.ArgumentParser()
    ap.add_argument("--data",type=Path,required=True,help="3D build output containing GLB + OSM files + control points")
    ap.add_argument("--out",type=Path,required=True)
    args=ap.parse_args(); args.out.mkdir(parents=True,exist_ok=True)
    glb=args.data/"models"/"sunaynah_scene_approx.glb"
    manifest=read_json(args.data/"models"/"building_manifest.json")
    buildings=read_json(args.data/"buildings.geojson")["features"]
    controls_doc=read_json(args.data/"survey_control_points.geojson")
    controls=[]
    for f in controls_doc["features"]:
        p=f["properties"]
        controls.append((float(p["easting_m"]),float(p["northing_m"]),float(p["elevation_published_m"])))
    base=float(manifest["base_elevation_reference_m"])
    osm_by_ref={f["properties"]["osm_ref"]:f for f in buildings}

    scene=trimesh.load(glb,force="scene",process=False)
    geometries={}
    for node in scene.graph.nodes_geometry:
        matrix, geom_name=scene.graph[node]
        mesh=scene.geometry[geom_name].copy()
        if not np.allclose(matrix,np.eye(4)):
            mesh.apply_transform(matrix)
        geometries[str(geom_name)]=mesh

    ide=["objs"]; ipl=["inst"]; ids=set(); names=set(); entries=[]
    source_buildings=sorted(manifest["buildings"],key=lambda b:b["osm_ref"])
    built=0
    for item in source_buildings:
        osm_ref=item["osm_ref"]
        feature=osm_by_ref.get(osm_ref)
        if feature is None: raise RuntimeError(f"OSM feature missing for manifest record {osm_ref}")
        node="building_"+osm_ref.replace("/","_")
        mesh=geometries.get(node)
        if mesh is None: raise RuntimeError(f"GLB geometry missing for {node}")
        ring=[TRANSFORM.transform(float(lon),float(lat)) for lon,lat in feature["geometry"]["coordinates"][0]]
        poly=orient(Polygon(ring),sign=1.0)
        if not poly.is_valid: poly=poly.buffer(0)
        if poly.is_empty: raise RuntimeError(f"Invalid/empty footprint for {osm_ref}")
        c=poly.centroid; ce,cn=float(c.x),float(c.y)
        center_e_local,center_n_local=ce-ORIGIN_E,cn-ORIGIN_N
        ground=ground_height(ce,cn,controls,base)
        height=float(item["estimated_height_m"])+0.72
        cv,cf=building_collision(poly,ce,cn,height)
        built+=1; model_id=BUILDING_ID_BASE+built-1; model_name=f"snyb{built:04d}"
        model={
          "schema":"kafianet.sunaynah.gtasa-model-source.v1","model_id":model_id,"model_name":model_name,"kind":"building",
          "position_xyz":[center_e_local,center_n_local,ground],"draw_distance":300.0,
          "visual":mesh_payload(mesh,center_e_local,center_n_local,ground),
          "collision":{"vertices":cv,"faces":cf},
          "source":{"osm_ref":osm_ref,"osm_url":item.get("osm_url"),"footprint_area_m2":item.get("footprint_area_m2"),
                    "estimated_floors":item.get("estimated_floors"),"estimated_height_m":item.get("estimated_height_m"),
                    "height_tagged_m":item.get("mapped_height_m"),"levels_tagged":item.get("mapped_levels"),
                    "facade_evidence":item.get("facade_evidence"),
                    "accuracy":"OSM footprint mapped; height and facade estimated; not photo-verified"}}
        if model_id in ids or model_name in names: raise RuntimeError(f"Duplicate model ID/name: {model_id}/{model_name}")
        ids.add(model_id); names.add(model_name); write_model(args.out,model,ide,ipl)
        entries.append({k:model[k] for k in ("model_id","model_name","kind","position_xyz","draw_distance","source")})

    # One road network render/collision mesh and one survey-interpolated ground mesh.
    for model_name, node, model_id, kind, draw in (
        ("snyroad","roads_sidewalks",ROAD_ID,"road",850.0),
        ("snyterr","survey_interpolated_ground",TERRAIN_ID,"terrain",1100.0),
    ):
        mesh=geometries.get(node)
        if mesh is None: raise RuntimeError(f"GLB geometry missing: {node}")
        v=np.asarray(mesh.vertices,dtype=float)
        ce_local=float((v[:,0].min()+v[:,0].max())/2)
        cn_local=float((v[:,2].min()+v[:,2].max())/2)
        ce,cn=ce_local+ORIGIN_E,cn_local+ORIGIN_N
        ground=ground_height(ce,cn,controls,base)
        payload=mesh_payload(mesh,ce_local,cn_local,ground)
        model={"schema":"kafianet.sunaynah.gtasa-model-source.v1","model_id":model_id,"model_name":model_name,"kind":kind,
               "position_xyz":[ce_local,cn_local,ground],"draw_distance":draw,"visual":payload,
               "collision":{"vertices":payload["vertices"],"faces":payload["faces"]},
               "source":{"source":"OSM mapped centre-lines; inferred widths" if kind=="road" else "survey-control interpolated terrain; vertical datum unspecified",
                         "accuracy":"approximate prototype; not yet validated in Android engine"}}
        if model_id in ids or model_name in names: raise RuntimeError(f"Duplicate model ID/name: {model_id}/{model_name}")
        ids.add(model_id); names.add(model_name); write_model(args.out,model,ide,ipl)
        entries.append({k:model[k] for k in ("model_id","model_name","kind","position_xyz","draw_distance","source")})

    ide.append("end"); ipl.append("end")
    (args.out/"sunaynah.ide").write_text("\n".join(ide)+"\n",encoding="ascii")
    (args.out/"sunaynah.ipl").write_text("\n".join(ipl)+"\n",encoding="ascii")
    (args.out/"sunaynah_gta.dat.fragment.txt").write_text(
      "# Append only after backing up and checking the installed game's gta.dat.\n"
      "IDE DATA\\MAPS\\SUNAYNAH\\SUNAYNAH.IDE\nIPL DATA\\MAPS\\SUNAYNAH\\SUNAYNAH.IPL\n",encoding="ascii")
    result={"format":"RenderWare DFF/COL source meshes + GTA SA text IDE/IPL","coordinate_system":{"projection":"EPSG:32638","axes":"X=east, Y=north, Z=up","origin_easting_m":ORIGIN_E,"origin_northing_m":ORIGIN_N,
      "vertical_reference":"relative to mean published UNOPS/PWP control elevation; vertical datum unspecified"},
      "ids":{"building_start":BUILDING_ID_BASE,"road_id":ROAD_ID,"terrain_id":TERRAIN_ID,"collision_with_stock_IDs_checked":False},
      "totals":{"buildings":built,"roads":1,"terrain":1,"models":len(entries)},
      "accuracy":"Mapped OSM footprints and roads. Building heights/facades are estimated. Road widths are inferred. Ground mesh interpolates published survey control points with unspecified vertical datum.",
      "runtime_status":"DFF/COL serialization and Android engine compatibility require validation; IDE/IPL fragment is not installed automatically and stock model ID collisions have not been checked.","models":entries}
    (args.out/"model_manifest.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"totals":result["totals"],"unique_ids":len(ids)==len(entries),"source_jsons":len(list((args.out/"models").glob("*.json")))},ensure_ascii=False))


if __name__=="__main__": main()
