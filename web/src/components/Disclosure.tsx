import React, { useId } from "react";
import { ChevronRight } from "lucide-react";

interface DisclosureProps {
  /** What the section holds; also the button's accessible name with the summary. */
  label: string;
  /** The current value in one line, shown while closed (cut with an ellipsis, full text on hover). */
  summary: string;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
  className?: string;
}

/**
 * A row that opens in place. Closed, it shows its label and current value, so a choice is never
 * hidden, only folded. Rows stack in a `.ds-disclosure-group`; each opens on its own.
 * Styled by the kit (`ds-disclosure*` in the vendored components.css); change the look there.
 */
export const Disclosure: React.FC<DisclosureProps> = ({
  label,
  summary,
  open,
  onToggle,
  children,
  className,
}) => {
  const bodyId = useId();
  return (
    <div className={`ds-disclosure ${open ? "open" : ""} ${className ?? ""}`}>
      <button
        type="button"
        className="ds-disclosure-head"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={onToggle}
      >
        <span className="ds-disclosure-label">{label}</span>
        {!open && (
          <span className="ds-disclosure-summary" title={summary}>
            {summary}
          </span>
        )}
        <ChevronRight size={14} className="ds-disclosure-chevron" aria-hidden="true" />
      </button>
      {open && (
        <div id={bodyId} className="ds-disclosure-body">
          {children}
        </div>
      )}
    </div>
  );
};
