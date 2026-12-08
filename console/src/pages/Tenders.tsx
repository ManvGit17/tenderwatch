import { useState } from "react";
import { Link, useParams } from "react-router";
import type { TenderDetail as Detail, TenderRow } from "../api/types";
import { Explanation } from "../components/Explanation";
import { Failed, Loading } from "../components/Layout";
import { RiskScore } from "../components/RiskScore";
import { TenderTable } from "../components/Tables";
import { useGet, usePaged } from "../hooks";
import { money, pct } from "../text";

const TIERS = ["", "high", "elevated", "other", "low_coverage"];

export function Tenders() {
  const [tier, setTier] = useState("high");
  const page = usePaged<TenderRow>("/v1/tenders", { tier }, (t) => t.ocid);
  return (
    <>
      <h1>Tenders by rule score</h1>
      <label className="filter">
        Tier{" "}
        <select value={tier} onChange={(e) => setTier(e.target.value)} aria-label="Tier">
          {TIERS.map((t) => (
            <option key={t} value={t}>
              {t === "" ? "all" : t.replace("_", " ")}
            </option>
          ))}
        </select>
      </label>
      <TenderTable page={page} />
    </>
  );
}

export function TenderDetail() {
  const { ocid = "" } = useParams();
  const t = useGet<Detail>(`/v1/tenders/${encodeURIComponent(ocid)}`);
  if (t.loading) return <Loading what="tender" />;
  if (t.error || !t.data) return <Failed error={t.error ?? "not found"} />;
  const d = t.data;
  return (
    <>
      <p className="crumbs">
        {d.buyer_id && (
          <>
            <Link to={`/buyers/${encodeURIComponent(d.buyer_id)}`}>{d.buyer_name ?? d.buyer_id}</Link> /{" "}
          </>
        )}
        <span className="mono">{d.ocid}</span>
      </p>
      <h1>{d.title ?? d.ocid}</h1>
      <div className="facts">
        <RiskScore score={d.rule_score} tier={d.tier} />
        <dl>
          <dt>Indicators fired</dt>
          <dd>{d.n_fired ?? "—"} of 13</dd>
          <dt>Coverage</dt>
          <dd>{pct(d.coverage)}</dd>
          <dt>Method</dt>
          <dd>{d.method_details ?? d.method ?? "—"}</dd>
          <dt>Estimated value</dt>
          <dd>{money(d.value, d.currency)}</dd>
          <dt>Published</dt>
          <dd>{d.published ?? "—"}</dd>
          <dt>Deadline</dt>
          <dd>{d.deadline ?? "—"}</dd>
          <dt>Status</dt>
          <dd>{d.status ?? "—"}</dd>
          <dt>Amendments / contract value</dt>
          <dd>{pct(d.amendment_ratio)}</dd>
        </dl>
      </div>

      {d.explanation ? (
        <Explanation exp={d.explanation} />
      ) : (
        <p className="muted">Explanations cover high-tier tenders only.</p>
      )}

      <h2>All 13 indicators</h2>
      <table>
        <thead>
          <tr>
            <th>Flag</th>
            <th>Status</th>
            <th>Evidence</th>
          </tr>
        </thead>
        <tbody>
          {d.flags.map((f) => (
            <tr key={f.flag} className={`flag-${f.status.replace(" ", "-")}`}>
              <td>
                <b>{f.flag}</b> {f.name}
              </td>
              <td>{f.status}</td>
              <td>{f.evidence ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Bidders</h2>
      <table>
        <thead>
          <tr>
            <th>Supplier (tax ID)</th>
            <th>Outcome</th>
            <th className="num">Bid</th>
          </tr>
        </thead>
        <tbody>
          {d.bidders.map((b) => (
            <tr key={`${b.entity_id}-${b.label}`}>
              <td>
                <Link to={`/suppliers/${b.entity_id}`} className="mono">
                  {b.label}
                </Link>
              </td>
              <td>{b.won ? "won" : "did not win"}</td>
              <td className="num">{money(b.bid_value, b.currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Awards</h2>
      <table>
        <thead>
          <tr>
            <th>#</th>
            <th>Status</th>
            <th>Date</th>
            <th className="num">Value</th>
            <th>Suppliers</th>
          </tr>
        </thead>
        <tbody>
          {d.awards.map((a) => (
            <tr key={a.n}>
              <td>{a.n}</td>
              <td>{a.status ?? "—"}</td>
              <td>{a.date ?? "—"}</td>
              <td className="num">{money(a.value, a.currency)}</td>
              <td>
                {a.suppliers.map((s) => (
                  <Link key={s.label} to={`/suppliers/${s.entity_id}`} className="mono chip">
                    {s.label}
                  </Link>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
