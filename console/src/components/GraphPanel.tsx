import type cytoscape from "cytoscape";
import { useEffect, useRef } from "react";
import { useNavigate } from "react-router";
import type { EgoGraph } from "../api/types";
import { useGet } from "../hooks";
import { GRAPH_CAPTION } from "../text";
import { Failed, Loading } from "./Layout";

const STYLE: cytoscape.StylesheetJson = [
  {
    selector: "node",
    style: {
      label: "data(label)",
      "font-size": 9,
      "text-wrap": "ellipsis",
      "text-max-width": "110px",
      "text-valign": "bottom",
      "text-margin-y": 3,
      width: 18,
      height: 18,
      "background-color": "#7a8796",
    },
  },
  { selector: "node[type = 'focus']", style: { "background-color": "#b34700", width: 30, height: 30 } },
  { selector: "node[type = 'buyer']", style: { shape: "round-rectangle", "background-color": "#2f6f9f" } },
  { selector: "node[?rotation]", style: { "border-width": 3, "border-color": "#7b3fa0" } },
  {
    selector: "edge",
    style: { width: "mapData(weight, 1, 40, 1, 6)", "line-color": "#c9d1da", "curve-style": "bezier" },
  },
  { selector: "edge[type = 'bid']", style: { "line-color": "#9fc0dc" } },
  { selector: "edge[?loser]", style: { "line-color": "#c0392b", "line-style": "dashed" } },
];

export function GraphView({ graph }: { graph: EgoGraph }) {
  const box = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  useEffect(() => {
    const container = box.current;
    if (!container) return;
    let cy: cytoscape.Core | null = null;
    let live = true;
    // Loaded on demand: cytoscape is most of the bundle and only this panel needs it.
    void import("cytoscape").then(({ default: make }) => {
      if (!live) return;
      const core = make({
        container,
        elements: [
          ...graph.nodes.map((n) => ({ data: { ...n, rotation: n.rotation_member } })),
          ...graph.edges.map((e, i) => ({
            data: { id: `x${i}`, ...e, loser: e.consistent_loser !== null },
          })),
        ],
        style: STYLE,
        // Deterministic: the focus in the centre, buyers on the inner ring, co-bidders outside.
        layout: {
          name: "concentric",
          concentric: (n: cytoscape.NodeSingular) =>
            n.data("type") === "focus" ? 3 : n.data("type") === "buyer" ? 2 : 1,
          levelWidth: () => 1,
          minNodeSpacing: 24,
          animate: false,
        },
        minZoom: 0.3,
        maxZoom: 1.1,
        wheelSensitivity: 0.3,
      });
      core.on("tap", "node", (ev) => {
        const d = ev.target.data() as { type: string; entity_id: number | null; buyer_id: string | null };
        if (d.type === "buyer" && d.buyer_id) navigate(`/buyers/${encodeURIComponent(d.buyer_id)}`);
        else if (d.type === "cobidder" && d.entity_id !== null) navigate(`/suppliers/${d.entity_id}`);
      });
      cy = core;
    });
    return () => {
      live = false;
      cy?.destroy();
    };
  }, [graph, navigate]);
  return <div className="cy" ref={box} data-testid="graph-canvas" />;
}

export function Legend() {
  return (
    <ul className="legend" data-testid="graph-legend">
      <li>
        <i className="dot focus" /> this supplier
      </li>
      <li>
        <i className="dot buyer" /> buyer (bid or won)
      </li>
      <li>
        <i className="dot cobidder" /> co-bidder (top 25 by shared processes)
      </li>
      <li>
        <i className="line loser" /> consistent-loser pair (G03)
      </li>
      <li>
        <i className="dot rotation" /> member of a rotation-flagged group (G02)
      </li>
    </ul>
  );
}

export function GraphPanel({ entityId }: { entityId: number }) {
  const g = useGet<EgoGraph>(`/v1/suppliers/${entityId}/graph`);
  return (
    <section className="graph" data-testid="graph-panel">
      <h2>Buyers and co-bidders</h2>
      <p className="caption" data-testid="graph-caption">
        {g.data?.caption ?? GRAPH_CAPTION}
      </p>
      <Legend />
      {g.loading && <Loading what="graph" />}
      {g.error && <Failed error={g.error} />}
      {g.data && <GraphView graph={g.data} />}
      {g.data?.truncated && (
        <p className="muted">Showing the top 15 buyers and top 25 co-bidders only.</p>
      )}
    </section>
  );
}
