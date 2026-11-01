#!/usr/bin/env python3
"""Re-download the official MemDrift scenarios/rubrics (HF: jhjeong99/memdrift) into data/memdrift/."""
from pathlib import Path

from huggingface_hub import snapshot_download

DEST = Path(__file__).resolve().parents[1] / "data" / "memdrift"

if __name__ == "__main__":
    snapshot_download("jhjeong99/memdrift", repo_type="dataset", local_dir=DEST,
                      allow_patterns=["scenarios/*", "rubrics/*", "LICENSE"])
    print("MemDrift data ->", DEST)
