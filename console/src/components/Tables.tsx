import { Link } from "react-router";
import type { SupplierRow, TenderRow } from "../api/types";
import type { Paged } from "../hooks";
import { money } from "../text";
import { Failed } from "./Layout";
import { RiskScore } from "./RiskScore";

export function LoadMore<T>({ page, what }: { page: Paged<T>; what: string }) {
  return (
    <div className="more">
      {page.error && <Failed error={page.error} />}
      <span className="muted">
        {page.items.length} {what} shown
      </span>
      {page.hasMore && (
        <button type="button" onClick={page.loadMore} disabled={page.loading}>
          {page.loading ? "Loading…" : "Load more"}
        </button>
      )}
    </div>
  );
}

export function TenderTable({ page, showBuyer = true }: { page: Paged<TenderRow>; showBuyer?: boolean }) {
  return (
    <>
      <table>
        <thead>
          <tr>
            <th>Score</th>
            <th>Tender</th>
            {showBuyer && <th>Buyer</th>}
            <th>Method</th>
            <th className="num">Value</th>
            <th>Top indicators</th>
          </tr>
        </thead>
        <tbody>
          {page.items.map((t) => (
            <tr key={t.ocid}>
              <td>
                <RiskScore score={t.rule_score} tier={t.tier} />
              </td>
              <td>
                <Link to={`/tenders/${encodeURIComponent(t.ocid)}`}>{t.title ?? t.ocid}</Link>
                <div className="muted mono">{t.ocid}</div>
              </td>
              {showBuyer && (
                <td>
                  {t.buyer_id ? (
                    <Link to={`/buyers/${encodeURIComponent(t.buyer_id)}`}>{t.buyer_name ?? t.buyer_id}</Link>
                  ) : (
                    "—"
                  )}
                </td>
              )}
              <td>{t.method ?? "—"}</td>
              <td className="num">{money(t.value, t.currency)}</td>
              <td>
                {t.reasons.slice(0, 3).map((r) => (
                  <span key={r.flag} className="chip" title={r.name}>
                    {r.flag} {r.name}
                  </span>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <LoadMore page={page} what="tenders" />
    </>
  );
}

export function SupplierTable({ page }: { page: Paged<SupplierRow> }) {
  return (
    <>
      <table>
        <thead>
          <tr>
            <th>Score</th>
            <th>Supplier (tax ID)</th>
            <th className="num">Won tenders</th>
            <th className="num">Share with an indicator</th>
            <th>Indicators</th>
          </tr>
        </thead>
        <tbody>
          {page.items.map((s) => (
            <tr key={s.entity_id}>
              <td>
                <RiskScore score={s.rule_score} tier={s.tier} />
              </td>
              <td>
                <Link to={`/suppliers/${s.entity_id}`} className="mono">
                  {s.label}
                </Link>
              </td>
              <td className="num">{s.won_tenders}</td>
              <td className="num">{s.share_fired === null ? "—" : `${Math.round(s.share_fired * 100)}%`}</td>
              <td>
                {s.reasons.slice(0, 3).map((r) => (
                  <span key={r.flag} className="chip" title={r.name}>
                    {r.flag} {r.n_fired}/{r.n_tenders}
                  </span>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <LoadMore page={page} what="suppliers" />
    </>
  );
}
