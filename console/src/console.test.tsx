import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { ExplanationOut } from "./api/types";
import { Explanation } from "./components/Explanation";
import { GraphPanel } from "./components/GraphPanel";
import { RiskScore } from "./components/RiskScore";
import { ATTRIBUTION, GRAPH_CAPTION, LABEL, SCORE_NOTE } from "./text";

vi.mock("cytoscape", () => ({ default: vi.fn(() => ({ on: vi.fn(), destroy: vi.fn() })) }));

// Synthetic fixtures only: no real names or tax IDs.
const CAVEAT = "These are risk indicators for analyst review, not a finding of wrongdoing by anyone.";
const cite = { id: "E2", flag: "T01", name: "Single bidder" };
const explanation: ExplanationOut = {
  source: "template",
  model: null,
  framing: "risk indicators for review, not a finding of wrongdoing",
  summary: "This tender is in the high tier.",
  summary_cites: [{ id: "E1", flag: null, name: null }, cite],
  points: [{ text: "Single bidder: 1 tenderer(s)", cites: [cite] }],
  innocent: [{ text: "a niche market with one capable supplier", cite }],
  evidence: [
    { id: "E1", flag: null, name: null, facts: "rule score 80.0 of 100" },
    { id: "E2", flag: "T01", name: "Single bidder", facts: "1 tenderer(s)" },
  ],
  caveat: CAVEAT,
  stale_rows_ignored: 0,
};
const tenderRow = (ocid: string) => ({
  ocid,
  title: `Provision ${ocid}`,
  buyer_id: "B1",
  buyer_name: "Entidad Ficticia",
  method: "Concurso de Ofertas",
  value: 1000,
  currency: "PYG",
  published: "2024-01-02",
  rule_score: 80,
  tier: "high",
  coverage: 1,
  n_fired: 2,
  reasons: [{ flag: "T01", name: "Single bidder" }],
  explanation: "template",
});
const graph = {
  focus: "e1",
  nodes: [
    { id: "e1", type: "focus", label: "company:80000001-1", entity_id: 1, buyer_id: null, rotation_member: true },
    { id: "bB1", type: "buyer", label: "Entidad Ficticia", entity_id: null, buyer_id: "B1", rotation_member: false },
  ],
  edges: [{ source: "e1", target: "bB1", type: "bid", weight: 3, wins: 1, consistent_loser: null }],
  truncated: false,
  caption: GRAPH_CAPTION,
};

const WATCH_CAVEAT = "A debarment is a public administrative record about a supplier.";
const review = {
  label: LABEL,
  question: "Do these indicators deserve a closer look by an analyst? This is a judgement about the indicators, not about whether anyone did anything wrong.",
  ocid: "ocds-x-9",
  title: "Provision de insumos",
  buyer_name: "Entidad Ficticia",
  method: "Concurso de Ofertas",
  value: 1000,
  currency: "PYG",
  rule_score: 12.5,
  tier: "high",
  indicators: [{ flag: "T01", name: "Single bidder" }],
  choices: { closer_look: "Worth a closer look", not_concern: "Not a concern", unsure: "Unsure" },
  decision: null,
  note: null,
  decided_at: null,
  expires_at: null,
};

type Route = (u: URL) => unknown;
let pages: Record<string, unknown[]> = {};

function respond(u: URL): unknown {
  const p = u.pathname;
  if (p === "/v1/meta") return { label: LABEL, attribution: ATTRIBUTION, caveat: CAVEAT, graph_caption: GRAPH_CAPTION };
  if (pages[p]) {
    const cursor = u.searchParams.get("cursor");
    const k = cursor === null ? 0 : Number(cursor);
    const items = pages[p]?.[k] ?? { items: [], next_cursor: null };
    return items;
  }
  if (p === "/v1/buyers" || p === "/v1/tenders" || p === "/v1/suppliers") return { items: [], next_cursor: null };
  if (p.startsWith("/v1/tenders/"))
    return {
      ...tenderRow("ocds-x-1"),
      method_details: "Concurso de Ofertas",
      category: "goods",
      status: "complete",
      deadline: null,
      flags: [{ flag: "T01", name: "Single bidder", status: "fired", evidence: "1 tenderer(s)", value: 1, threshold: 1 }],
      bidders: [{ entity_id: 1, label: "company:80000001-1", won: true, bid_value: null, currency: null }],
      awards: [],
      amendment_ratio: null,
      explanation,
    };
  if (p.endsWith("/graph")) return graph;
  if (p.startsWith("/v1/review/")) return review;
  if (p === "/v1/watch/debarments")
    return { label: LABEL, caveat: WATCH_CAVEAT, items: [{ label: "company:80000001-1", entity_id: 1, sanction_type: "INHA", start_date: "2026-12-01", status: null, first_seen: "2026-12-07T08:00:00+00:00" }] };
  if (p.startsWith("/v1/suppliers/"))
    return {
      entity_id: 1,
      label: "company:80000001-1",
      kind: "company",
      rule_score: 70,
      tier: "high",
      won_tenders: 4,
      share_fired: 0.5,
      reasons: [],
      basis: "wins",
      n_supplier_keys: 1,
      graph: { n_bids: 5, n_wins: 4, n_buyers_won: 1, exclusive_buyer_id: null, exclusive_buyer_name: null, exclusive_share: null, consortium_overlap: 0, loser_pairs: 0, rotation_groups: 1 },
      explanation,
      tenders_link: "/v1/tenders?supplier_id=1",
    };
  throw new Error(`unexpected ${p}`);
}

beforeEach(() => {
  pages = {};
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const route: Route = respond;
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { decision: string; note: string | null };
        return new Response(JSON.stringify({ ...review, ...body, decided_at: "2026-12-07T09:00:00+00:00" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify(route(new URL(input, "http://localhost"))), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function at(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

describe("every route", () => {
  for (const path of ["/", "/buyers/B1", "/tenders", "/tenders/ocds-x-1", "/suppliers", "/suppliers/1", "/review/1.2.x", "/watch", "/nowhere"]) {
    it(`shows the risk banner and the attribution on ${path}`, async () => {
      at(path);
      expect(screen.getByTestId("risk-banner").textContent).toBe(LABEL);
      expect(screen.getByTestId("attribution").textContent).toContain(ATTRIBUTION);
      await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
    });
  }
});

describe("RiskScore", () => {
  it("always renders the tier and the label", () => {
    const { container } = render(
      <>
        <RiskScore score={81.25} tier="high" />
        <RiskScore score={null} tier={null} />
      </>,
    );
    const shown = container.querySelectorAll(".risk");
    expect(shown).toHaveLength(2);
    shown.forEach((s) => expect(s.textContent).toContain(SCORE_NOTE));
    expect(shown[0]?.textContent).toContain("81.3");
    expect(shown[0]?.textContent).toContain("high");
    expect(shown[1]?.textContent).toContain("unscored");
  });
});

describe("Load more", () => {
  it("appends the next page by cursor without duplicating rows", async () => {
    pages["/v1/tenders"] = [
      { items: [tenderRow("ocds-a"), tenderRow("ocds-b")], next_cursor: "1" },
      { items: [tenderRow("ocds-b"), tenderRow("ocds-c")], next_cursor: null },
    ];
    at("/tenders");
    await screen.findByText("Provision ocds-b");
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("Provision ocds-c");
    expect(screen.getAllByText(/^Provision ocds-/).map((e) => e.textContent)).toEqual([
      "Provision ocds-a",
      "Provision ocds-b",
      "Provision ocds-c",
    ]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });
});

describe("Explanation", () => {
  it("renders its citations, innocent explanations and the fixed caveat", () => {
    render(<Explanation exp={explanation} />);
    expect(screen.getAllByText("E2: T01 Single bidder").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/one capable supplier/)).toBeTruthy();
    expect(screen.getByTestId("caveat").textContent).toBe(CAVEAT);
  });
});

describe("GraphPanel", () => {
  it("renders the legend and the caption", async () => {
    render(
      <MemoryRouter>
        <GraphPanel entityId={1} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId("graph-caption").textContent).toBe(GRAPH_CAPTION);
    const legend = screen.getByTestId("graph-legend").textContent ?? "";
    for (const k of ["this supplier", "buyer", "co-bidder", "consistent-loser", "rotation-flagged"]) {
      expect(legend).toContain(k);
    }
    await screen.findByTestId("graph-canvas");
  });
});

describe("Review page", () => {
  it("shows the label and question, changes nothing on load, and posts a decision", async () => {
    at("/review/1.2.x");
    expect(await screen.findByText(/not about whether anyone did anything wrong/)).toBeTruthy();
    expect(screen.getByTestId("risk-banner").textContent).toBe(LABEL);
    const calls = () => vi.mocked(fetch).mock.calls.filter(([, i]) => (i as RequestInit | undefined)?.method === "POST");
    expect(calls()).toHaveLength(0);
    expect(screen.queryByText(/confirm/i)).toBeNull();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "check dates" } });
    fireEvent.click(screen.getByRole("button", { name: "Worth a closer look" }));
    expect((await screen.findByTestId("saved")).textContent).toContain("Worth a closer look");
    expect(calls()).toHaveLength(1);
    expect(JSON.parse(String((calls()[0]?.[1] as RequestInit).body))).toEqual({ decision: "closer_look", note: "check dates" });
  });
});

describe("Watch page", () => {
  it("lists debarments by tax-ID label with the caveat", async () => {
    at("/watch");
    expect((await screen.findByTestId("watch-caveat")).textContent).toBe(WATCH_CAVEAT);
    expect(screen.getByText("company:80000001-1")).toBeTruthy();
  });
});
