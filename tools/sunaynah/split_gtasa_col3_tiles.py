#!/usr/bin/env python3
"""Split oversized road/terrain model source JSON into COL3-safe spatial tiles."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any
import numpy as np


def split_payload(payload: dict[str, Any], tile_size_m: float = 160.0):
    vertices = np.asarray(payload["vertices"], dtype=float)
    faces = np.asarray(payload["faces"], dtype=np.int64)
    if vertices.ndim != 2 or vertices.shape[1] != 3 or faces.ndim != 2 or faces.shape[1] != 3:
        raise RuntimeError("Expected triangular mesh payload with Nx3 vertices/faces")
    face_centres = vertices[faces][:, :, :2].mean(axis=1)
    min_x = float(vertices[:, 0].min())
    min_n = float(vertices[:, 1].min())
    tile_x = np.floor((face_centres[:, 0] - min_x) / tile_size_m).astype(int)
    tile_n = np.floor((face_centres[:, 1] - min_n) / tile_size_m).astype(int)
    buckets: dict[tuple[int, int], list[int]] = {}
    for face_idx, key in enumerate(zip(tile_x.tolist(), tile_n.tolist())):
        buckets.setdefault(key, []).append(face_idx)

    tiles = []
    for key in sorted(buckets):
        face_ids = np.asarray(buckets[key], dtype=np.int64)
        selected_faces = faces[face_ids]
        used_vertices, inverse = np.unique(selected_faces.reshape(-1), return_inverse=True)
        new_faces = inverse.reshape((-1, 3))
        new_vertices = vertices[used_vertices].copy()
        centre_x = float((new_vertices[:, 0].min() + new_vertices[:, 0].max()) / 2)
        centre_n = float((new_vertices[:, 1].min() + new_vertices[:, 1].max()) / 2)
        new_vertices[:, 0] -= centre_x
        new_vertices[:, 1] -= centre_n
        max_offset = float(np.abs(new_vertices).max())
        if max_offset * 128 > 32000:
            raise RuntimeError(f"Tile {key} is not COL3-safe: max local offset {max_offset:.2f}m")

        materials = payload.get("materials_rgba", [])
        face_materials = payload.get("face_materials", [])
        new_payload = {
            "vertices": np.round(new_vertices, 5).tolist(),
            "faces": new_faces.tolist(),
            "materials_rgba": materials,
            "face_materials": [face_materials[i] for i in face_ids] if face_materials else [],
        }
        tiles.append((key, centre_x, centre_n, new_payload))
    return tiles


def model_lines(models: list[dict[str, Any]]):
    ide = ["objs"]
    ipl = ["inst"]
    for model in sorted(models, key=lambda m: int(m["model_id"])):
        model_id = int(model["model_id"])
        name = model["model_name"]
        draw = float(model.get("draw_distance", 300.0))
        ide.append(f"{model_id}, {name}, generic, {draw:.1f}, 0")
        x, y, z = model["position_xyz"]
        ipl.append(
            f"{model_id}, {name}, 0, {float(x):.4f}, {float(y):.4f}, {float(z):.4f}, "
            "0.000000, 0.000000, 0.000000, 1.000000, -1"
        )
    ide.append("end")
    ipl.append("end")
    return "\n".join(ide) + "\n", "\n".join(ipl) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--tile-size", type=float, default=160.0)
    args = ap.parse_args()
    model_dir = args.source / "models"
    manifest_path = args.source / "model_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    old_names = [("snyroad", "snyr", 60300, "roads"), ("snyterr", "snyt", 60400, "terrain")]
    all_models = [m for m in manifest["models"] if m["model_name"] not in {x[0] for x in old_names}]
    counts = {"roads": 0, "terrain": 0}
    for old_name, prefix, id_base, kind_key in old_names:
        old_path = model_dir / f"{old_name}.json"
        if not old_path.exists():
            raise RuntimeError(f"Missing shared model source: {old_path}")
        model = json.loads(old_path.read_text(encoding="utf-8"))
        tiles = split_payload(model["visual"], tile_size_m=args.tile_size)
        if not tiles or len(tiles) >= 100:
            raise RuntimeError(f"Invalid {kind_key} tile count: {len(tiles)}")
        for tile_no, (key, offset_x, offset_n, payload) in enumerate(tiles, start=1):
            name = f"{prefix}{tile_no:04d}"
            tile_model = dict(model)
            tile_model["model_id"] = id_base + tile_no - 1
            tile_model["model_name"] = name
            tile_model["position_xyz"] = [
                float(model["position_xyz"][0]) + offset_x,
                float(model["position_xyz"][1]) + offset_n,
                float(model["position_xyz"][2]),
            ]
            tile_model["visual"] = payload
            tile_model["collision"] = {"vertices": payload["vertices"], "faces": payload["faces"]}
            tile_model["source"] = dict(model.get("source", {}))
            tile_model["source"].update({
                "tile": f"{key[0]:02d}_{key[1]:02d}",
                "tile_size_m": args.tile_size,
                "col3_note": "Spatially tiled to keep compressed coordinates within signed 16-bit range.",
            })
            out_path = model_dir / f"{name}.json"
            out_path.write_text(
                json.dumps(tile_model, ensure_ascii=False, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            all_models.append({
                k: tile_model[k]
                for k in ("model_id", "model_name", "kind", "position_xyz", "draw_distance", "source")
            })
        counts[kind_key] = len(tiles)
        old_path.unlink()

    all_models.sort(key=lambda m: int(m["model_id"]))
    ids = [int(m["model_id"]) for m in all_models]
    names = [m["model_name"] for m in all_models]
    if len(ids) != len(set(ids)) or len(names) != len(set(names)):
        raise RuntimeError("Duplicate IDs or names after tiling")
    manifest["models"] = all_models
    manifest["totals"] = {
        "buildings": sum(m["kind"] == "building" for m in all_models),
        "roads": counts["roads"],
        "terrain": counts["terrain"],
        "models": len(all_models),
    }
    manifest.setdefault("ids", {})["road_id"] = 60300
    manifest["ids"]["terrain_id"] = 60400
    manifest["tiling"] = {
        "tile_size_m": args.tile_size,
        "road_tiles": counts["roads"],
        "terrain_tiles": counts["terrain"],
        "reason": "COL3 vertex compression uses signed 16-bit coordinates at 1/128m.",
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    ide_text, ipl_text = model_lines(all_models)
    (args.source / "sunaynah.ide").write_text(ide_text, encoding="ascii")
    (args.source / "sunaynah.ipl").write_text(ipl_text, encoding="ascii")
    print(json.dumps({
        "buildings": manifest["totals"]["buildings"],
        "road_tiles": counts["roads"],
        "terrain_tiles": counts["terrain"],
        "models": len(all_models),
        "unique_ids": len(ids) == len(all_models),
        "unique_names": len(names) == len(all_models),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
