import React from "react";
import { X } from "lucide-react";

interface ErrorToastProps {
  /** "What failed: why", e.g. "Render failed: Array buffer allocation failed". */
  message: string;
  onDismiss: () => void;
}

/** Split "Render failed: reason" into a title and a message; a plain sentence is the title. */
function parts(message: string): [string, string] {
  const at = message.indexOf(": ");
  return at > 0 && at <= 48 ? [message.slice(0, at), message.slice(at + 2)] : [message, ""];
}

/**
 * An error, as the kit's toast: a danger dot, what failed, why, and a close button. It stays
 * until it is dismissed or replaced, so an error is never missed.
 */
export const ErrorToast: React.FC<ErrorToastProps> = ({ message, onDismiss }) => {
  const [title, detail] = parts(message);
  return (
    <div className="sfx-toast-host sfx-error-toast-host">
      <div className="ds-toast sfx-error-toast" role="alert">
        <span className="ds-toast-dot danger" aria-hidden="true" />
        <div className="ds-toast-body">
          <span className="ds-toast-title">{title}</span>
          {detail && <span className="ds-toast-msg">{detail}</span>}
        </div>
        <button
          type="button"
          className="ds-toast-close"
          aria-label="Dismiss error"
          title="Dismiss"
          onClick={onDismiss}
        >
          <X size={14} />
        </button>
      </div>
    </div>
  );
};
