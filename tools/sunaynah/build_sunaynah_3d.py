#!/usr/bin/env python3
"""Build a measured-footprint / estimated-facade 3D pilot for Al-Sunaynah."""
from __future__ import annotations
import argparse, json, math, random
from pathlib import Path
from collections import Counter
import numpy as np
import trimesh
from pyproj import Transformer
from shapely.geometry import Polygon, Point, LineString
from shapely.geometry.polygon import orient
from shapely.ops import triangulate

COLORS = {
 "sand":(204,190,162,255),"warm":(220,207,180,255),"grey":(177,174,162,255),
 "light":(226,218,198,255),"stone":(139,130,111,255),"stone2":(163,151,128,255),
 "roof":(157,153,141,255),"glass":(45,61,67,255),"shadow":(30,35,37,255),
 "frame":(203,196,177,255),"metal":(69,72,72,255),"shutter":(108,110,105,255),
 "rail":(90,92,88,255),"tank":(38,46,48,255),"asphalt":(73,76,75,255),
 "sidewalk":(159,151,136,255),"curb":(185,176,159,255),"terrain":(149,132,105,255)
}
ORIGIN_X, ORIGIN_Z, BASE = 411100.0, 1698070.0, 2281.0
TRANSFORM = None

class Mesh:
 def __init__(self): self.v=[]; self.f=[]; self.c=[]
 def tri(self,a,b,c,mat):
  i=len(self.v); self.v.extend([self.local(a),self.local(b),self.local(c)])
  self.f.append([i,i+1,i+2]); self.c.append(COLORS[mat])
 def local(self,p): return [float(p[0])-ORIGIN_X,float(p[1]),float(p[2])-ORIGIN_Z]
 def quad(self,a,b,c,d,mat): self.tri(a,b,c,mat); self.tri(a,c,d,mat)
 def cap(self,pts,y,mat):
  poly=Polygon([(p[0],p[1]) for p in pts])
  for t in triangulate(poly):
   if not poly.covers(t.representative_point()): continue
   q=list(t.exterior.coords)[:3]
   self.tri((q[0][0],y,q[0][1]),(q[1][0],y,q[1][1]),(q[2][0],y,q[2][1]),mat)
 def make(self):
  if not self.f: return None
  m=trimesh.Trimesh(vertices=np.asarray(self.v),faces=np.asarray(self.f),process=False)
  m.visual.face_colors=np.asarray(self.c,dtype=np.uint8)
  return m

def interp(x,z,controls):
 a=np.asarray(controls,dtype=float); d=np.hypot(a[:,0]-x,a[:,1]-z)
 if d.min()<.01: return float(a[d.argmin(),2])
 ix=np.argsort(d)[:4]; w=1/np.maximum(d[ix],.01)**2
 return float(np.sum(a[ix,2]*w)/np.sum(w))

def nearest(pt, lines):
 p=Point(pt); best=(1e12,None)
 for line,props in lines:
  d=p.distance(line)
  if d<best[0]: best=(d,props)
 return best

def project(lonlat): return TRANSFORM.transform(lonlat[0],lonlat[1])

def wall(m,a,b,y0a,y0b,y1a,y1b,mat):
 m.quad((a[0],y0a,a[1]),(a[0],y1a,a[1]),(b[0],y1b,b[1]),(b[0],y0b,b[1]),mat)

def rect(m,a,b,n,s0,s1,y0,y1,off,mat):
 p0=(a[0]+(b[0]-a[0])*s0+n[0]*off,y0,a[1]+(b[1]-a[1])*s0+n[1]*off)
 p1=(a[0]+(b[0]-a[0])*s1+n[0]*off,y0,a[1]+(b[1]-a[1])*s1+n[1]*off)
 m.quad(p0,p1,(p1[0],y1,p1[2]),(p0[0],y1,p0[2]),mat)

def window(m,a,b,n,s0,s1,y0,y1):
 rect(m,a,b,n,s0,s1,y0,y1,.10,"glass")
 w=s1-s0; h=y1-y0; f=min(.09,w*.13,h*.12)
 rect(m,a,b,n,s0,s0+f,y0,y1,.12,"frame")
 rect(m,a,b,n,s1-f,s1,y0,y1,.12,"frame")
 rect(m,a,b,n,s0+f,s1-f,y0,y0+f,.12,"frame")
 rect(m,a,b,n,s0+f,s1-f,y1-f,y1,.12,"frame")
 rect(m,a,b,n,s0+w*.48,s0+w*.52,y0+f,y1-f,.14,"metal")
 rect(m,a,b,n,s0+f,s1-f,y0+h*.52,y0+h*.56,.14,"metal")

def box_oriented(m,center,t,n,half,depth,y0,y1,mat):
 c=np.asarray(center); t=np.asarray(t); n=np.asarray(n)
 p=[c-t*half-n*depth/2,c+t*half-n*depth/2,c+t*half+n*depth/2,c-t*half+n*depth/2]
 lo=[(q[0],y0,q[1]) for q in p]; hi=[(q[0],y1,q[1]) for q in p]
 for i in range(4): m.quad(lo[i],lo[(i+1)%4],hi[(i+1)%4],hi[i],mat)
 m.quad(*hi,mat)

def tank(m,x,z,y,r=.47,h=1.05):
 lo=[]; hi=[]
 for i in range(12):
  a=2*math.pi*i/12
  lo.append((x+r*math.cos(a),y,z+r*math.sin(a)))
  hi.append((x+r*math.cos(a),y+h,z+r*math.sin(a)))
 for i in range(12): m.quad(lo[i],lo[(i+1)%12],hi[(i+1)%12],hi[i],"tank")
 m.cap([(p[0],p[2]) for p in hi],y+h,"tank")

def build_building(feat,roads,controls):
 p=feat["properties"]; ref=p["osm_ref"]; osm=int(p["osm_id"])
 raw=[project((x,y)) for x,y in feat["geometry"]["coordinates"][0]]
 poly=orient(Polygon(raw),sign=1.0)
 if not poly.is_valid: poly=poly.buffer(0)
 if poly.is_empty or poly.area<8: return None
 pts=list(poly.exterior.coords)[:-1]; c=poly.centroid; x,z=c.x,c.y
 area=float(poly.area); rd,rp=nearest((x,z),roads)
 primary=bool(rp and rp.get("highway")=="primary")
 floors=1 if area<48 else (3 if area>=335 or (primary and rd<24 and area>=125) else 2)
 ground=interp(x,z,controls)-BASE
 ground_h=3.25; upper=2.90; height=ground_h+(floors-1)*upper; parapet=.72
 rng=random.Random(osm); wallmat=["sand","warm","grey","light"][osm%4]
 plinth="stone" if osm%3 else "stone2"
 main=primary and rd<42
 shop=main and area>95 and osm%5 in (0,1,2)
 balcony=floors>1 and (main or osm%7==0) and osm%3!=0
 edges=[]
 for i,a in enumerate(pts):
  b=pts[(i+1)%len(pts)]
  d,r=nearest(((a[0]+b[0])/2,(a[1]+b[1])/2),roads)
  edges.append((d,i))
 front=min(edges)[1]; m=Mesh()
 for i,a in enumerate(pts):
  b=pts[(i+1)%len(pts)]; dx=b[0]-a[0]; dz=b[1]-a[1]; L=math.hypot(dx,dz)
  if L<.8: continue
  tx,tz=dx/L,dz/L; nx,nz=tz,-tx; isfront=i==front
  ya=interp(a[0],a[1],controls)-BASE; yb=interp(b[0],b[1],controls)-BASE
  wall(m,a,b,ya,yb,ya+.62,yb+.62,plinth)
  wall(m,a,b,ya+.62,yb+.62,ya+height,yb+height,wallmat)
  rect(m,a,b,(nx,nz),0,1,ground+.60,ground+.68,.045,"frame")
  if isfront and shop and L>5:
   bay=min(2.45,L*.34); s0=max(.08,.5-bay/(2*L)); s1=min(.92,.5+bay/(2*L))
   rect(m,a,b,(nx,nz),s0,s1,ground+.12,ground+2.55,.09,"shutter")
   for k in range(1,9):
    yy=ground+.12+k*(2.43/9)
    rect(m,a,b,(nx,nz),s0,s1,yy,yy+.025,.12,"metal")
  else:
   nw=max(1,min(3,int(L//4.3)))
   if isfront:
    dc=.28 if L>5 else .5; dw=min(.98,L*.22)
    rect(m,a,b,(nx,nz),dc-dw/(2*L),dc+dw/(2*L),ground+.08,ground+2.35,.09,"shadow")
    for k in range(1,nw+1):
     s=k/(nw+1)
     if abs(s-dc)<dw/L*.75: continue
     w=min(1.05,L*.20); window(m,a,b,(nx,nz),s-w/(2*L),s+w/(2*L),ground+.95,ground+2.2)
   else:
    for k in range(1,nw+1):
     s=k/(nw+1); w=min(1.05,L*.22)
     window(m,a,b,(nx,nz),s-w/(2*L),s+w/(2*L),ground+.95,ground+2.2)
  for fl in range(1,floors):
   fb=ground+ground_h+(fl-1)*upper; nw=max(1,min(3,int(L//3.8)))
   for k in range(1,nw+1):
    s=k/(nw+1); w=min(1.1,L*.24)
    window(m,a,b,(nx,nz),s-w/(2*L),s+w/(2*L),fb+.83,fb+2.15)
  if isfront and balcony and L>4.5:
   mid=((a[0]+b[0])/2,(a[1]+b[1])/2); y=ground+ground_h+.66; half=min(1.15,L*.18)
   box_oriented(m,mid,(tx,tz),(nx,nz),half,.82,y-.13,y,"rail")
   for s in (-.88,0,.88):
    cc=(mid[0]+tx*s,mid[1]+tz*s)
    box_oriented(m,cc,(tx,tz),(nx,nz),.035,.055,y,y+.95,"rail")
   box_oriented(m,mid,(tx,tz),(nx,nz),min(1.18,L*.18),.055,y+.88,y+.96,"rail")
 for i,a in enumerate(pts):
  b=pts[(i+1)%len(pts)]; wall(m,a,b,ground+height,ground+height,ground+height+parapet,ground+height+parapet,"roof")
 m.cap(pts,ground+height,"roof")
 if osm%6==0 and (poly.bounds[2]-poly.bounds[0])>3.2 and (poly.bounds[3]-poly.bounds[1])>3.2:
  minx,minz,maxx,maxz=poly.bounds; bw=min(2.2,(maxx-minx)*.34); bd=min(2.2,(maxz-minz)*.34)
  x0=c.x-bw/2; x1=c.x+bw/2; z0=c.y-bd/2; z1=c.y+bd/2; y0=ground+height; y1=y0+1
  q=[(x0,z0),(x1,z0),(x1,z1),(x0,z1)]
  for j,a in enumerate(q): wall(m,a,q[(j+1)%4],y0,y0,y1,y1,wallmat)
  m.cap(q,y1,"roof")
 if osm%3!=1:
  tx=x+(rng.random()-.5)*min(2.2,max(.5,poly.bounds[2]-poly.bounds[0])*.4)
  tz=z+(rng.random()-.5)*min(2.2,max(.5,poly.bounds[3]-poly.bounds[1])*.4)
  tank(m,tx,tz,ground+height+parapet,.42+rng.random()*.1,.95+rng.random()*.25)
 mesh=m.make()
 return mesh,{
  "osm_ref":ref,"osm_url":p.get("osm_url"),"footprint_area_m2":round(area,2),
  "estimated_floors":floors,"estimated_height_m":round(height,2),"estimated_height_source":"local ESMP describes most dwellings as two floors; small/large/frontage variants are inferred",
  "facade_model":"contemporary Sana'a plaster/concrete, stone-look plinth, rectangular grilled windows, occasional shutter/balcony and rooftop tank",
  "facade_evidence":"regional style guided by UNOPS target-area photographs; no per-building photo match",
  "frontage_on_primary_road":main,"shopfront_estimated":shop,"balcony_estimated":balcony,
  "mapped_height_m":p.get("height_m"),"mapped_levels":p.get("building_levels"),
  "accuracy":"OSM footprint mapped; height and facade estimated; not photo-verified"
 }

def make_roads(features,controls):
 m=Mesh(); records=[]
 for f in features:
  p=f["properties"]; q=[project((x,y)) for x,y in f["geometry"]["coordinates"]]
  kind=p.get("highway","residential")
  try: width=float(str(p.get("road_width_tag")).replace("m","").strip()) if p.get("road_width_tag") else (20 if kind=="primary" else 4.5)
  except ValueError: width=20 if kind=="primary" else 4.5
  sidewalk=1.4 if kind=="primary" else .65
  for a,b in zip(q,q[1:]):
   dx=b[0]-a[0]; dz=b[1]-a[1]; L=math.hypot(dx,dz)
   if L<.3: continue
   nx,nz=-dz/L,dx/L; ya=interp(a[0],a[1],controls)-BASE+.12; yb=interp(b[0],b[1],controls)-BASE+.12
   p1=(a[0]+nx*width/2,ya,a[1]+nz*width/2); p2=(b[0]+nx*width/2,yb,b[1]+nz*width/2)
   p3=(b[0]-nx*width/2,yb,b[1]-nz*width/2); p4=(a[0]-nx*width/2,ya,a[1]-nz*width/2)
   m.quad(p1,p2,p3,p4,"asphalt")
   for side in (-1,1):
    o=side*width/2; c1=(a[0]+nx*o,ya-.02,a[1]+nz*o); c2=(b[0]+nx*o,yb-.02,b[1]+nz*o)
    d1=(a[0]+nx*(o+side*sidewalk),ya-.02,a[1]+nz*(o+side*sidewalk))
    d2=(b[0]+nx*(o+side*sidewalk),yb-.02,b[1]+nz*(o+side*sidewalk))
    m.quad(c1,c2,d2,d1,"sidewalk")
    m.quad(c1,c2,(c2[0],c2[1]+.12,c2[2]),(c1[0],c1[1]+.12,c1[2]),"curb")
  records.append({"osm_ref":p.get("osm_ref"),"name":p.get("road_name"),"type":kind,"width_m_estimated":width,"width_is_tagged":bool(p.get("road_width_tag"))})
 return m.make(),records

def terrain(bounds,controls):
 south,west,north,east=bounds
 a=project((west,south)); b=project((east,north))
 xs=np.linspace(min(a[0],b[0]),max(a[0],b[0]),56); zs=np.linspace(min(a[1],b[1]),max(a[1],b[1]),56)
 m=Mesh(); grid=[]
 for z in zs: grid.append([(x,interp(x,z,controls)-BASE,z) for x in xs])
 for j in range(55):
  for i in range(55): m.quad(grid[j][i],grid[j][i+1],grid[j+1][i+1],grid[j+1][i],"terrain")
 return m.make()

def main():
 ap=argparse.ArgumentParser()
 ap.add_argument("--data",type=Path,required=True)
 ap.add_argument("--area-config",type=Path,required=True)
 ap.add_argument("--out",type=Path,required=True)
 args=ap.parse_args(); args.out.mkdir(parents=True,exist_ok=True)
 global TRANSFORM,BASE,ORIGIN_X,ORIGIN_Z
 TRANSFORM=Transformer.from_crs("EPSG:4326","EPSG:32638",always_xy=True)
 area=json.loads(args.area_config.read_text(encoding="utf-8"))
 b=area["reconstruction_zone"]["bbox_wgs84"]
 bounds=[float(b["south"]),float(b["west"]),float(b["north"]),float(b["east"])]
 buildings=json.loads((args.data/"buildings.geojson").read_text(encoding="utf-8"))["features"]
 roaddata=json.loads((args.data/"roads.geojson").read_text(encoding="utf-8"))["features"]
 controls_data=json.loads((args.data/"survey_control_points.geojson").read_text(encoding="utf-8"))
 controls=[]
 for f in controls_data["features"]:
  lon,lat=f["geometry"]["coordinates"]; x,z=project((lon,lat))
  controls.append((x,z,float(f["properties"]["elevation_published_m"])))
 BASE=float(np.mean([v[2] for v in controls])); ORIGIN_X,ORIGIN_Z=411100.,1698070.
 lines=[]
 for f in roaddata:
  coords=[project((x,y)) for x,y in f["geometry"]["coordinates"]]
  lines.append((LineString(coords),f["properties"]))
 scene=trimesh.Scene(); entries=[]; floors=Counter()
 for f in buildings:
  result=build_building(f,lines,controls)
  if not result: continue
  mesh,info=result; name="building_"+info["osm_ref"].replace("/","_")
  scene.add_geometry(mesh,geom_name=name,node_name=name); entries.append(info); floors[info["estimated_floors"]]+=1
 rm,roadinfo=make_roads(roaddata,controls); tm=terrain(bounds,controls)
 if rm: scene.add_geometry(rm,geom_name="roads_sidewalks",node_name="roads_sidewalks")
 if tm: scene.add_geometry(tm,geom_name="survey_interpolated_ground",node_name="survey_interpolated_ground")
 (args.out/"sunaynah_scene_approx.glb").write_bytes(scene.export(file_type="glb"))
 manifest={
  "scene":"Al-Sunaynah / Al-Fateh Mosque pilot zone",
  "origin_utm":{"crs":"EPSG:32638","easting_m":ORIGIN_X,"northing_m":ORIGIN_Z},
  "axes":{"x":"east metres relative to origin","y":"height metres relative to mean survey elevation","z":"north metres relative to origin"},
  "bounds_wgs84":bounds,"base_elevation_reference_m":BASE,
  "vertical_datum":"not specified by source; only relative control-point interpolation used",
  "building_count":len(entries),"estimated_floor_distribution":dict(floors),
  "quality":"footprints from OSM; floors/heights/facade features and road widths are estimated; not a photo-verified digital twin",
  "sources":["OSM contributors (ODbL)","UNOPS/PWP YIUSEP-II ESMP No.1, 12 March 2023, SP 01-4-13411, Table 3 and Figure 4"],
  "buildings":entries,"roads":roadinfo
 }
 (args.out/"building_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 report={"buildings":len(entries),"roads":len(roadinfo),"estimated_floors":dict(floors),"height_tagged_buildings":sum(1 for f in buildings if f["properties"].get("height_m")),"facade_status":"estimated from target-area photographs and local context; no per-building photo survey","mesh_format":"glTF 2.0 binary (.glb)","limitations":["not photo-verified","not yet RenderWare DFF/IDE/IPL","only the pilot map zone, not all Al-Sunaynah"]}
 (args.out/"quality_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__": main()

