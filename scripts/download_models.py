#!/usr/bin/env python3
"""Download every model in models.json into HF_HOME with snapshot_download.

snapshot_download fetches all files of a Hub repo into
$HF_HOME/hub/models--<org>--<name>/snapshots/<commit>/ (blobs are content-addressed,
so re-runs only fetch what changed). We set HF_HOME inside data/ so the cache is
gitignored, easy to size, and reusable as a Docker volume.

The Arabic voice is separate: three ONNX files in data/models/tts, checked against the SHA-256 in models.json.

Usage: python scripts/download_models.py [--skip-optional | --tts-only]
"""
import argparse
import hashlib
import io
import json
import os
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Must be set before huggingface_hub is imported.
os.environ.setdefault("HF_HOME", str(ROOT / "data" / "cache" / "hf"))

from huggingface_hub import list_repo_files, snapshot_download  # noqa: E402
from huggingface_hub.errors import GatedRepoError, RepositoryNotFoundError  # noqa: E402


# Weight formats we never use (CPU PyTorch / CTranslate2 only). Repos often ship
# several copies of the same weights; fetching them all multiplies the download.
SKIP_FORMATS = ["*.onnx", "onnx/*", "openvino/*", "*.h5", "*.msgpack", "*.ot", "tf_model*", "flax_model*"]


def ignore_for(repo_id: str) -> list[str]:
    patterns = list(SKIP_FORMATS)
    files = list_repo_files(repo_id, token=os.environ.get("HF_TOKEN"))
    # If safetensors exist, the .bin copy is a duplicate.
    if any(f.endswith(".safetensors") for f in files):
        patterns += ["*.bin"]
    return patterns


TTS_DIR = ROOT / "data" / "models" / "tts"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def download_tts(sources: list[dict]) -> None:
    """Fetch the voice files that are missing or damaged. Raises if a download does not match its hash."""
    TTS_DIR.mkdir(parents=True, exist_ok=True)
    for source in sources:
        files = source["files"]
        if all((TTS_DIR / n).exists() and sha256((TTS_DIR / n).read_bytes()) == h for n, h in files.items()):
            print(f"OK   {', '.join(files)}  already downloaded")
            continue
        t0 = time.time()
        with urllib.request.urlopen(source["url"], timeout=60) as r:
            data = r.read()
        if source["url"].endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                contents = {Path(n).name: z.read(n) for n in z.namelist() if Path(n).name in files}
        else:
            contents = {next(iter(files)): data}
        for name, expected in files.items():
            if name not in contents or sha256(contents[name]) != expected:
                raise ValueError(f"{name} from {source['url']} does not match its expected SHA-256")
            (TTS_DIR / name).write_bytes(contents[name])
        print(f"OK   {', '.join(files)}  {time.time() - t0:.1f}s  -> {TTS_DIR}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-optional", action="store_true")
    ap.add_argument("--tts-only", action="store_true", help="only the Arabic voice (~115 MB)")
    args = ap.parse_args()

    config = json.loads((Path(__file__).parent / "models.json").read_text())
    try:
        download_tts(config["tts"])
    except Exception as e:  # network, disk, wrong hash
        print(f"FAIL Arabic voice: {type(e).__name__}: {e}")
        return 1
    if args.tts_only:
        return 0

    models = config["models"]
    if args.skip_optional:
        models = [m for m in models if not m["optional"]]

    print(f"HF_HOME = {os.environ['HF_HOME']}")
    if not os.environ.get("HF_TOKEN"):
        print("WARNING: HF_TOKEN not set; downloads may be rate-limited or fail for gated repos.")

    failed = []
    for m in models:
        t0 = time.time()
        try:
            path = snapshot_download(
                repo_id=m["id"], token=os.environ.get("HF_TOKEN"), ignore_patterns=ignore_for(m["id"])
            )
            print(f"OK   {m['id']}  {time.time() - t0:.1f}s  -> {path}")
        except GatedRepoError:  # subclass of RepositoryNotFoundError, so catch it first
            print(f"FAIL {m['id']}: gated; accept its terms on the Hub with the HF_TOKEN account")
            failed.append(m["id"])
        except RepositoryNotFoundError:
            print(f"FAIL {m['id']}: not found (renamed or private; check the ID on the Hub)")
            failed.append(m["id"])
        except Exception as e:  # network, disk, etc.
            print(f"FAIL {m['id']}: {type(e).__name__}: {e}")
            failed.append(m["id"])

    if failed:
        print(f"\n{len(failed)} model(s) failed: {', '.join(failed)}")
        return 1
    print("\nAll models downloaded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
