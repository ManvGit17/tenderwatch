"""Write the API's OpenAPI schema to console/src/api/openapi.json (make console-types).

The console's TypeScript types are generated from this file (`npm run gen:api`), so they are never
written by hand; tests/test_openapi_drift.py fails if the committed file drifts from the app. No
server or database is needed: building the schema does not connect.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import create_engine

from tenderwatch.api.app import create_app

OUT = Path(__file__).resolve().parent.parent / "console" / "src" / "api" / "openapi.json"


def schema_text() -> str:
    eng = create_engine("postgresql+psycopg://schema-only@127.0.0.1:1/none")
    app = create_app(eng, env="live")  # the superset: console + review + watch routes
    return json.dumps(app.openapi(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(schema_text(), encoding="utf-8", newline="\n")
    print(f"wrote {OUT}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
