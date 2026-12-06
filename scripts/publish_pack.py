"""Upload a pack's clips to Roblox as Animation assets and write their ids into the pack.

    <Roblox Bridge python> scripts/publish_pack.py <pack_dir> [--only ClipA ClipB] [--dry-run]

Run it with the Roblox Bridge's own interpreter (it holds the Open Cloud key; this script never reads or
prints it):
    ~/Documents/Codex/2026-09-06/cr/outputs/blender-roblox-bridge/.venv/Scripts/python.exe

For every clip in <pack_dir>/animations/*.rbxm that has no id in Manifest.luau yet, it creates an Animation
asset owned by the creator configured in the bridge, waits for Roblox to process it, records the id in
<pack_dir>/asset_ids.json and Manifest.luau, and rebuilds <pack>.rbxm with Lune so the pack carries the ids.
Uploading publishes content to the creator's Roblox account: run it only when the owner has said to.
--dry-run prints what would be uploaded and sends nothing.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ASSETS = "https://apis.roblox.com/assets/v1"


def manifest_ids(text):
    block = re.search(r"assetIds\s*=\s*\{(.*?)\}", text, re.S)
    return {k: int(v) for k, v in re.findall(r"(\w+)\s*=\s*(\d+)", block.group(1))} if block else {}


def write_ids(manifest, ids):
    text = manifest.read_text(encoding="utf-8")
    body = "".join(f"\n\t\t{name} = {asset_id}," for name, asset_id in sorted(ids.items()))
    new, count = re.subn(r"assetIds\s*=\s*\{.*?\}", "assetIds = {" + body + ("\n\t" if body else "") + "}", text, count=1, flags=re.S)
    if count != 1:
        raise SystemExit("Manifest.luau has no assetIds table to fill in")
    manifest.write_text(new, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pack_dir")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    pack = Path(args.pack_dir).resolve()
    manifest = pack / "Manifest.luau"
    files = sorted((pack / "animations").glob("*.rbxm"))
    if not manifest.is_file() or not files:
        raise SystemExit(f"{pack} is not a pack folder (export_game_pack writes Manifest.luau and animations/*.rbxm)")
    ids_path = pack / "asset_ids.json"
    ids = manifest_ids(manifest.read_text(encoding="utf-8"))
    if ids_path.is_file():
        ids.update(json.loads(ids_path.read_text()))
    todo = [f for f in files if f.stem not in ids and (not args.only or f.stem in args.only)]
    pack_name = re.search(r'name\s*=\s*"(\w+)"', manifest.read_text(encoding="utf-8")).group(1)
    print(f"{pack_name}: {len(files)} clips, {len(ids)} already have ids, {len(todo)} to upload")
    for f in todo:
        print(f"  {'would upload' if args.dry_run else 'upload'} {f.name} ({f.stat().st_size} bytes) as Animation \"{pack_name}_{f.stem}\"")
    if args.dry_run or not todo:
        return
    from blender_roblox_bridge.opencloud import OpenCloud  # the bridge's client: key stays inside it

    cloud = OpenCloud()
    creator_id, creator_type = cloud.config.cloud_creator_id, cloud.config.cloud_creator_type
    if not creator_id:
        raise SystemExit("The bridge has no cloud_creator_id configured")
    client = cloud.client()
    for f in todo:
        request = {"assetType": "Animation", "displayName": f"{pack_name}_{f.stem}"[:50],
                   "description": "Animation MCP pack clip",
                   "creationContext": {"creator": {creator_type + "Id": creator_id}}}
        response = client.post(ASSETS + "/assets", files={"request": (None, json.dumps(request), "application/json"),
                                                          "fileContent": (f.name, f.read_bytes(), "model/x-rbxm")})
        if response.status_code >= 400:
            print(f"  {f.stem}: HTTP {response.status_code} {response.text[:300]}")
            print("  stopped; nothing after this clip was uploaded")
            break
        operation = response.json().get("path")
        asset_id = None
        for _ in range(40):
            time.sleep(1.5)
            state = client.get(ASSETS + "/" + operation).json()
            if state.get("done"):
                asset_id = (state.get("response") or {}).get("assetId")
                break
        if not asset_id:
            print(f"  {f.stem}: not finished after a minute (operation {operation}); check the Creator Dashboard before retrying")
            break
        ids[f.stem] = int(asset_id)
        ids_path.write_text(json.dumps(ids, indent=1))
        print(f"  {f.stem}: {asset_id}")
    write_ids(manifest, ids)
    lune, spec = shutil.which("lune"), pack / "pack_spec.json"
    if lune and spec.is_file():
        builder = Path(__file__).resolve().parents[1] / "roblox" / "build_pack.luau"
        run = subprocess.run([lune, "run", str(builder), str(spec)], capture_output=True, text=True)
        print("rebuilt the pack with the ids" if run.returncode == 0 else "could not rebuild the pack: " + run.stderr[-300:])
    print(f"ids are in {manifest} (assetIds); in a place already using the pack, set them on its Manifest module too")


if __name__ == "__main__":
    sys.exit(main())
