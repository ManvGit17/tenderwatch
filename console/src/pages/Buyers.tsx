import { useState } from "react";
import { Link, useParams } from "react-router";
import type { BuyerRow, TenderRow } from "../api/types";
import { LoadMore, TenderTable } from "../components/Tables";
import { usePaged } from "../hooks";

export function Buyers() {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const page = usePaged<BuyerRow>("/v1/buyers", { q: query }, (b) => b.id);
  return (
    <>
      <h1>Buyers</h1>
      <p className="muted">
        Public bodies, ordered by how many of their tenders are in the high tier of the rule score.
      </p>
      <form
        className="search"
        onSubmit={(e) => {
          e.preventDefault();
          setQuery(q);
        }}
      >
        <input
          aria-label="Search buyers"
          placeholder="Search buyer name"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <button type="submit">Search</button>
      </form>
      <table>
        <thead>
          <tr>
            <th>Buyer</th>
            <th className="num">Tenders</th>
            <th className="num">High tier</th>
            <th className="num">Award concentration (HHI)</th>
          </tr>
        </thead>
        <tbody>
          {page.items.map((b) => (
            <tr key={b.id}>
              <td>
                <Link to={`/buyers/${encodeURIComponent(b.id)}`}>{b.name ?? b.id}</Link>
              </td>
              <td className="num">{b.tenders}</td>
              <td className="num">{b.high_tier_tenders}</td>
              <td className="num">{b.hhi === null ? "—" : Math.round(b.hhi).toLocaleString("en-US")}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <LoadMore page={page} what="buyers" />
    </>
  );
}

export function BuyerTenders() {
  const { id = "" } = useParams();
  const page = usePaged<TenderRow>("/v1/tenders", { buyer_id: id }, (t) => t.ocid);
  const name = page.items[0]?.buyer_name ?? id;
  return (
    <>
      <p className="crumbs">
        <Link to="/">Buyers</Link> / {name}
      </p>
      <h1>{name}</h1>
      <p className="muted">This buyer's tenders, highest rule score first.</p>
      <TenderTable page={page} showBuyer={false} />
    </>
  );
}
