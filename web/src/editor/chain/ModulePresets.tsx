/**
 * A module card's Presets menu (ADR 0022): the module's named settings from the registry, in the
 * card header between the title and the switch. Picking one sets every parameter at once. The
 * trigger shows the preset the settings still match, and "Presets" once they differ from all.
 */

import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import { anchorMoved } from "../../components/anchorMoved";
import { resolveSchema, type ModuleDef, type ModulePreset } from "./registry";

/** Numbers equal up to float noise; objects and arrays compared key by key. */
function sameValue(a: unknown, b: unknown): boolean {
  if (typeof a === "number" && typeof b === "number") {
    return Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
  }
  if (a && b && typeof a === "object" && typeof b === "object") {
    const ka = Object.keys(a);
    const kb = Object.keys(b);
    return (
      ka.length === kb.length &&
      ka.every((k) => sameValue((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k]))
    );
  }
  return a === b;
}

/** The preset whose settings the module's parameters still equal, if any. */
export function matchingPreset(
  def: ModuleDef,
  params: Record<string, unknown>
): ModulePreset | undefined {
  const current: Record<string, unknown> = {};
  for (const [k, raw] of Object.entries(def.params.properties)) {
    const fallback = resolveSchema(def, raw).default;
    const v = params[k];
    // A grouped parameter (an EQ band) from an older chain may lack a field: its default fills it.
    current[k] =
      v && fallback && typeof v === "object" && typeof fallback === "object"
        ? { ...(fallback as Record<string, unknown>), ...(v as Record<string, unknown>) }
        : v ?? fallback;
  }
  return def.presets.find((p) => sameValue(p.params, current));
}

interface ModulePresetsProps {
  def: ModuleDef;
  params: Record<string, unknown>;
  /** Replace every parameter with the preset's. */
  onPick: (params: Record<string, unknown>) => void;
}

export const ModulePresets: React.FC<ModulePresetsProps> = ({ def, params, onPick }) => {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const current = matchingPreset(def, params);

  // The menu is fixed to the window, so the card row's overflow cannot clip it on a short
  // panel: below the trigger where it fits, above it otherwise.
  useLayoutEffect(() => {
    const menu = menuRef.current;
    const trigger = triggerRef.current;
    if (!open || !menu || !trigger) {
      return;
    }
    const t = trigger.getBoundingClientRect();
    const h = menu.offsetHeight;
    const gap = 4;
    const below = t.bottom + gap + h <= window.innerHeight - gap;
    menu.style.top = `${below ? t.bottom + gap : Math.max(gap, t.top - gap - h)}px`;
    menu.style.right = `${Math.max(gap, document.documentElement.clientWidth - t.right)}px`;
  }, [open]);

  useEffect(() => {
    if (!open) {
      return;
    }
    const items = Array.from(wrapRef.current?.querySelectorAll<HTMLElement>("[role='menuitem']") ?? []);
    (items.find((el) => el.dataset.current === "true") ?? items[0])?.focus();
    const onPointerDown = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    // A fixed menu would drift from its card when a scroll moves it or the window resizes:
    // close it.
    const moved = anchorMoved(triggerRef.current!);
    const onScroll = () => {
      if (moved()) {
        setOpen(false);
      }
    };
    const onResize = () => setOpen(false);
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
    };
  }, [open]);

  const onMenuKeyDown = (e: React.KeyboardEvent) => {
    const items = Array.from(wrapRef.current?.querySelectorAll<HTMLElement>("[role='menuitem']") ?? []);
    const at = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation(); // an open menu owns Escape; keep it from the Studio
      setOpen(false);
      triggerRef.current?.focus();
    } else if (e.key === "Tab") {
      // From the trigger, so the browser's Tab moves on from there.
      triggerRef.current?.focus();
      setOpen(false);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      e.stopPropagation();
      const step = e.key === "ArrowDown" ? 1 : -1;
      items[(at + step + items.length) % items.length]?.focus();
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      e.stopPropagation();
      items[e.key === "Home" ? 0 : items.length - 1]?.focus();
    }
  };

  return (
    <div ref={wrapRef} className="sfx-preset-menu-wrap">
      <button
        ref={triggerRef}
        type="button"
        className="ds-btn ds-btn-ghost ds-btn-sm sfx-preset-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={current ? `Presets: ${current.name}` : "Presets"}
        title={current ? `Preset: ${current.name}` : `${def.label} presets`}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="sfx-preset-trigger-label">{current?.name ?? "Presets"}</span>
        <ChevronDown size={12} />
      </button>
      {open && (
        <div
          ref={menuRef}
          className="ds-menu sfx-preset-menu"
          role="menu"
          // A press on the menu's padding keeps focus on its item (and Escape with the menu).
          onMouseDown={(e) => e.preventDefault()}
          onBlur={(e) => {
            if (!wrapRef.current?.contains(e.relatedTarget as Node | null) && e.relatedTarget) {
              setOpen(false);
            }
          }}
          aria-label={`${def.label} presets`}
          onKeyDown={onMenuKeyDown}
        >
          {def.presets.map((p) => (
            <button
              key={p.name}
              type="button"
              role="menuitem"
              className="ds-menu-item"
              data-current={p === current}
              onClick={() => {
                onPick(structuredClone(p.params));
                setOpen(false);
                triggerRef.current?.focus();
              }}
            >
              <span className="l">{p.name}</span>
              {p === current && <Check className="sfx-preset-current" aria-hidden="true" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
