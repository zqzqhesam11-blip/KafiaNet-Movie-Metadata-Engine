#!/usr/bin/env python3
"""Pack mapped Al-Sunaynah meshes into a few spatial GTA SA model chunks."""
from __future__ import annotations
import argparse
import json
import re
from collections import Counter
from pathlib import Path
import numpy as np


def define(path: Path, name: str) -> int:
    m = re.search(rf"^\s*#define\s+{re.escape(name)}\s+(\d+)\b",
                  path.read_text(errors="replace"), re.M)
    if not m:
        raise RuntimeError(f"Missing engine define {name}: {path}")
    return int(m.group(1))


def read_inputs(audit_path: Path, engine: Path):
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    if audit.get("report_type") != "gta_sa_android_2_10_apk_and_obb_verified_static_audit":
        raise RuntimeError("Expected the verified GTA SA Android 2.10 OBB audit")
    if audit.get("source_apk", {}).get("version_name") != "2.10":
        raise RuntimeError("Audit APK version is not 2.10")
    obbs = audit.get("expansion_files", {}).get("archives", [])
    if not audit.get("expansion_files", {}).get("source_payload_verified_against_apk") or \
       len(obbs) != 2 or not all(x.get("byte_for_byte_match") for x in obbs):
        raise RuntimeError("Both OBB payloads must match the APK's embedded OBB assets")

    mh = engine / "src/Code/ModelInfo/ModelInfo.h"
    sh = engine / "src/Code/Renderer/Streaming.h"
    ids = engine / "src/Code/Core/ModelIds.h"
    for p in (mh, sh, ids):
        if not p.is_file():
            raise RuntimeError(f"Pinned engine source missing: {p}")
    limit = min(define(mh, "NUM_MODEL_INFOS"), define(sh, "RESOURCE_ID_TXD"))
    model_ids = set(map(int, re.findall(
        r"^\s*#define\s+(?:MODEL|MODELID)_[A-Z0-9_]+\s+(\d+)\b",
        ids.read_text(errors="replace"), re.M)))
    model_ids.update(map(int, re.findall(
        r"^\s*#define\s+MODELID_[A-Z0-9_]+\s+(\d+)\b",
        mh.read_text(errors="replace"), re.M)))
    if not model_ids or max(model_ids) >= limit:
        raise RuntimeError("Pinned stock model IDs are invalid")
    slots = audit["engine"]
    if define(mh, "NUM_ATOMIC_MODEL_INFOS") != int(slots["regular_atomic_store_capacity"]):
        raise RuntimeError("Atomic-model capacity differs from the verified game audit")
    if define(mh, "NUM_DAMAGE_ATOMIC_MODEL_INFOS") != int(slots["damage_atomic_store_capacity"]):
        raise RuntimeError("Damageable atomic-model capacity differs from the verified audit")
    if limit != int(slots["model_id_limit_exclusive"]):
        raise RuntimeError("Model-info limit differs from the verified game audit")
    available = (int(slots["regular_atomic_store_capacity"])
                 - int(slots["internal_atomic_reserve"])
                 - int(audit["stock_data_audit"]["regular_objs_count"]))
    if available < 1:
        raise RuntimeError(f"No free regular atomic models: {available}")
    return audit, {"limit": limit, "used": model_ids, "stock_max": max(model_ids),
                   "atomic_capacity": int(slots["regular_atomic_store_capacity"]),
                   "damage_capacity": int(slots["damage_atomic_store_capacity"]),
                   "available": available,
                   "img_slots": int(slots["img_file_slots"]),
                   "internal_reserve": int(slots["internal_atomic_reserve"]),
                   "stock_regular": int(audit["stock_data_audit"]["regular_objs_count"])}


def inspect_model(model: dict, path: Path):
    pos = np.asarray(model["position_xyz"], dtype=np.float64)
    vis, col = model["visual"], model["collision"]
    vv = np.asarray(vis["vertices"], dtype=np.float64)
    vf = np.asarray(vis["faces"], dtype=np.int64)
    cv = np.asarray(col["vertices"], dtype=np.float64)
    cf = np.asarray(col["faces"], dtype=np.int64)
    for label, v, f in (("visual", vv, vf), ("collision", cv, cf)):
        if v.ndim != 2 or v.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3 or not len(f):
            raise RuntimeError(f"{path.name}: invalid {label} triangle mesh")
        if f.min() < 0 or f.max() >= len(v) or not np.isfinite(v).all():
            raise RuntimeError(f"{path.name}: invalid {label} indices/coordinates")
    if not np.isfinite(pos).all():
        raise RuntimeError(f"{path.name}: non-finite model position")
    gv, gc = vv + pos, cv + pos
    lo = np.minimum(gv.min(axis=0), gc.min(axis=0))
    hi = np.maximum(gv.max(axis=0), gc.max(axis=0))
    return {"model": model, "center": (lo[:2] + hi[:2]) / 2.0, "lo": lo, "hi": hi,
            "vv": len(vv), "vf": len(vf), "cv": len(cv), "cf": len(cf)}


def choose_grid(records, max_models, vertex_limit, face_limit, col_limit, step):
    centers = np.asarray([r["center"] for r in records])
    low = centers.min(axis=0)
    best = None
    for size in range(200, 251, 2):
        oxs = np.arange(low[0] - size, low[0] + size + 0.1, step)
        oys = np.arange(low[1] - size, low[1] + size + 0.1, step)
        for ox in oxs:
            gx = np.floor((centers[:, 0] - ox) / size).astype(int)
            for oy in oys:
                gy = np.floor((centers[:, 1] - oy) / size).astype(int)
                groups = {}
                for i, key in enumerate(zip(gx.tolist(), gy.tolist())):
                    groups.setdefault(key, []).append(i)
                if len(groups) > max_models:
                    continue
                stats, valid = [], True
                totals = [0, 0, 0, 0]
                max_half = 0.0
                for key, indexes in groups.items():
                    members = [records[i] for i in indexes]
                    counts = [sum(m[k] for m in members)
                              for k in ("vv", "vf", "cv", "cf")]
                    lo = np.min([m["lo"] for m in members], axis=0)
                    hi = np.max([m["hi"] for m in members], axis=0)
                    half = float(np.max((hi - lo) / 2.0))
                    max_half = max(max_half, half)
                    totals = [max(x, y) for x, y in zip(totals, counts)]
                    if (counts[0] > vertex_limit or counts[2] > vertex_limit
                        or counts[1] > face_limit or counts[3] > face_limit
                        or half > col_limit):
                        valid = False
                        break
                    stats.append({"grid": [int(key[0]), int(key[1])],
                                  "components": len(members), "visual_vertices": counts[0],
                                  "visual_faces": counts[1], "collision_vertices": counts[2],
                                  "collision_faces": counts[3], "max_half_span_m": round(half, 5)})
                if not valid:
                    continue
                score = (len(groups), totals[0], totals[1], round(max_half, 4), size, ox, oy)
                if best is None or score < best["score"]:
                    best = {"score": score, "size": size, "origin": [float(ox), float(oy)],
                            "groups": groups, "stats": stats, "maxima": totals,
                            "max_half": max_half}
    if best is None:
        raise RuntimeError(f"No spatial grid fits {max_models} models and the mesh/COL3 limits")
    return best


def merge_group(members: list[dict], name: str, model_id: int, key, cell_size: float):
    v_all, f_all, c_all, cf_all = [], [], [], []
    all_v, all_c = [], []
    palette, palette_lookup, materials = [], {}, []
    components, building_refs = [], []
    kinds = Counter()
    for model in members:
        pos = np.asarray(model["position_xyz"], dtype=float)
        visual, collision = model["visual"], model["collision"]
        v = np.asarray(visual["vertices"], dtype=float) + pos
        f = np.asarray(visual["faces"], dtype=np.int64)
        c = np.asarray(collision["vertices"], dtype=float) + pos
        cf = np.asarray(collision["faces"], dtype=np.int64)
        v_all.append(v); f_all.append(f + sum(len(x) for x in v_all[:-1]))
        c_all.append(c); cf_all.append(cf + sum(len(x) for x in c_all[:-1]))
        all_v.append(v); all_c.append(c)

        src_palette = visual.get("materials_rgba") or [[190, 180, 160, 255]]
        src_materials = visual.get("face_materials") or [0] * len(f)
        if len(src_materials) != len(f):
            raise RuntimeError(f"{model['model_name']}: material count mismatch")
        remap = []
        for rgba in src_palette:
            rgba = tuple(int(x) for x in rgba[:4])
            if len(rgba) != 4:
                raise RuntimeError(f"{model['model_name']}: invalid RGBA palette entry")
            if rgba not in palette_lookup:
                palette_lookup[rgba] = len(palette)
                palette.append(list(rgba))
            remap.append(palette_lookup[rgba])
        for idx in src_materials:
            idx = int(idx)
            if idx < 0 or idx >= len(remap):
                raise RuntimeError(f"{model['model_name']}: invalid material index {idx}")
            materials.append(remap[idx])

        kind = str(model.get("kind", "unknown"))
        kinds[kind] += 1
        source = model.get("source", {})
        component = {"model_name": model["model_name"], "kind": kind}
        if source:
            component["source"] = source
        components.append(component)
        if kind == "building" and source.get("osm_ref"):
            building_refs.append(source["osm_ref"])

    global_v, global_c = np.concatenate(all_v), np.concatenate(all_c)
    bounds = np.vstack((global_v, global_c))
    origin = (bounds.min(axis=0) + bounds.max(axis=0)) / 2.0
    local_v, local_c = global_v - origin, global_c - origin
    max_abs = float(max(np.abs(local_v).max(), np.abs(local_c).max()))
    if max_abs * 128.0 > 32000.0:
        raise RuntimeError(f"{name}: COL3 signed coordinate safety bound exceeded")
    faces, col_faces = np.concatenate(f_all), np.concatenate(cf_all)
    visual_payload = {"vertices": np.round(local_v, 5).tolist(), "faces": faces.tolist(),
                      "materials_rgba": palette, "face_materials": materials}
    collision_payload = {"vertices": np.round(local_c, 5).tolist(), "faces": col_faces.tolist()}
    return {
        "schema": "kafianet.sunaynah.gtasa-model-source.v2",
        "model_id": model_id, "model_name": name, "kind": "district_chunk",
        "position_xyz": [float(x) for x in origin], "draw_distance": 600.0,
        "visual": visual_payload, "collision": collision_payload,
        "source": {
            "grouping": "spatial grid aggregation; original mesh triangles and face materials retained",
            "grid": [int(key[0]), int(key[1])], "grid_cell_size_m": float(cell_size),
            "component_models": len(members), "component_kind_counts": dict(sorted(kinds.items())),
            "building_footprints_preserved": len(building_refs), "osm_building_refs": building_refs,
            "components": components, "visual_vertices": len(local_v), "visual_faces": len(faces),
            "collision_vertices": len(local_c), "collision_faces": len(col_faces),
            "max_abs_col_coordinate_m": round(max_abs, 5),
            "geometry_note": "Source building footprints remain separate mesh components inside this spatial DFF/COL3 chunk; only streaming granularity changes."
        }
    }


def write_ide_ipl(root: Path, models: list[dict]):
    ide, ipl = ["objs"], ["inst"]
    for m in sorted(models, key=lambda x: int(x["model_id"])):
        x, y, z = m["position_xyz"]
        ide.append(f'{m["model_id"]}, {m["model_name"]}, generic, {m["draw_distance"]:.1f}, 0')
        ipl.append(f'{m["model_id"]}, {m["model_name"]}, 0, {x:.4f}, {y:.4f}, {z:.4f}, 0.000000, 0.000000, 0.000000, 1.000000, -1')
    (root / "sunaynah.ide").write_text("\n".join(ide + ["end"]) + "\n", encoding="ascii")
    (root / "sunaynah.ipl").write_text("\n".join(ipl + ["end"]) + "\n", encoding="ascii")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--engine-root", type=Path, required=True)
    ap.add_argument("--game-audit", type=Path, required=True)
    ap.add_argument("--vertex-limit", type=int, default=60000)
    ap.add_argument("--face-limit", type=int, default=60000)
    ap.add_argument("--col-coordinate-limit", type=float, default=245.0)
    ap.add_argument("--grid-search-step", type=int, default=10)
    a = ap.parse_args()
    audit, engine = read_inputs(a.game_audit, a.engine_root.resolve())
    source = a.source.resolve()
    manifest_path, models_dir = source / "model_manifest.json", source / "models"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    original = manifest.get("models", [])
    if not original or all(m.get("kind") == "district_chunk" for m in original):
        raise RuntimeError("Expected fresh, un-consolidated source models")
    paths = sorted(models_dir.glob("*.json"))
    if len(paths) != len(original):
        raise RuntimeError(f"Model file count {len(paths)} differs from manifest count {len(original)}")
    loaded, records = [], []
    for path in paths:
        model = json.loads(path.read_text(encoding="utf-8"))
        data = inspect_model(model, path)
        loaded.append(model); records.append(data)
    grid = choose_grid(records, engine["available"], a.vertex_limit, a.face_limit,
                       a.col_coordinate_limit, a.grid_search_step)
    first = engine["stock_max"] + 1
    while any(i in engine["used"] for i in range(first, first + len(grid["groups"]))):
        first += 1
    last = first + len(grid["groups"]) - 1
    if last >= engine["limit"]:
        raise RuntimeError("Allocated chunk model IDs exceed the engine limit")

    chunks, detail = [], []
    for seq, (key, indexes) in enumerate(sorted(grid["groups"].items(), key=lambda x: (x[0][1], x[0][0])), 1):
        chunk = merge_group([loaded[i] for i in indexes], f"snyc{seq:04d}", first + seq - 1, key, grid["size"])
        chunks.append(chunk)
        detail.append({"model_name": chunk["model_name"], "model_id": chunk["model_id"],
                       "components": chunk["source"]["component_models"],
                       "building_footprints": chunk["source"]["building_footprints_preserved"],
                       "visual_vertices": chunk["source"]["visual_vertices"],
                       "visual_faces": chunk["source"]["visual_faces"],
                       "collision_vertices": chunk["source"]["collision_vertices"],
                       "collision_faces": chunk["source"]["collision_faces"],
                       "max_abs_col_coordinate_m": chunk["source"]["max_abs_col_coordinate_m"]})
    for p in paths:
        p.unlink()
    for chunk in chunks:
        (models_dir / f'{chunk["model_name"]}.json').write_text(
            json.dumps(chunk, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

    component_kinds = Counter(str(m.get("kind", "unknown")) for m in original)
    building_refs = [m.get("source", {}).get("osm_ref") for m in original
                     if m.get("kind") == "building" and m.get("source", {}).get("osm_ref")]
    available = engine["available"]
    manifest["models"] = [{k: m[k] for k in ("model_id", "model_name", "kind", "position_xyz", "draw_distance", "source")}
                          for m in chunks]
    manifest["totals"] = {
        "building_footprints_preserved": len(building_refs),
        "source_building_meshes": int(component_kinds.get("building", 0)),
        "source_road_tiles": int(component_kinds.get("road", 0)),
        "source_terrain_tiles": int(component_kinds.get("terrain", 0)),
        "input_component_models": len(original), "streamed_district_chunks": len(chunks),
        "models": len(chunks)}
    manifest["ids"] = {"model_id_start": first, "model_id_end": last,
                       "engine_model_limit_exclusive": engine["limit"], "stock_model_id_max": engine["stock_max"],
                       "stock_model_ids_checked_against_pinned_header": True, "user_installed_mod_ids_checked": False}
    manifest["atomic_store_audit"] = {
        "source_apk_version": audit["source_apk"]["version_name"],
        "source_apk_version_code": audit["source_apk"]["version_code"],
        "regular_atomic_capacity": engine["atomic_capacity"], "stock_regular_objs_count": engine["stock_regular"],
        "engine_internal_reserve": engine["internal_reserve"], "available_regular_model_slots": available,
        "sunaynah_chunk_models": len(chunks), "estimated_free_after_install": available - len(chunks),
        "fits_exact_audited_game_data": len(chunks) <= available,
        "main_obb_sha256": audit["expansion_files"]["archives"][0]["sha256"],
        "patch_obb_sha256": audit["expansion_files"]["archives"][1]["sha256"]}
    manifest["chunking"] = {"strategy": "spatial-grid aggregation without face/footprint simplification",
                            "grid_cell_size_m": grid["size"], "grid_origin_xy": grid["origin"],
                            "available_regular_atomic_models": available, "chunk_count": len(chunks),
                            "vertex_limit": a.vertex_limit, "face_limit": a.face_limit,
                            "col_coordinate_half_span_limit_m": a.col_coordinate_limit,
                            "all_component_models_preserved": sum(x["components"] for x in detail) == len(original),
                            "all_building_footprints_preserved": sum(x["building_footprints"] for x in detail) == len(building_refs),
                            "chunks": detail}
    manifest["accuracy"] = ("All source OSM building footprint meshes and road/terrain triangles are retained inside spatial chunks. "
                           "Only model streaming granularity changes; building heights and facades remain estimates.")
    manifest["runtime_status"] = "Static compatibility checks passed; Android rendering/collision/streaming test remains required."
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_ide_ipl(source, chunks)
    report = {"status": "passed_static_source_checks", "custom_models": len(chunks),
              "allocated_model_id_range": [first, last], "model_id_limit_exclusive": engine["limit"],
              "stock_model_id_max": engine["stock_max"], "conflicts_with_pinned_ModelIds_h": 0,
              "custom_colfile_directives_required": 1, "colfile_target_slot": 0,
              "colfile_routing": "LEVEL_GENERIC; filename records parsed by COLL/COL2/COL3 tag and model name",
              "col_file_slots_capacity": 255, "custom_ipl_files_required": 1, "ipl_file_slots_capacity": 256,
              "img_archive_slots_capacity": engine["img_slots"], "additional_img_archives_required": 1,
              "atomic_model_store": manifest["atomic_store_audit"],
              "damage_atomic_model_store_capacity": engine["damage_capacity"],
              "source_component_models": len(original), "building_footprints_preserved": len(building_refs),
              "user_installed_game_mod_ids_verified": False, "android_runtime_load_tested": False,
              "grid": {"cell_size_m": grid["size"], "origin_xy": grid["origin"], "chunks": detail}}
    (source / "engine_compatibility_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                                             encoding="utf-8")
    print(json.dumps({"status": "success", "source_components": len(original),
                      "building_footprints_preserved": len(building_refs), "streamed_chunks": len(chunks),
                      "available_atomic_slots": available, "allocated_ids": [first, last],
                      "grid_cell_size_m": grid["size"], "fits_exact_game_atomic_capacity": len(chunks) <= available},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
