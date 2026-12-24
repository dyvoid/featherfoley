import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { GripVertical, PanelLeftClose, PanelLeftOpen, Plus, X } from "lucide-react";
import type { FxModuleInfo, FxOutputInfo } from "../audio/fxClient";
import { CARDS, type CardProps } from "./cards";
import { hasStrip, MixStrip } from "./cards/MixStrip";
import { ModuleControls } from "./ModuleControls";
import { moduleIcon } from "./moduleIcons";
import { ModulePicker } from "./ModulePicker";
import { ModulePresets } from "./ModulePresets";
import { OutputChannels } from "./OutputChannels";
import { OutputStrip } from "./OutputStrip";
import type { OutputScale } from "./outputScale";
import {
  newModuleId,
  type ChainAction,
  type ChainDoc,
  type ChainModule,
} from "./model";
import type { ModuleDef, MonoModeOption } from "./registry";

/** The pinned last row of the list: the chain's result and its fader. */
export const OUTPUT_ID = "output";

export interface ChainPanelProps {
  doc: ChainDoc;
  defs: readonly ModuleDef[] | null;
  /** The module picker's categories in display order. */
  categories: readonly string[];
  registryError: string;
  /** Apply an edit; edits with the same `key` in quick succession are one undo step. */
  dispatch: (action: ChainAction, key?: string) => void;
  /** Bypass the whole chain, or turn it back on (B does the same). */
  onToggleBypass: () => void;
  /** A module id, or OUTPUT_ID. */
  selected: string;
  onSelect: (id: string) => void;
  collapsed: ReadonlySet<string>;
  onToggleCollapsed: (id: string) => void;
  /** The body of a module whose controls are hand-built (the EQ), or null for generated ones. */
  customBody: (m: ChainModule) => React.ReactNode | null;
  /** Extra header content of a hand-built card, between its title and its switch, or null. */
  customHead?: (m: ChainModule) => React.ReactNode | null;
  /** What each module reported in the last render, by module id. */
  info: Record<string, FxModuleInfo>;
  /** Length (s) of the sound the chain works on (the trimmed region). */
  inputSeconds: number;
  /** Peak of the rendered output (dBFS), shown as text and as a tick on the meter. */
  peakDbfs: number;
  /** The transport's live meter taps (null before anything played), and what is playing. */
  getMeters: () => readonly AnalyserNode[] | null;
  channels: number;
  /** Channels of the source (the Output's channel switch is disabled for a mono one). */
  sourceChannels: number;
  /** The Output's channel modes from the backend, and what its last render reported. */
  monoModes: readonly MonoModeOption[];
  outputInfo: FxOutputInfo;
  playing: boolean;
  /** The Output fader's scale on the backend's range; null until the registry has loaded. */
  outputScale: OutputScale | null;
}

const reduceMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

function scrollIntoViewNearest(el: Element | null): void {
  el?.scrollIntoView({
    block: "nearest",
    inline: "nearest",
    behavior: reduceMotion() ? "auto" : "smooth",
  });
}

const Switch: React.FC<{ on: boolean; label: string; onToggle: () => void }> = ({
  on,
  label,
  onToggle,
}) => (
  <button
    type="button"
    role="switch"
    aria-checked={on}
    aria-label={label}
    title={on ? "On (click to bypass)" : "Bypassed (click to turn on)"}
    className="ds-switch-item sfx-chain-switch"
    onClick={(e) => {
      e.stopPropagation();
      onToggle();
    }}
  >
    <span className={`ds-switch-track ${on ? "on" : ""}`}>
      <span className="ds-switch-thumb" />
    </span>
  </button>
);

export const ChainPanel: React.FC<ChainPanelProps> = ({
  doc,
  defs,
  categories,
  registryError,
  dispatch,
  onToggleBypass,
  selected,
  onSelect,
  collapsed,
  onToggleCollapsed,
  customBody,
  customHead,
  peakDbfs,
  info,
  inputSeconds,
  getMeters,
  channels,
  sourceChannels,
  monoModes,
  outputInfo,
  playing,
  outputScale,
}) => {
  const listRef = useRef<HTMLUListElement>(null);
  const rowRef = useRef<HTMLDivElement>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [dropAt, setDropAt] = useState<number | null>(null);
  /** The module picker shows in place of the cards (which stay mounted, hidden). */
  const [picking, setPicking] = useState(false);
  const addButton = useRef<HTMLButtonElement>(null);
  const pickerId = useId();
  const defOf = (type: string) => defs?.find((d) => d.type === type);
  const labelOf = (m: ChainModule) => defOf(m.type)?.label ?? m.type;

  // The selected module's card and row stay in view (also after adding one).
  useEffect(() => {
    const id = CSS.escape(selected);
    scrollIntoViewNearest(rowRef.current?.querySelector(`[data-module-card="${id}"]`) ?? null);
    scrollIntoViewNearest(listRef.current?.querySelector(`[data-module-row="${id}"]`) ?? null);
  }, [selected, doc.modules.length]);

  // A card that was just expanded scrolls into view whole: it grows from a narrow strip and
  // would otherwise run off the edge of the chain.
  const prevCollapsed = useRef(collapsed);
  useEffect(() => {
    const prev = prevCollapsed.current;
    prevCollapsed.current = collapsed;
    for (const id of prev) {
      if (!collapsed.has(id)) {
        scrollIntoViewNearest(
          rowRef.current?.querySelector(`[data-module-card="${CSS.escape(id)}"]`) ?? null
        );
      }
    }
  }, [collapsed]);

  // A vertical wheel over the chain scrolls it sideways (knobs take the wheel themselves).
  useEffect(() => {
    const row = rowRef.current;
    if (!row) {
      return;
    }
    const onWheel = (e: WheelEvent) => {
      if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && row.scrollWidth > row.clientWidth) {
        e.preventDefault();
        row.scrollLeft += e.deltaY;
      }
    };
    row.addEventListener("wheel", onWheel, { passive: false });
    return () => row.removeEventListener("wheel", onWheel);
  }, []);

  const add = (def: ModuleDef): string => {
    const id = newModuleId(doc, def.type);
    const after = selected === OUTPUT_ID ? null : selected;
    dispatch({ kind: "add", def, after, id });
    onSelect(id);
    return id;
  };
  const cancelPicking = useCallback(() => {
    setPicking(false);
    addButton.current?.focus();
  }, []);
  const remove = (id: string, moveFocus: boolean) => {
    const i = doc.modules.findIndex((m) => m.id === id);
    const next = doc.modules[i + 1] ?? doc.modules[i - 1];
    dispatch({ kind: "remove", id });
    onSelect(next?.id ?? OUTPUT_ID);
    if (moveFocus) {
      requestAnimationFrame(() => {
        const sel = next ? `[data-module-row="${CSS.escape(next.id)}"] .sfx-chain-row-name` : ".sfx-chain-output-row";
        listRef.current?.parentElement?.querySelector<HTMLElement>(sel)?.focus();
      });
    }
  };
  const focusRow = (id: string) =>
    requestAnimationFrame(() =>
      listRef.current
        ?.querySelector<HTMLElement>(`[data-module-row="${CSS.escape(id)}"] .sfx-chain-row-name`)
        ?.focus()
    );

  /** The slot (0..n) a pointer at `y` is nearest to, from the rows' midpoints. */
  const slotAt = (y: number): number => {
    const rows = listRef.current?.querySelectorAll<HTMLElement>("[data-module-row]") ?? [];
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i].getBoundingClientRect();
      if (y < r.top + r.height / 2) {
        return i;
      }
    }
    return rows.length;
  };
  /** Moves the dragged module so it lands before slot `slot` (0..n), then ends the drag. */
  const dropDragged = (slot: number) => {
    const from = doc.modules.findIndex((x) => x.id === dragId);
    if (dragId && from >= 0) {
      dispatch({ kind: "move", id: dragId, to: from < slot ? slot - 1 : slot });
    }
    setDragId(null);
    setDropAt(null);
  };
  const onRowKey = (e: React.KeyboardEvent, m: ChainModule, i: number) => {
    const ids = doc.modules.map((x) => x.id);
    if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      e.preventDefault();
      e.stopPropagation();
      const to = i + (e.key === "ArrowUp" ? -1 : 1);
      if (to >= 0 && to < ids.length) {
        dispatch({ kind: "move", id: m.id, to });
        focusRow(m.id);
      }
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey) {
      return;
    }
    if (e.key === "ArrowUp" || e.key === "ArrowDown") {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "ArrowDown" && i === ids.length - 1) {
        onSelect(OUTPUT_ID);
        listRef.current?.parentElement?.querySelector<HTMLElement>(".sfx-chain-output-row")?.focus();
        return;
      }
      const to = Math.max(0, Math.min(ids.length - 1, i + (e.key === "ArrowUp" ? -1 : 1)));
      onSelect(ids[to]);
      focusRow(ids[to]);
    } else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      e.stopPropagation();
      remove(m.id, true);
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onSelect(OUTPUT_ID);
      listRef.current?.parentElement?.querySelector<HTMLElement>(".sfx-chain-output-row")?.focus();
    }
  };

  const outputSelected = selected === OUTPUT_ID;
  const selectedModule = doc.modules.find((m) => m.id === selected);

  return (
    <div className={`sfx-chain ${doc.bypassed ? "chain-bypassed" : ""}`}>
      <aside className="sfx-chain-list" aria-label="Chain">
        <button
          ref={addButton}
          type="button"
          className="ds-btn ds-btn-secondary ds-btn-sm sfx-chain-add"
          aria-expanded={picking}
          aria-controls={picking ? pickerId : undefined}
          disabled={!defs}
          title={registryError || "Add a module after the selected one"}
          onClick={() => setPicking((p) => !p)}
        >
          <Plus size={14} />
          Add module
        </button>
        {doc.modules.length > 0 && (
          // The chain's own switch: every module off at once, each keeping its own switch.
          <button
            type="button"
            role="switch"
            aria-checked={!doc.bypassed}
            aria-label="All modules on"
            className="ds-switch-item sfx-chain-switch sfx-chain-bypass"
            title={
              doc.bypassed
                ? "Every module bypassed (B turns them back on as they were)"
                : "Bypass every module at once; each keeps its own switch (B)"
            }
            onClick={onToggleBypass}
          >
            <span className={`ds-switch-track ${doc.bypassed ? "" : "on"}`}>
              <span className="ds-switch-thumb" />
            </span>
            <span className="ds-switch-label">All modules</span>
          </button>
        )}
        <ul
          ref={listRef}
          className="sfx-chain-rows"
          aria-label="Modules"
          onDragOver={(e) => {
            // A row's own handler already set the slot and stopped the event; this is
            // the empty space below the rows and the gaps between them.
            if (dragId) {
              e.preventDefault();
              setDropAt(slotAt(e.clientY));
            }
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setDropAt(null);
            }
          }}
          onDrop={(e) => {
            if (dragId) {
              e.preventDefault();
              e.stopPropagation(); // not a file drop on the Studio
              dropDragged(dropAt ?? slotAt(e.clientY));
            }
          }}
        >
          {doc.modules.map((m, i) => (
            <li
              key={m.id}
              data-module-row={m.id}
              className={`sfx-chain-row ${selected === m.id ? "selected" : ""} ${
                m.enabled ? "" : "bypassed"
              } ${dropAt === i && dragId !== m.id ? "drop-before" : ""} ${
                dropAt === i + 1 && i === doc.modules.length - 1 && dragId !== m.id ? "drop-after" : ""
              }`}
              draggable
              onDragStart={(e) => {
                setDragId(m.id);
                e.dataTransfer.effectAllowed = "move";
                e.dataTransfer.setData("text/x-sfx-module", m.id);
              }}
              onDragEnd={() => {
                setDragId(null);
                setDropAt(null);
              }}
              onDragOver={(e) => {
                if (!dragId) {
                  return;
                }
                e.preventDefault();
                e.stopPropagation();
                const r = e.currentTarget.getBoundingClientRect();
                setDropAt(e.clientY < r.top + r.height / 2 ? i : i + 1);
              }}
              onDrop={(e) => {
                if (!dragId) {
                  return;
                }
                e.preventDefault();
                e.stopPropagation(); // not a file drop on the Studio
                dropDragged(dropAt ?? i);
              }}
            >
              <GripVertical size={14} className="sfx-chain-grip" aria-hidden="true" />
              <Switch
                on={m.enabled}
                label={`${labelOf(m)} on`}
                onToggle={() => dispatch({ kind: "enable", id: m.id, enabled: !m.enabled })}
              />
              {React.createElement(moduleIcon(m.type), { size: 14, className: "sfx-module-icon", "aria-hidden": true })}
              <button
                type="button"
                className="sfx-chain-row-name"
                aria-current={selected === m.id ? "true" : undefined}
                title="Select (Alt+↑/↓ moves it, Delete removes it)"
                onClick={() => onSelect(m.id)}
                onKeyDown={(e) => onRowKey(e, m, i)}
              >
                {labelOf(m)}
              </button>
              <button
                type="button"
                className="sfx-chain-row-remove"
                aria-label={`Remove ${labelOf(m)}`}
                title="Remove"
                onClick={(e) => remove(m.id, e.detail === 0)}
              >
                <X size={12} />
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className={`sfx-chain-output-row ${outputSelected ? "selected" : ""}`}
          aria-current={outputSelected ? "true" : undefined}
          onClick={() => onSelect(OUTPUT_ID)}
          onKeyDown={(e) => {
            if (e.key === "ArrowUp" && !e.altKey && doc.modules.length > 0) {
              e.preventDefault();
              e.stopPropagation();
              const last = doc.modules[doc.modules.length - 1].id;
              onSelect(last);
              focusRow(last);
            }
          }}
        >
          Output
        </button>
      </aside>

      {picking && defs && (
        <ModulePicker
          id={pickerId}
          defs={defs}
          categories={categories}
          landing={selectedModule ? `after ${labelOf(selectedModule)}` : "at the end of the chain"}
          onPick={(def, byKeyboard) => {
            setPicking(false);
            const id = add(def);
            if (byKeyboard) {
              focusRow(id);
            }
          }}
          onCancel={cancelPicking}
        />
      )}
      <div
        className="sfx-chain-cards"
        ref={rowRef}
        aria-label="Module settings"
        hidden={picking}
      >
        {doc.modules.length === 0 && (
          <div className="sfx-chain-cards-empty">
            No modules yet: the sound plays as loaded (trimmed). Use Add module.
          </div>
        )}
        {doc.modules.map((m) => {
          const def = defOf(m.type);
          const isCollapsed = collapsed.has(m.id);
          const body = customBody(m);
          const cardProps: CardProps | null = def
            ? {
                def,
                module: m,
                onChange: (params: Record<string, unknown>, key: string) =>
                  dispatch({ kind: "params", id: m.id, params }, `params:${m.id}:${key}`),
                info: info[m.id],
                channels,
                inputSeconds,
              }
            : null;
          return (
            <section
              key={m.id}
              data-module-card={m.id}
              data-type={m.type}
              aria-label={labelOf(m)}
              className={`sfx-module-card ${selected === m.id ? "selected" : ""} ${
                isCollapsed ? "collapsed" : ""
              } ${m.enabled ? "" : "bypassed"} ${body ? "custom" : ""}`}
              onPointerDown={() => selected !== m.id && onSelect(m.id)}
            >
              {isCollapsed ? (
                // Collapsed: an edge tab like the library's folded panels, and the switch.
                <div className="sfx-module-card-strip">
                  <button
                    type="button"
                    className="sfx-pane-tab sfx-module-card-tab"
                    aria-label={`Expand ${labelOf(m)}`}
                    aria-expanded={false}
                    title={`Expand ${labelOf(m)}`}
                    onClick={() => onToggleCollapsed(m.id)}
                  >
                    <PanelLeftOpen size={16} />
                    <span className="sfx-pane-tab-label">{labelOf(m)}</span>
                  </button>
                  <Switch
                    on={m.enabled}
                    label={`${labelOf(m)} on`}
                    onToggle={() => dispatch({ kind: "enable", id: m.id, enabled: !m.enabled })}
                  />
                </div>
              ) : (
                <header className="sfx-module-card-head">
                  <button
                    type="button"
                    className="sfx-panel-btn sfx-module-card-collapse"
                    aria-label={`Collapse ${labelOf(m)}`}
                    aria-expanded={true}
                    title={`Collapse ${labelOf(m)}`}
                    onClick={() => onToggleCollapsed(m.id)}
                  >
                    <PanelLeftClose size={16} />
                  </button>
                  {React.createElement(moduleIcon(m.type), { size: 16, className: "sfx-module-icon", "aria-hidden": true })}
                  <span className="sfx-module-card-title">{labelOf(m)}</span>
                  {customHead?.(m)}
                  {def && def.presets.length > 0 && (
                    <ModulePresets
                      def={def}
                      params={m.params}
                      // Its own undo step, whatever was changed just before.
                      onPick={(params) => dispatch({ kind: "params", id: m.id, params })}
                    />
                  )}
                  <Switch
                    on={m.enabled}
                    label={`${labelOf(m)} on`}
                    onToggle={() => dispatch({ kind: "enable", id: m.id, enabled: !m.enabled })}
                  />
                  <button
                    type="button"
                    className="sfx-chain-row-remove sfx-module-card-remove"
                    aria-label={`Remove ${labelOf(m)}`}
                    title="Remove (Ctrl+Z brings it back)"
                    onClick={(e) => {
                      e.stopPropagation();
                      remove(m.id, e.detail === 0);
                    }}
                  >
                    <X size={14} />
                  </button>
                </header>
              )}
              {!isCollapsed && (
                <div className={`sfx-module-card-body ${cardProps && hasStrip(cardProps.def) ? "with-strip" : ""}`}>
                  <div className="sfx-module-card-main">
                    {body ??
                      (cardProps ? (
                        React.createElement(CARDS[m.type] ?? ModuleControls, cardProps)
                      ) : (
                        <p className="sfx-module-card-empty">Unknown module type “{m.type}”.</p>
                      ))}
                  </div>
                  {cardProps && hasStrip(cardProps.def) && <MixStrip {...cardProps} />}
                </div>
              )}
            </section>
          );
        })}
      </div>

      <section
        className={`sfx-output-card ${outputSelected ? "selected" : ""}`}
        aria-label="Output"
        onPointerDown={() => !outputSelected && onSelect(OUTPUT_ID)}
      >
        <header className="sfx-module-card-head">
          <span className="sfx-module-card-title">Output</span>
          {outputScale && monoModes.length > 0 && (
            <OutputChannels
              mono={doc.mono}
              modes={monoModes}
              onMono={(mode) => dispatch({ kind: "mono", mode })}
              sourceChannels={sourceChannels}
              outputInfo={outputInfo}
            />
          )}
        </header>
        {outputScale && (
          <OutputStrip
            scale={outputScale}
            gainDb={doc.outputGainDb}
            onGain={(db, burst) =>
              dispatch({ kind: "outputGain", db: outputScale.clamp(db) }, burst ? "outputGain" : undefined)
            }
            renderedPeakDbfs={peakDbfs}
            getMeters={getMeters}
            channels={channels}
            playing={playing}
          />
        )}
      </section>
    </div>
  );
};
