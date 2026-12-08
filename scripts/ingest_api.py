"""Start an ingest job through the HTTP API (as n8n will) and wait for it to finish."""

from __future__ import annotations

import argparse
import os
import sys
import time

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="dncp-ocds-2024")
    parser.add_argument("--base", default=f"http://127.0.0.1:{os.environ.get('API_PORT', '8000')}")
    args = parser.parse_args()
    with httpx.Client(base_url=args.base, timeout=30) as client:
        response = client.post("/ingest/jobs", json={"source_key": args.source})
        if response.status_code != 202:
            print(f"HTTP {response.status_code}: {response.text}", file=sys.stderr)
            return 1
        job = response.json()
        while job["status"] in ("queued", "running"):
            time.sleep(3)
            job = client.get(f"/ingest/jobs/{job['id']}").json()
    print(
        f"job {job['id']} {job['status']}: seen={job['seen']} inserted={job['inserted']} "
        f"updated={job['updated']} unchanged={job['unchanged']} failed={job['failed']}"
    )
    return 0 if job["status"] == "succeeded" and not job["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
