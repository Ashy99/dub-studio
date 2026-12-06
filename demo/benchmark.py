"""Prepare the raw sample in isolation and print the resulting anonymous cast and timings."""
import json
import argparse
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import prepare, project
from studio import analysis

def run(mono=False):
    with TemporaryDirectory(prefix="night-relay-benchmark-") as tmp:
        root = Path(tmp)
        src = root / "Night Relay.mp4"
        if mono:
            prepare.ffmpeg(["-i",ROOT/"demo"/"clip.mp4","-c:v","copy","-ac","1","-c:a","aac",src])
        else:
            copyfile(ROOT / "demo" / "clip.mp4", src)
        start = perf_counter()

        def report(stage):
            print(f"{perf_counter()-start:.2f}s  {stage}", flush=True)

        # Keep the normal model caches and direct only output projects to this run's folder.
        options = dict(source=str(src), separate=True, identify=True, start=0, length=150, language="en")
        with patch.object(project, "library", lambda: root), patch.object(prepare, "library", lambda: root):
            result = prepare.prepare(options, report)
        result_id = result if isinstance(result,str) else result["id"]
        p = json.loads((root / result_id / "project.json").read_text(encoding="utf-8"))
        roles = {r["id"]:r["name"] for r in p["roles"]}
        print(json.dumps({
            "elapsedSeconds": round(perf_counter()-start,3),
            "separated": p["separated"],
            "notes": p["notes"],
            "cues": [dict(start=c["start"], end=c["end"], role=roles[c["role"]],
                          text=c["text"], review=c["review"]) for c in p["cues"]],
        }, indent=2))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fresh-model-cache", action="store_true",
                        help="Download fresh separation, diarization and ASR weights to a temporary folder.")
    parser.add_argument("--mono", action="store_true", help="Fold the stereo reference to mono before starting the clock.")
    args=parser.parse_args()
    if not args.fresh_model_cache:
        run(args.mono)
        return
    # This option measures a first-ever model download without changing an existing library.
    # Hub constants are loaded lazily by the ASR stack when transcribe() is called.
    with TemporaryDirectory(prefix="dub-studio-cold-models-") as model_home:
        root=Path(model_home)
        with patch.object(analysis,"APP",root), patch.dict(os.environ, {
            "HF_HOME":str(root/"hf"), "HF_HUB_CACHE":str(root/"hf"/"hub"),
            "HF_XET_CACHE":str(root/"hf"/"xet")
        }):
            run(args.mono)

if __name__ == "__main__":
    main()
