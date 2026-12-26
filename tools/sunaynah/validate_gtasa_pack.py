#!/usr/bin/env python3
"""Strict structural validation for the Al-Sunaynah RenderWare + IDE/IPL package."""
from __future__ import annotations
import argparse, json, struct
from pathlib import Path


def section_rows(path: Path, section: str, expected_fields: int) -> list[list[str]]:
    active = False
    result = []
    for raw in path.read_text(encoding="ascii").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower() == section.lower():
            active = True
            continue
        if line.lower() == "end":
            active = False
            continue
        if active:
            fields = [x.strip() for x in line.split(",")]
            if len(fields) != expected_fields:
                raise RuntimeError(f"{path.name}: {section} line has {len(fields)} fields, expected {expected_fields}: {line}")
            result.append(fields)
    return result


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--source",type=Path,required=True)
    ap.add_argument("--export",type=Path,required=True)
    args=ap.parse_args()

    manifest=json.loads((args.source/"model_manifest.json").read_text(encoding="utf-8"))
    report=json.loads((args.export/"renderware_export_report.json").read_text(encoding="utf-8"))
    models=manifest["models"]
    expected={m["model_name"]:int(m["model_id"]) for m in models}
    if len(expected)!=len(models): raise RuntimeError("Duplicate source model names")
    if len({int(m["model_id"]) for m in models})!=len(models): raise RuntimeError("Duplicate source model IDs")

    ide=section_rows(args.source/"sunaynah.ide","objs",5)
    ipl=section_rows(args.source/"sunaynah.ipl","inst",11)
    ide_map={row[1]:int(row[0]) for row in ide}
    ipl_map={row[1]:int(row[0]) for row in ipl}
    if ide_map!=expected: raise RuntimeError("IDE model rows do not match source manifest")
    if ipl_map!=expected: raise RuntimeError("IPL placement rows do not match source manifest")

    dff_dir=args.export/"models"; col_dir=args.export/"collision"
    missing_dff=[]; missing_col=[]; bad_col=[]; bad_col_ids=[]
    for name, expected_id in expected.items():
        dff=dff_dir/f"{name}.dff"; col=col_dir/f"{name}.col"
        if not dff.is_file() or dff.stat().st_size<64: missing_dff.append(name)
        if not col.is_file() or col.stat().st_size<32:
            missing_col.append(name)
        else:
            col_bytes=col.read_bytes()
            if col_bytes[:4]!=b"COL3":
                bad_col.append(name)
            elif struct.unpack_from("<H",col_bytes,30)[0] != expected_id:
                bad_col_ids.append({"name":name,"expected":expected_id,"actual":struct.unpack_from("<H",col_bytes,30)[0]})
    if missing_dff or missing_col or bad_col or bad_col_ids:
        raise RuntimeError(
            f"missing DFF={missing_dff[:8]} missing COL={missing_col[:8]} "
            f"bad COL3={bad_col[:8]} COL3 ID mismatches={bad_col_ids[:8]}"
        )
    if report.get("models_exported")!=len(expected): raise RuntimeError("RenderWare report model count does not match manifest")
    if report.get("dff_files")!=len(expected) or report.get("col_files")!=len(expected):
        raise RuntimeError("RenderWare output file counts do not match model count")

    result={
      "status":"success",
      "models":len(expected),
      "ide_instances":len(ide),
      "ipl_instances":len(ipl),
      "dff_files":len(expected),
      "col3_files":len(expected),
      "id_range":[min(expected.values()),max(expected.values())],
      "stock_game_id_conflicts_checked":False,
      "android_runtime_tested":False,
      "notes":["DFF is serialized with DragonFF's GTA SA PC 0x36003 profile; Android runtime compatibility is not yet proven.","COL3 signatures, COL3 model IDs matched to IDE IDs, and IDE/IPL field counts were validated.","Model ID range must be checked against the installed game's existing IDE files before installation."]
    }
    (args.export/"package_validation.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__": main()
