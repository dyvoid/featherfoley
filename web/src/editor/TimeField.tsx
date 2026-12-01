import React, { useRef, useState } from "react";

/**
 * Parse a typed time: seconds ("1.25", "1.25s") or milliseconds ("1250ms"). Returns seconds,
 * or null when the text is not a time.
 */
export function parseTimeSeconds(text: string): number | null {
  const m = /^\s*(\d+(?:[.,]\d*)?|[.,]\d+)\s*(ms|s)?\s*$/i.exec(text);
  if (!m) {
    return null;
  }
  const v = Number(m[1].replace(",", "."));
  if (!Number.isFinite(v)) {
    return null;
  }
  return m[2]?.toLowerCase() === "ms" ? v / 1000 : v;
}

interface TimeFieldProps {
  /** Shown before the field, e.g. "IN". */
  label: string;
  /** Accessible name, e.g. "Trim start". */
  ariaLabel: string;
  seconds: number;
  /** "start" / "end" colors the dot like the marker it edits. */
  tone: "start" | "end";
  onCommit: (seconds: number) => void;
}

/**
 * A marker time as an editable pill (Keyboard Contract S21): typing edits a draft that lands on
 * Enter or blur; Escape, or text that is not a time, reverts.
 */
export const TimeField: React.FC<TimeFieldProps> = ({
  label,
  ariaLabel,
  seconds,
  tone,
  onCommit,
}) => {
  const [draft, setDraft] = useState<string | null>(null);
  const cancelled = useRef(false);
  const shown = `${seconds.toFixed(3)}s`;
  const commit = () => {
    if (cancelled.current) {
      cancelled.current = false;
      setDraft(null);
      return;
    }
    if (draft !== null) {
      const v = parseTimeSeconds(draft);
      if (v !== null) {
        onCommit(v);
      }
    }
    setDraft(null);
  };
  return (
    <label className={`sfx-hud-pill sfx-hud-field ${tone}`}>
      <span className="dot" />
      {label}
      <input
        type="text"
        inputMode="decimal"
        spellCheck={false}
        aria-label={ariaLabel}
        className="sfx-hud-input ds-tnum"
        value={draft ?? shown}
        size={8}
        onFocus={(e) => {
          setDraft(shown);
          e.currentTarget.select();
        }}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            e.currentTarget.blur(); // commits
          } else if (e.key === "Escape") {
            cancelled.current = true; // the Studio blurs text fields on Escape
          }
        }}
        onBlur={commit}
      />
    </label>
  );
};
