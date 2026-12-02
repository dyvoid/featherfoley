import React from "react";

interface EmptyStateProps {
  /** The picture above the title: an icon (28 px) or a spinner. */
  icon: React.ReactNode;
  title: string;
  /** "drop": a dashed frame that says a file can be dropped here (the Studio). */
  variant?: "plain" | "drop";
  className?: string;
  /** Description, actions and hints, centred under the title. */
  children?: React.ReactNode;
  frameProps?: React.HTMLAttributes<HTMLDivElement>;
}

/**
 * The one look for a tab with nothing in it yet (Library first run and startup, the empty
 * Studio): a framed area filling the tab, content centred in it, icon above the title.
 */
export const EmptyState: React.FC<EmptyStateProps> = ({
  icon,
  title,
  variant = "plain",
  className = "",
  children,
  frameProps,
}) => (
  <div {...frameProps} className={`sfx-empty-frame ${variant === "drop" ? "drop" : ""} ${className}`}>
    <div className="ds-empty sfx-empty-body">
      <div className="sfx-empty-icon" aria-hidden="true">
        {icon}
      </div>
      <h2 className="ds-empty-title">{title}</h2>
      {children}
    </div>
  </div>
);
