import { useState } from "react";
import { useParams } from "react-router";
import type { SupplierDetail as Detail, SupplierRow, TenderRow } from "../api/types";
import { Explanation } from "../components/Explanation";
import { GraphPanel } from "../components/GraphPanel";
import { Failed, Loading } from "../components/Layout";
import { RiskScore } from "../components/RiskScore";
import { SupplierTable, TenderTable } from "../components/Tables";
import { useGet, usePaged } from "../hooks";
import { pct } from "../text";

export function Suppliers() {
  const [tier, setTier] = useState("high");
  const page = usePaged<SupplierRow>("/v1/suppliers", { tier }, (s) => String(s.entity_id));
  return (
    <>
      <h1>Suppliers by rule score</h1>
      <p className="muted">Suppliers with at least one win, scored over the tenders they won.</p>
      <label className="filter">
        Tier{" "}
        <select value={tier} onChange={(e) => setTier(e.target.value)} aria-label="Tier">
          {["", "high", "elevated", "other"].map((t) => (
            <option key={t} value={t}>
              {t === "" ? "all" : t}
            </option>
          ))}
        </select>
      </label>
      <SupplierTable page={page} />
    </>
  );
}

function WonTenders({ entityId }: { entityId: number }) {
  const page = usePaged<TenderRow>("/v1/tenders", { supplier_id: entityId }, (t) => t.ocid);
  return <TenderTable page={page} />;
}

export function SupplierDetail() {
  const { id = "" } = useParams();
  const entityId = Number(id);
  const s = useGet<Detail>(Number.isInteger(entityId) ? `/v1/suppliers/${entityId}` : null);
  if (!Number.isInteger(entityId)) return <Failed error="not a supplier id" />;
  if (s.loading) return <Loading what="supplier" />;
  if (s.error || !s.data) return <Failed error={s.error ?? "not found"} />;
  const d = s.data;
  const g = d.graph;
  return (
    <>
      <h1 className="mono">{d.label}</h1>
      <div className="facts">
        <RiskScore score={d.rule_score} tier={d.tier} />
        <dl>
          <dt>Basis</dt>
          <dd>{d.basis === "wins" ? `${d.won_tenders} won tenders` : "bids only (no wins)"}</dd>
          <dt>Share with an indicator</dt>
          <dd>{pct(d.share_fired)}</dd>
          <dt>Bids / wins</dt>
          <dd>
            {g.n_bids ?? "—"} / {g.n_wins ?? "—"}
          </dd>
          <dt>Buyers won from</dt>
          <dd>{g.n_buyers_won ?? "—"}</dd>
          {g.exclusive_buyer_id && (
            <>
              <dt>G04 all wins from one buyer</dt>
              <dd>
                {g.exclusive_buyer_name ?? g.exclusive_buyer_id} ({pct(g.exclusive_share)} of its awards)
              </dd>
            </>
          )}
          <dt>G03 consistent-loser pairs</dt>
          <dd>{g.loser_pairs}</dd>
          <dt>G02 rotation-flagged groups</dt>
          <dd>{g.rotation_groups}</dd>
          <dt>G05 consortium overlaps</dt>
          <dd>{g.consortium_overlap}</dd>
        </dl>
      </div>
      {d.reasons.length > 0 && (
        <>
          <h2>Indicators on won tenders</h2>
          <ul>
            {d.reasons.map((r) => (
              <li key={r.flag}>
                <b>{r.flag}</b> {r.name}: fired on {r.n_fired} of {r.n_tenders} won tenders
              </li>
            ))}
          </ul>
        </>
      )}
      {d.explanation ? (
        <Explanation exp={d.explanation} />
      ) : (
        <p className="muted">Explanations cover high-tier suppliers only.</p>
      )}
      <GraphPanel entityId={entityId} />
      <h2>Won tenders</h2>
      <WonTenders entityId={entityId} />
    </>
  );
}
