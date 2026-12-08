"""Import the TenderWatch workflows into the running n8n container (make n8n-import).

The committed workflows in `n8n/` hold no credential and no chat id. This script:
- looks up the id of the n8n credential named "TenderWatch Telegram" (created once by the user in
  the n8n UI) from `n8n export:credentials`; only the id is read, nothing is printed or kept;
- fills that id and the crons from TW_INGEST_CRON / TW_DIGEST_CRON into temporary copies;
- imports them with `n8n import:workflow --separate` and publishes them so their triggers run.

Run after `docker compose --profile n8n up -d --wait`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from dotenv import dotenv_values

from tenderwatch.settings import ROOT

WORKFLOWS = ROOT / "n8n"
CREDENTIAL_NAME = "TenderWatch Telegram"
PLACEHOLDER = "__TW_TELEGRAM_CREDENTIAL_ID__"
DEFAULT_CRON = {"ingest.json": "0 6 * * *", "watch.json": "0 8 * * *"}
CRON_ENV = {"ingest.json": "TW_INGEST_CRON", "watch.json": "TW_DIGEST_CRON"}
IN_CONTAINER = "/home/node/tw-workflows"  # n8n user's home in the container
# review first: n8n publishes ingest only once the sub-workflow it calls is published
IDS = ("twReview00000001", "twIngest00000001", "twWatch000000001")


def _docker() -> str:
    path = shutil.which("docker")
    if path is None:
        raise SystemExit("docker not found")
    return path


def _exec(*args: str, check: bool = True, root: bool = False) -> subprocess.CompletedProcess[str]:
    user = ["-u", "root"] if root else []
    cmd = [_docker(), "compose", "--profile", "n8n", "exec", "-T", *user, "n8n", *args]
    return subprocess.run(  # noqa: S603
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=check
    )


def _env(key: str, default: str) -> str:
    v = os.environ.get(key) or dotenv_values(ROOT / ".env").get(key) or default
    return str(v).strip()


def credential_id() -> str | None:
    tmp = "/home/node/tw-credentials.json"  # inside the container; removed below
    try:
        r = _exec("n8n", "export:credentials", "--all", f"--output={tmp}", check=False)
        if r.returncode != 0:
            return None
        raw = _exec("cat", tmp).stdout
    finally:
        _exec("rm", "-f", tmp, check=False)
    for c in json.loads(raw or "[]"):
        if c.get("name") == CREDENTIAL_NAME:
            return str(c["id"])
    return None


def main() -> int:
    cred = credential_id()
    if cred is None:
        print(
            f'warning: no n8n credential named "{CREDENTIAL_NAME}" yet; importing anyway. '
            "Create it in the n8n UI (n8n/README.md), then run make n8n-import again.",
            file=sys.stderr,
        )
    with tempfile.TemporaryDirectory() as d:
        for f in sorted(WORKFLOWS.glob("*.json")):
            text = f.read_text(encoding="utf-8")
            if cred:
                text = text.replace(PLACEHOLDER, cred)
            if f.name in CRON_ENV:
                cron = _env(CRON_ENV[f.name], DEFAULT_CRON[f.name])
                text = text.replace(
                    f'"expression": "{DEFAULT_CRON[f.name]}"',
                    json.dumps({"expression": cron})[1:-1],
                )
            wf = json.loads(text)
            # n8n 2.x keeps versions by versionId: a re-import with the same id changes nothing
            wf["versionId"] = str(uuid.uuid4())
            out = json.dumps(wf, indent=2, ensure_ascii=False)
            (Path(d) / f.name).write_text(out + chr(10), encoding="utf-8", newline=chr(10))
        for wid in IDS:  # a published workflow is not replaced by an import
            _exec("n8n", "unpublish:workflow", f"--id={wid}", check=False)
        _exec("rm", "-rf", IN_CONTAINER, check=False, root=True)  # docker cp writes as root
        subprocess.run(  # noqa: S603
            [_docker(), "compose", "--profile", "n8n", "cp", d, f"n8n:{IN_CONTAINER}"],
            check=True,
            capture_output=True,
        )
    r = _exec("n8n", "import:workflow", "--separate", f"--input={IN_CONTAINER}", check=False)
    _exec("rm", "-rf", IN_CONTAINER, check=False, root=True)  # docker cp writes as root
    if r.returncode != 0:
        print(r.stdout[-2000:], r.stderr[-2000:], file=sys.stderr)
        return 1
    print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "imported")
    if cred is None:
        return 0
    for wid in IDS:
        for attempt in range(3):  # right after an import n8n's SQLite can be briefly locked
            p = _exec("n8n", "publish:workflow", f"--id={wid}", check=False)
            if p.returncode == 0:
                break
            time.sleep(3 * (attempt + 1))
        print(f"{wid}: {'published' if p.returncode == 0 else 'could not publish'}")
    print("restart n8n so the published triggers load: docker compose --profile n8n restart n8n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
