import React from "react";
import { CircleHelp } from "lucide-react";

export const LabelWithTip: React.FC<{ label: string; tip: string }> = ({
  label,
  tip,
}) => (
  <span className="sfx-rack-label sfx-label-with-tip">
    <span>{label}</span>
    <span className="ds-helptip" tabIndex={0} aria-label={tip}>
      <CircleHelp size={11} className="ds-helptip-icon" />
      <span className="ds-helptip-bubble">{tip}</span>
    </span>
  </span>
);
