#!/usr/bin/env python3
"""Check model IDs from the Sunaynah IDE against every IDE in a GTA SA data tree."""
from __future__ import annotations
import argparse, json
from pathlib import Path


def ids_in_ide(path: Path):
    active = False
    found = []
    known_sections = {"objs", "tobj", "hier", "anim", "cars", "peds", "weap", "txdp"}
    for line_no, raw in enumerate(path.read_text(encoding="latin-1", errors="replace").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        low = line.lower()
        if low in known_sections:
            active = True
            continue
        if low == "end":
            active = False
            continue
        if active:
            try:
                model_id = int(line.split(",", 1)[0].strip())
            except ValueError:
                continue
            found.append((model_id, line_no, line))
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--game-data-root", type=Path, required=True, help="Original game's data directory containing IDE files")
    ap.add_argument("--sunaynah-ide", type=Path, required=True)
    a = ap.parse_args()

    stock_files = sorted(a.game_data_root.rglob("*.ide"))
    if not stock_files:
        raise RuntimeError(f"No .ide files found under {a.game_data_root}")

    ours = ids_in_ide(a.sunaynah_ide)
    ours_ids = {x[0] for x in ours}
    existing = {}
    for path in stock_files:
        for model_id, line_no, line in ids_in_ide(path):
            existing.setdefault(model_id, []).append({
                "file": str(path), "line": line_no, "entry": line
            })

    conflicts = []
    for model_id, _, entry in ours:
        if model_id in existing:
            conflicts.append({
                "model_id": model_id,
                "sunaynah_entry": entry,
                "existing": existing[model_id],
            })

    result = {
        "status": "conflict" if conflicts else "clear",
        "checked_ide_files": len(stock_files),
        "sunaynah_model_ids": len(ours_ids),
        "conflict_count": len(conflicts),
        "conflicts": conflicts,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if conflicts:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
