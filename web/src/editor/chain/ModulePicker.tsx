import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";
import { Tip } from "../../components/Tip";
import { moduleIcon } from "./moduleIcons";
import type { ModuleDef } from "./registry";

/** Controls whose own Escape handling (revert, blur) comes first. */
const FIELD_OR_TOGGLE =
  "input, textarea, select, [contenteditable='true'], [role='checkbox'], [role='switch'], [role='radio']";

interface ModulePickerProps {
  /** The picker's element id, for Add module's aria-controls. */
  id: string;
  defs: readonly ModuleDef[];
  /** The registry's categories in display order: one column each (empty ones are left out). */
  categories: readonly string[];
  /** Where a pick lands, e.g. "after EQ". */
  landing: string;
  /** Add this module; `byKeyboard` is true for Enter, false for a click. */
  onPick: (def: ModuleDef, byKeyboard: boolean) => void;
  /** Escape: close without adding. */
  onCancel: () => void;
}

/**
 * "Add module": the kit's command palette (ds-cmd), shown in place of the chain's cards. A
 * search line, then one column per category.
 *
 * Keyboard and mouse never share state. The keyboard owns the highlight (`.active`): typing
 * highlights the first match, Up / Down move it, Enter adds it; focus stays in the search box
 * (a combobox with aria-activedescendant). The mouse only gets the kit's hover, and a click
 * adds. Each row's description is a Tip at its end, like every other help text.
 */
export const ModulePicker: React.FC<ModulePickerProps> = ({
  id,
  defs,
  categories,
  landing,
  onPick,
  onCancel,
}) => {
  const uid = useId();
  const root = useRef<HTMLElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  /** Index into `shown` of the keyboard highlight; -1 until a key sets it. */
  const [active, setActive] = useState(-1);

  const columns = useMemo(() => {
    const q = query.trim().toLowerCase();
    return categories
      .map((category) => ({
        category,
        defs: defs.filter((d) => d.category === category && d.label.toLowerCase().includes(q)),
      }))
      .filter((c) => c.defs.length > 0);
  }, [defs, categories, query]);
  /** Every shown module in arrow-key order: column by column, top to bottom. */
  const shown = useMemo(() => columns.flatMap((c) => c.defs), [columns]);
  const current: ModuleDef | undefined = shown[active];
  const optionId = (d: ModuleDef) => `${uid}-opt-${d.type}`;

  useEffect(() => search.current?.focus(), []);

  // The highlighted row stays in view when the columns wrap past the panel's height.
  useEffect(() => {
    if (current) {
      document.getElementById(optionId(current))?.scrollIntoView({ block: "nearest" });
    }
  }, [current]);

  // Escape closes the picker wherever focus is (also after a click on blank space or on the
  // module list), before anything else acts on it. Left alone: a modal dialog above the
  // Studio, a text field or toggle outside the picker (its own Escape reverts or blurs it; the
  // next Escape closes the picker), and the hidden Studio while another tab shows.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target instanceof Element ? e.target : null;
      const ownedElsewhere =
        target?.closest("[role='dialog']") ||
        // A modal above the Studio owns Escape even when focus fell to the page (a click on
        // its scrim or chrome): D3.
        document.querySelector(".sfx-tabpanel:not([hidden]) [aria-modal='true']") ||
        (target?.closest(FIELD_OR_TOGGLE) && !root.current?.contains(target));
      if (e.key !== "Escape" || ownedElsewhere || !root.current?.offsetParent) {
        return;
      }
      e.preventDefault();
      e.stopPropagation();
      onCancel();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onCancel]);

  const onSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = shown.length;
      if (n > 0) {
        const down = e.key === "ArrowDown";
        setActive((i) => (down ? (i + 1) % n : i <= 0 ? n - 1 : i - 1));
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (current && !e.repeat && !e.nativeEvent.isComposing) {
        onPick(current, true);
      }
    }
  };

  return (
    <section ref={root} id={id} className="ds-cmd sfx-picker" aria-label="Add module">
      <div className="ds-cmd-query">
        <Search className="sfx-picker-search-icon" aria-hidden="true" />
        <input
          ref={search}
          className="ds-cmd-input"
          role="combobox"
          aria-label="Search modules"
          aria-expanded="true"
          aria-controls={`${uid}-list`}
          aria-activedescendant={current ? optionId(current) : undefined}
          placeholder="Search modules"
          autoComplete="off"
          spellCheck={false}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          onKeyDown={onSearchKey}
        />
        <span className="ds-cmd-hint">Adds {landing}</span>
        <kbd className="ds-cmd-esc">ESC</kbd>
      </div>
      <div id={`${uid}-list`} className="ds-cmd-list sfx-picker-columns" role="listbox" aria-label="Modules">
        {columns.map((col) => (
          <div
            key={col.category}
            className="ds-cmd-group"
            role="group"
            aria-labelledby={`${uid}-cat-${col.category}`}
          >
            <span id={`${uid}-cat-${col.category}`} className="ds-cmd-header">
              {col.category}
            </span>
            {col.defs.map((d) => {
              const Icon = moduleIcon(d.type);
              return (
                <div
                  key={d.type}
                  id={optionId(d)}
                  role="option"
                  aria-selected={d === current}
                  aria-label={d.label}
                  className={`ds-cmd-item ${d === current ? "active" : ""}`}
                  onClick={(e) => {
                    // The help icon explains the module; only the rest of the row adds it.
                    if (!(e.target as Element).closest(".sfx-tip-wrap")) {
                      onPick(d, false);
                    }
                  }}
                >
                  <Icon aria-hidden="true" />
                  <span className="l">{d.label}</span>
                  <Tip text={d.description} label={d.label} />
                </div>
              );
            })}
          </div>
        ))}
        {shown.length === 0 && <p className="sfx-picker-empty">No module matches.</p>}
      </div>
    </section>
  );
};
