/**
 * A module card's Presets menu (ADR 0022): the module's named settings from the registry, in the
 * card header between the title and the switch. Picking one sets every parameter at once. The
 * trigger shows the preset the settings still match, and "Presets" once they differ from all.
 */

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import { resolveSchema, type ModuleDef, type ModulePreset } from "./registry";
import { focusMenu, menuKeyDown, usePopup } from "./usePopup";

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

  const close = useCallback(() => setOpen(false), []);
  usePopup(open, close, { wrap: wrapRef, trigger: triggerRef, popup: menuRef });
  useEffect(() => {
    if (open) {
      focusMenu(menuRef.current);
    }
  }, [open]);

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
          onKeyDown={(e) => menuKeyDown(e, menuRef.current, triggerRef.current, close)}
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
