"""Ollama status: server version, pulled models, loaded models (make ollama-check).

`--unload` unloads every loaded model (keep_alive 0) and confirms none is left in memory.
"""

from __future__ import annotations

import argparse
import sys

import httpx

from tenderwatch.explain.client import ollama_get, ollama_unload
from tenderwatch.settings import get_settings


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unload", action="store_true")
    args = ap.parse_args()
    base = get_settings().explain_api_base
    try:
        print(f"server {base}: ollama {ollama_get(base, '/api/version').get('version')}")
    except httpx.HTTPError as exc:
        print(f"no Ollama server at {base}: {type(exc).__name__}")
        return 1
    print(f"configured model: {get_settings().explain_model}")
    for m in ollama_get(base, "/api/tags").get("models", []):
        size = m.get("size", 0) / 1e9
        print(f"  pulled  {m.get('name'):40} {size:5.2f} GB  digest {str(m.get('digest'))[:12]}")
    loaded = ollama_get(base, "/api/ps").get("models", [])
    for m in loaded:
        print(
            f"  loaded  {m.get('name'):40} {m.get('size_vram', 0) / 1e9:5.2f} GB vram  "
            f"{m.get('size', 0) / 1e9:5.2f} GB total; expires {m.get('expires_at')}"
        )
    if args.unload:
        for m in loaded:
            ollama_unload(base, str(m.get("name")))
        left = ollama_get(base, "/api/ps").get("models", [])
        print(f"unloaded; {len(left)} model(s) still loaded")
        return 1 if left else 0
    if not loaded:
        print("  no model loaded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
