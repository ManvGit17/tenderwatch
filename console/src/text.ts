// Fixed wording shown on every screen. The API sends the same strings in /v1/meta; these are the
// fallback so the label is never missing, even while meta loads or if it fails.
export const LABEL = "Risk indicators for analyst review — not a finding of wrongdoing";
export const ATTRIBUTION =
  "© DNCP Paraguay, CC BY 4.0, transformed by TenderWatch. DNCP does not endorse this project.";
export const GRAPH_CAPTION =
  "Co-bidding is common in small markets; a link is not evidence of coordination.";
export const SCORE_NOTE = "risk indicator, not a finding of wrongdoing";

export function money(v: number | null | undefined, currency?: string | null): string {
  if (v === null || v === undefined) return "—";
  return `${v.toLocaleString("en-US", { maximumFractionDigits: 0 })} ${currency ?? ""}`.trim();
}

export function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`;
}
