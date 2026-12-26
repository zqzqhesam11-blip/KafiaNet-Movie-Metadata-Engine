#!/usr/bin/env python3
"""RenderWare DFF/COL exporter for Al-Sunaynah using the pinned DragonFF Blender addon."""
from __future__ import annotations
import argparse
import json
import sys
import struct
import traceback
from pathlib import Path
import bpy


def parse_args():
    tail = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--dragonff", type=Path, required=True)
    return ap.parse_args(tail)


def register_dragonff(addon_dir: Path):
    parent = str(addon_dir.resolve().parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    import DragonFF
    DragonFF.register()
    from DragonFF.ops import dff_exporter, col_exporter
    return dff_exporter, col_exporter


def material_for(rgba, cache, collision=False):
    key = tuple(int(x) for x in rgba[:4]) + ((1,) if collision else (0,))
    if key in cache:
        return cache[key]
    name = "sunaynah_collision_surface" if collision else "sunaynah_mat_" + "_".join(str(x) for x in key[:3])
    material = bpy.data.materials.new(name)
    material.diffuse_color = tuple(v / 255.0 for v in key[:4])
    material.use_nodes = True
    nodes = material.node_tree.nodes if material.node_tree else None
    if nodes:
        principled = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        if principled:
            principled.inputs["Base Color"].default_value = material.diffuse_color
            principled.inputs["Alpha"].default_value = material.diffuse_color[3]
    # A neutral default collision surface is used until field material tags are surveyed.
    if hasattr(material, "dff"):
        material.dff.col_mat_index = 0
        material.dff.col_flags = 0
        material.dff.col_brightness = 0
        material.dff.col_day_light = 0
        material.dff.col_night_light = 0
    cache[key] = material
    return material


def create_mesh_object(model_name, mesh_payload, collection, cache, collision=False):
    vertices = mesh_payload["vertices"]
    faces = mesh_payload["faces"]
    if not vertices or not faces:
        raise RuntimeError(f"{model_name}: mesh has no vertices or triangles")
    mesh = bpy.data.meshes.new(model_name + ("_collision_mesh" if collision else "_render_mesh"))
    mesh.from_pydata(vertices, [], faces)
    mesh.validate(verbose=False)
    mesh.update(calc_edges=True)
    obj = bpy.data.objects.new(model_name + ("_COL" if collision else ""), mesh)
    collection.objects.link(obj)
    obj.location = (0.0, 0.0, 0.0)
    obj.rotation_euler = (0.0, 0.0, 0.0)
    obj.scale = (1.0, 1.0, 1.0)

    if collision:
        mat = material_for((160, 153, 139, 255), cache, collision=True)
        mesh.materials.append(mat)
        for poly in mesh.polygons:
            poly.material_index = 0
        obj.dff.type = "COL"
    else:
        palette = mesh_payload.get("materials_rgba") or [[190, 180, 160, 255]]
        face_materials = mesh_payload.get("face_materials") or [0] * len(mesh.polygons)
        if len(face_materials) != len(mesh.polygons):
            raise RuntimeError(f"{model_name}: face/material count mismatch ({len(face_materials)} vs {len(mesh.polygons)})")
        for rgba in palette:
            mesh.materials.append(material_for(rgba, cache, collision=False))
        for polygon, material_index in zip(mesh.polygons, face_materials):
            if material_index < 0 or material_index >= len(palette):
                raise RuntimeError(f"{model_name}: invalid material index {material_index}")
            polygon.material_index = int(material_index)
        obj.dff.type = "OBJ"
        obj.dff.export_normals = True
        obj.dff.export_split_normals = False
        obj.dff.day_cols = False
        obj.dff.night_cols = False
        obj.dff.uv_map1 = False
        obj.dff.uv_map2 = False
        obj.dff.light = True
        obj.dff.modulate_color = True
    return obj


def main():
    args = parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    dff_dir = args.out / "models"
    col_dir = args.out / "collision"
    dff_dir.mkdir(exist_ok=True)
    col_dir.mkdir(exist_ok=True)

    dff_exporter, col_exporter = register_dragonff(args.dragonff)
    # Remove factory-startup objects to keep all collections and exported models intentional.
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)

    cache = {}
    source_files = sorted((args.source_dir / "models").glob("*.json"))
    if not source_files:
        raise RuntimeError(f"No model source JSON files found under {args.source_dir / 'models'}")

    results = []
    for index, path in enumerate(source_files, start=1):
        model = json.loads(path.read_text(encoding="utf-8"))
        name = model["model_name"]
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
        coll.dff.type = "CMN"
        coll.dff.auto_bounds = True

        render_obj = create_mesh_object(name, model["visual"], coll, cache, collision=False)
        collision_obj = create_mesh_object(name, model["collision"], coll, cache, collision=True)

        # DragonFF exports the active collection as one GTA SA RenderWare model.
        bpy.ops.object.select_all(action="DESELECT")
        render_obj.select_set(True)
        bpy.context.view_layer.objects.active = render_obj

        dff_path = dff_dir / f"{name}.dff"
        col_path = col_dir / f"{name}.col"
        dff_exporter.export_dff({
            "file_name": str(dff_path),
            "directory": str(dff_dir),
            "selected": False,
            "mass_export": False,
            "preserve_positions": False,
            "preserve_rotations": False,
            "version": 0x36003,  # DragonFF's GTA SA RenderWare v3.6.0.3 target.
            "export_coll": False,
            "coll_ext_type": 39056122,
            "apply_coll_trans": True,
            "export_frame_names": True,
            "exclude_geo_faces": False,
            "from_outliner": True,
        })
        col_exporter.export_col({
            "file_name": str(col_path),
            "version": 3,  # COL3 / GTA SA PC-Xbox writer.
            "collection": coll,
            "apply_transformations": True,
            "only_selected": False,
            "clean_mesh": True,
            "export_face_groups": False,
        })

        if not dff_path.is_file() or dff_path.stat().st_size < 64:
            raise RuntimeError(f"{name}: DFF export missing or too small")
        if not col_path.is_file() or col_path.stat().st_size < 32:
            raise RuntimeError(f"{name}: COL export missing or too small")
        col_bytes = col_path.read_bytes()
        header = col_bytes[:4]
        if header != b"COL3":
            raise RuntimeError(f"{name}: expected COL3 header, got {header!r}")
        if len(col_bytes) < 32:
            raise RuntimeError(f"{name}: COL3 header is truncated")
        # DragonFF currently leaves ColModel.model_id at zero; patch the COL3
        # header's uint16 model ID so it matches this asset's IDE/DFF ID.
        expected_model_id = int(model["model_id"])
        col_bytes = col_bytes[:30] + struct.pack("<H", expected_model_id) + col_bytes[32:]
        col_path.write_bytes(col_bytes)
        written_model_id = struct.unpack_from("<H", col_bytes, 30)[0]
        if written_model_id != expected_model_id:
            raise RuntimeError(f"{name}: COL3 model ID {written_model_id} != IDE model ID {expected_model_id}")

        results.append({
            "model_id": model["model_id"],
            "model_name": name,
            "kind": model["kind"],
            "dff_bytes": dff_path.stat().st_size,
            "col_bytes": col_path.stat().st_size,
            "collision_header": header.decode("ascii"),
        })
        bpy.data.objects.remove(render_obj, do_unlink=True)
        bpy.data.objects.remove(collision_obj, do_unlink=True)
        bpy.data.collections.remove(coll)
        if index % 20 == 0 or index == len(source_files):
            print(f"[sunaynah-rw] exported {index}/{len(source_files)}: {name}", flush=True)

    report = {
        "status": "success",
        "blender_version": bpy.app.version_string,
        "dragonff_source": "Parik27/DragonFF pinned by workflow",
        "dff_version": "GTA SA RenderWare 0x36003 (DragonFF's PC SA profile; Android runtime not yet tested)",
        "col_version": "COL3",
        "models_exported": len(results),
        "dff_files": len(list(dff_dir.glob("*.dff"))),
        "col_files": len(list(col_dir.glob("*.col"))),
        "textures": "No custom TXD is generated; materials use diffuse face colours with generic TXD entry in IDE.",
        "models": results,
        "runtime_limit": "Successful file serialization does not prove compatibility with the reconstructed Android engine. Install/stream test is still required in a user-owned GTA SA Android 2.10 environment.",
    }
    (args.out / "renderware_export_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "models_exported": report["models_exported"], "dff": report["dff_files"], "col": report["col_files"]}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        raise
