import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CircleHelp } from "lucide-react";

/**
 * A help icon whose explanation shows on hover or keyboard focus. The bubble is drawn in the
 * page body at a fixed position, so scrolling or clipping containers (the chain's cards) don't
 * cut it off. Same look as LabelWithTip's bubble. With `children`, they are what the bubble
 * explains (a readout) in place of the icon. Escape hides an open bubble and goes on to do
 * whatever else it does there.
 */
export const Tip: React.FC<{
  text: string;
  label?: string;
  className?: string;
  children?: React.ReactNode;
}> = ({ text, label, className, children }) => {
  const anchor = useRef<HTMLSpanElement>(null);
  const bubble = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);

  useLayoutEffect(() => {
    if (!open || !anchor.current || !bubble.current) {
      return;
    }
    const a = anchor.current.getBoundingClientRect();
    const b = bubble.current.getBoundingClientRect();
    const margin = 8;
    const left = Math.max(margin, Math.min(a.left, window.innerWidth - b.width - margin));
    // Above the icon when there is room, else below it.
    const top = a.top - b.height - 7 >= margin ? a.top - b.height - 7 : a.bottom + 7;
    setPos({ left, top });
  }, [open]);

  useEffect(() => {
    if (!open) {
      return;
    }
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === "Escape") {
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open]);

  return (
    <span
      ref={anchor}
      className={className ?? "sfx-tip-wrap"}
      tabIndex={0}
      role="img"
      aria-label={label ? `${label}: ${text}` : text}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
    >
      {children ?? <CircleHelp size={11} className="sfx-tip-icon" />}
      {open &&
        createPortal(
          <span
            ref={bubble}
            role="tooltip"
            className="sfx-tip-bubble sfx-tip-floating"
            style={pos ? { left: pos.left, top: pos.top } : { visibility: "hidden" }}
          >
            {text}
          </span>,
          document.body
        )}
    </span>
  );
};
