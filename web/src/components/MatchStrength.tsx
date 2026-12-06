import type { SearchHit } from "../types";

const LABELS = ["Very weak match", "Weak match", "Fair match", "Good match", "Strong match"];

/** True when audio scores are present and none of them is a close match (a name match counts as one). */
export function hasNoCloseMatch(results: SearchHit[]): boolean {
  if (results.some((h) => h.bm25_score !== null)) return false;
  const scored = results.filter((h) => h.close_match !== null);
  return scored.length > 0 && !scored.some((h) => h.close_match);
}

/** Four ascending bars; the backend decides how many are lit (`match_level`, 0 to 4). */
export function MatchStrength({ level }: { level: number }) {
  return (
    <span className="sfx-strength" role="img" aria-label={LABELS[level] ?? LABELS[0]}>
      {[0, 1, 2, 3].map((i) => (
        <span key={i} className={i < level ? "sfx-strength-bar on" : "sfx-strength-bar"} />
      ))}
    </span>
  );
}
