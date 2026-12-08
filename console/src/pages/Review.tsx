import { useState } from "react";
import { Link, useParams } from "react-router";
import { post } from "../api/client";
import type { ReviewIn, ReviewOut } from "../api/types";
import { Failed, Loading } from "../components/Layout";
import { RiskScore } from "../components/RiskScore";
import { useGet } from "../hooks";
import { money } from "../text";

const ORDER: ReviewIn["decision"][] = ["closer_look", "not_concern", "unsure"];
const MAX_NOTE = 500;

/** A review card's page (live API only). Loading it changes nothing; a button records a decision
 * about the indicators, never about anyone's guilt. */
export function Review() {
  const { token = "" } = useParams();
  const path = `/v1/review/${encodeURIComponent(token)}`;
  const loaded = useGet<ReviewOut>(path);
  const [saved, setSaved] = useState<ReviewOut | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (loaded.loading) return <Loading what="review card" />;
  if (loaded.error || !loaded.data)
    return <p className="error">This review link is not valid or has expired.</p>;
  const r = saved ?? loaded.data;

  async function decide(decision: ReviewIn["decision"]) {
    setBusy(true);
    setError(null);
    try {
      setSaved(await post<ReviewOut>(path, { decision, note: note.trim() || null }));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="review">
      <h1>Review: {r.ocid}</h1>
      <p className="question">{r.question}</p>
      <dl className="facts">
        <dt>Title</dt>
        <dd>{r.title ?? "—"}</dd>
        <dt>Buyer</dt>
        <dd>{r.buyer_name ?? "—"}</dd>
        <dt>Method</dt>
        <dd>{r.method ?? "—"}</dd>
        <dt>Value</dt>
        <dd>{money(r.value, r.currency)}</dd>
        <dt>Rule score</dt>
        <dd>
          <RiskScore score={r.rule_score} tier={r.tier} />
        </dd>
      </dl>
      <h2>Indicators that fired</h2>
      <ul>
        {r.indicators.map((i) => (
          <li key={i.flag}>
            {i.flag} {i.name}
          </li>
        ))}
      </ul>
      <p>
        Each indicator has innocent explanations; read them on the{" "}
        <Link to={`/tenders/${encodeURIComponent(r.ocid)}`}>tender page</Link> before deciding.
      </p>
      <label className="note">
        Note (optional, {MAX_NOTE} characters at most)
        <textarea maxLength={MAX_NOTE} value={note} onChange={(e) => setNote(e.target.value)} rows={3} />
      </label>
      <div className="decisions" role="group" aria-label="Decision">
        {ORDER.map((d) => (
          <button key={d} type="button" disabled={busy} aria-pressed={r.decision === d} onClick={() => void decide(d)}>
            {r.choices[d] ?? d}
          </button>
        ))}
      </div>
      {error && <Failed error={error} />}
      {r.decision && (
        <p className="saved" data-testid="saved">
          Recorded: {r.choices[r.decision]} ({r.decided_at}). You can change it until the link expires.
        </p>
      )}
    </section>
  );
}
