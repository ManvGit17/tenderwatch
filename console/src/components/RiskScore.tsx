import { SCORE_NOTE } from "../text";

/** The only way a score is shown: always with its tier and the risk-indicator wording. */
export function RiskScore({ score, tier }: { score: number | null | undefined; tier: string | null | undefined }) {
  const t = tier ?? "unscored";
  return (
    <span className={`risk tier-${t}`} title={SCORE_NOTE}>
      <b>{score === null || score === undefined ? "—" : score.toFixed(1)}</b>
      <span className="tier">{t.replace("_", " ")}</span>
      <small className="risk-note">{SCORE_NOTE}</small>
    </span>
  );
}
