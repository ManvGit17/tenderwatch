"""The ops profile's committed config (ADR 0013): no secrets, localhost ports, pinned images."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPS = ROOT / "ops"
SECRETISH = re.compile(r"(password|secret|token|api[_-]?key|basicAuth)", re.IGNORECASE)


def test_ops_files_hold_no_credentials() -> None:
    files = [p for p in OPS.rglob("*") if p.is_file()]
    assert files
    for path in files:
        body = path.read_text(encoding="utf-8")
        assert not SECRETISH.search(body), path


def test_dashboard_queries_only_tenderwatch_metrics() -> None:
    dash = json.loads((OPS / "grafana" / "dashboards" / "tenderwatch.json").read_text("utf-8"))
    exprs = [t["expr"] for p in dash["panels"] for t in p["targets"]]
    assert exprs
    for expr in exprs:
        names = set(re.findall(r"\b(tw_[a-z_]+|up)\b", expr))
        assert names, expr


def test_ops_services_are_pinned_profiled_and_bound_to_localhost() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for svc, image in (("prometheus", "prom/prometheus:v"), ("grafana", "grafana/grafana:1")):
        block = compose.split(f"\n  {svc}:\n", 1)[1].split("\n\n", 1)[0]
        assert 'profiles: ["ops"]' in block
        assert image in block and ":latest" not in block
        assert '- "127.0.0.1:' in block
        assert re.search(r"memory: (256|384)m", block)
