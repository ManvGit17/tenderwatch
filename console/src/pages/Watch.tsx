import { Link } from "react-router";
import type { DebarmentPage } from "../api/types";
import { Failed, Loading } from "../components/Layout";
import { useGet } from "../hooks";

/** Debarments seen by the daily watch that match a supplier in the live data (live API only). */
export function Watch() {
  const page = useGet<DebarmentPage>("/v1/watch/debarments");
  if (page.loading) return <Loading what="debarments" />;
  if (page.error || !page.data) return <Failed error={page.error ?? "no data"} />;
  return (
    <section>
      <h1>Watch: debarments matching suppliers in the live data</h1>
      <p className="caveat" data-testid="watch-caveat">
        {page.data.caveat}
      </p>
      {page.data.items.length === 0 ? (
        <p className="muted">No matching debarments seen yet.</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Supplier</th>
              <th>Start</th>
              <th>Status</th>
              <th>First seen</th>
            </tr>
          </thead>
          <tbody>
            {page.data.items.map((d, i) => (
              <tr key={`${d.label}-${d.start_date}-${i}`}>
                <td>{d.entity_id ? <Link to={`/suppliers/${d.entity_id}`}>{d.label}</Link> : d.label}</td>
                <td>{d.start_date ?? "—"}</td>
                <td>{d.status ?? "—"}</td>
                <td>{d.first_seen.slice(0, 10)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
