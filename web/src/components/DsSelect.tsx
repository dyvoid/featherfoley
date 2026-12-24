import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { anchorMoved } from "./anchorMoved";

export interface DsSelectOption {
  value: string;
  label: string;
  hint?: string;
}

interface DsSelectProps {
  value: string;
  options: DsSelectOption[];
  onChange: (value: string) => void;
  disabled?: boolean;
  width?: number | string;
  height?: number | string;
  ariaLabel?: string;
  /** What the closed field shows instead of the picked option's label (a short form). */
  valueLabel?: string;
  /** Which edge of the field the list lines up with; "end" for a field at the window's right. */
  align?: "start" | "end";
}

const POP_MAX_HEIGHT = 260;

export const DsSelect: React.FC<DsSelectProps> = ({
  value,
  options,
  onChange,
  disabled = false,
  width = 160,
  height,
  ariaLabel,
  valueLabel,
  align = "start",
}) => {
  const [open, setOpen] = useState<boolean>(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  // The list is placed against the window, not its parent, so a scrolling or clipping parent
  // (a dialog body) cannot cut it off; it opens upward when there is more room above.
  const [place, setPlace] = useState<React.CSSProperties | null>(null);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) {
      setPlace(null);
      return;
    }
    const r = triggerRef.current.getBoundingClientRect();
    const gap = 6;
    const below = window.innerHeight - r.bottom - gap;
    const above = r.top - gap;
    const up = below < POP_MAX_HEIGHT && above > below;
    setPlace({
      ...(align === "end"
        ? { right: document.documentElement.clientWidth - r.right }
        : { left: r.left }),
      minWidth: r.width,
      maxHeight: Math.max(120, Math.min(POP_MAX_HEIGHT, (up ? above : below) - gap)),
      ...(up ? { bottom: window.innerHeight - r.top, marginBottom: gap, marginTop: 0 } : { top: r.bottom }),
    });
  }, [open, align]);

  const selectedOption =
    options.find((o) => o.value === value) || options[0] || { value: "", label: "" };

  useEffect(() => {
    if (!open) {
      return;
    }
    const handlePointerDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation(); // an open dropdown owns Escape; keep it from the app
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    // A list placed against the window would drift from its field: close when a scroll moves
    // the field or the window resizes.
    const moved = anchorMoved(triggerRef.current!);
    const handleScroll = () => {
      if (moved()) {
        setOpen(false);
      }
    };
    const handleResize = () => setOpen(false);
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("scroll", handleScroll, true);
    window.addEventListener("resize", handleResize);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("scroll", handleScroll, true);
      window.removeEventListener("resize", handleResize);
    };
  }, [open]);

  // Move focus into the list once it is placed, so the arrow keys drive the options.
  useEffect(() => {
    if (!open || !place) {
      return;
    }
    const opts = wrapRef.current?.querySelectorAll<HTMLElement>("[role='option']");
    (wrapRef.current?.querySelector<HTMLElement>(".ds-select-option.sel") ??
      opts?.[0])?.focus();
  }, [open, place]);

  const handleKeyNav = (e: React.KeyboardEvent) => {
    if (!open) {
      return;
    }
    if (e.key === "Tab") {
      setOpen(false);
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) {
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    const opts = Array.from(
      wrapRef.current?.querySelectorAll<HTMLElement>("[role='option']") ?? []
    );
    if (opts.length === 0) {
      return;
    }
    const cur = opts.indexOf(document.activeElement as HTMLElement);
    const next =
      e.key === "Home"
        ? 0
        : e.key === "End"
        ? opts.length - 1
        : e.key === "ArrowDown"
        ? Math.min(opts.length - 1, cur + 1)
        : Math.max(0, cur - 1);
    opts[next].focus();
  };

  return (
    <div
      ref={wrapRef}
      onKeyDown={handleKeyNav}
      style={{
        position: "relative",
        width,
        flexShrink: 0,
        opacity: disabled ? 0.5 : 1,
        pointerEvents: disabled ? "none" : "auto",
      }}
    >
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={() => setOpen((prev) => !prev)}
        className={`ds-select-field ${open ? "open" : ""}`}
        style={{ width: "100%", height: height || undefined }}
      >
        <span
          style={{
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {valueLabel ?? selectedOption.label}
        </span>
        <ChevronDown className="ds-select-chev" size={14} />
      </button>

      {open && place && (
        <div
          role="listbox"
          className="ds-select-pop"
          style={{
            position: "fixed",
            zIndex: 60,
            overflowY: "auto",
            ...place,
          }}
        >
          {options.map((opt) => {
            const isSel = opt.value === value;
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={isSel}
                onClick={() => {
                  onChange(opt.value);
                  setOpen(false);
                  triggerRef.current?.focus();
                }}
                className={`ds-select-option ${isSel ? "sel" : ""}`}
              >
                <span
                  style={{
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {opt.label}
                </span>
                {opt.hint && <span className="ds-select-hint">{opt.hint}</span>}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
