import type { Citation, ExplanationOut } from "../api/types";

function Chip({ c }: { c: Citation }) {
  return (
    <span className="chip" title={c.name ?? c.id}>
      {c.id}
      {c.flag ? `: ${c.flag} ${c.name ?? ""}` : ""}
    </span>
  );
}

function Chips({ cs }: { cs: Citation[] }) {
  return (
    <>
      {cs.map((c) => (
        <Chip key={c.id} c={c} />
      ))}
    </>
  );
}

/** A stored explanation, re-validated by the API on read, with its citations and fixed caveat. */
export function Explanation({ exp }: { exp: ExplanationOut }) {
  return (
    <section className="explanation" data-testid="explanation">
      <h2>Why this was flagged for review</h2>
      <p className="muted">
        <em>{exp.framing}</em> ·{" "}
        {exp.source === "model"
          ? `model text (${exp.model ?? "model"}), checked by the validator on every read`
          : "template text built from the evidence"}
      </p>
      <p>
        {exp.summary} <Chips cs={exp.summary_cites} />
      </p>
      <ul>
        {exp.points.map((p, i) => (
          <li key={i}>
            {p.text} <Chips cs={p.cites} />
          </li>
        ))}
      </ul>
      <h3>Possible innocent explanations</h3>
      <ul>
        {exp.innocent.map((i, k) => (
          <li key={k}>
            <Chip c={i.cite} /> {i.text}
          </li>
        ))}
      </ul>
      <details>
        <summary>Evidence items</summary>
        <ul className="evidence">
          {exp.evidence.map((e) => (
            <li key={e.id}>
              <b>{e.id}</b> {e.flag ? `${e.flag} ${e.name ?? ""}: ` : ""}
              {e.facts}
            </li>
          ))}
        </ul>
      </details>
      <blockquote className="caveat" data-testid="caveat">
        {exp.caveat}
      </blockquote>
    </section>
  );
}
