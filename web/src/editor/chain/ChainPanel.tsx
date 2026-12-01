import React, { useEffect, useRef, useState } from "react";
import { GripVertical, PanelLeftClose, PanelLeftOpen, Plus, X } from "lucide-react";
import { DsRange } from "../../components/DsRange";
import type { FxModuleInfo } from "../audio/fxClient";
import { CARDS } from "./cards";
import { ModuleControls } from "./ModuleControls";
import { OutputMeter } from "./OutputMeter";
import {
  newModuleId,
  OUTPUT_GAIN_MAX_DB,
  OUTPUT_GAIN_MIN_DB,
  type ChainAction,
  type ChainDoc,
  type ChainModule,
} from "./model";
import type { ModuleDef } from "./registry";

/** The pinned last row of the list: the chain's result and its fader. */
export const OUTPUT_ID = "output";

export interface ChainPanelProps {
  doc: ChainDoc;
  defs: readonly ModuleDef[] | null;
  registryError: string;
  /** Apply an edit; edits with the same `key` in quick succession are one undo step. */
  dispatch: (action: ChainAction, key?: string) => void;
  /** A module id, or OUTPUT_ID. */
  selected: string;
  onSelect: (id: string) => void;
  collapsed: ReadonlySet<string>;
  onToggleCollapsed: (id: string) => void;
  /** The body of a module whose controls are hand-built (the EQ), or null for generated ones. */
  customBody: (m: ChainModule) => React.ReactNode | null;
  /** What each module reported in the last render, by module id. */
  info: Record<string, FxModuleInfo>;
  /** Length (s) of the sound the chain works on (the trimmed region). */
  inputSeconds: number;
  /** Peak of the rendered output (dBFS), shown as text and as a tick on the meter. */
  peakDbfs: number;
  /** The transport's live meter taps (null before anything played), and what is playing. */
  getMeters: () => readonly AnalyserNode[] | null;
  channels: number;
  playing: boolean;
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

/** "+ Add module" and its menu of the registry's modules. */
const AddModule: React.FC<{
  defs: readonly ModuleDef[] | null;
  error: string;
  onAdd: (def: ModuleDef) => void;
}> = ({ defs, error, onAdd }) => {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const items = useRef<(HTMLButtonElement | null)[]>([]);
  useEffect(() => {
    if (!open) {
      return;
    }
    items.current[0]?.focus();
    const away = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    window.addEventListener("pointerdown", away);
    return () => window.removeEventListener("pointerdown", away);
  }, [open]);
  const close = () => {
    setOpen(false);
    wrap.current?.querySelector<HTMLButtonElement>(".sfx-chain-add")?.focus();
  };
  return (
    <div className="sfx-chain-add-wrap" ref={wrap}>
      <button
        type="button"
        className="ds-btn ds-btn-secondary ds-btn-sm sfx-chain-add"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={!defs}
        title={error || "Add a module after the selected one"}
        onClick={() => setOpen((o) => !o)}
      >
        <Plus size={14} />
        Add module
      </button>
      {open && defs && (
        <div
          className="ds-menu sfx-chain-menu"
          role="menu"
          aria-label="Modules"
          onKeyDown={(e) => {
            const list = items.current.filter(Boolean) as HTMLButtonElement[];
            const i = list.indexOf(document.activeElement as HTMLButtonElement);
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              e.stopPropagation();
              const d = e.key === "ArrowDown" ? 1 : -1;
              list[(i + d + list.length) % list.length]?.focus();
            } else if (e.key === "Home" || e.key === "End") {
              e.preventDefault();
              e.stopPropagation();
              list[e.key === "Home" ? 0 : list.length - 1]?.focus();
            } else if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              close();
            } else if (e.key === "Tab") {
              setOpen(false);
            }
          }}
        >
          {defs.map((d, i) => (
            <button
              key={d.type}
              ref={(el) => {
                items.current[i] = el;
              }}
              type="button"
              role="menuitem"
              className="ds-menu-item sfx-chain-menu-item"
              onClick={() => {
                onAdd(d);
                setOpen(false);
              }}
            >
              <span className="sfx-chain-menu-label">{d.label}</span>
              <span className="sfx-chain-menu-desc">{d.description}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

export const ChainPanel: React.FC<ChainPanelProps> = ({
  doc,
  defs,
  registryError,
  dispatch,
  selected,
  onSelect,
  collapsed,
  onToggleCollapsed,
  customBody,
  peakDbfs,
  info,
  inputSeconds,
  getMeters,
  channels,
  playing,
}) => {
  const listRef = useRef<HTMLUListElement>(null);
  const rowRef = useRef<HTMLDivElement>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [dropAt, setDropAt] = useState<number | null>(null);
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

  const add = (def: ModuleDef) => {
    const id = newModuleId(doc, def.type);
    const after = selected === OUTPUT_ID ? null : selected;
    dispatch({ kind: "add", def, after, id });
    onSelect(id);
  };
  const remove = (id: string) => {
    const i = doc.modules.findIndex((m) => m.id === id);
    const next = doc.modules[i + 1] ?? doc.modules[i - 1];
    dispatch({ kind: "remove", id });
    onSelect(next?.id ?? OUTPUT_ID);
    requestAnimationFrame(() => {
      const sel = next ? `[data-module-row="${CSS.escape(next.id)}"] .sfx-chain-row-name` : ".sfx-chain-output-row";
      listRef.current?.parentElement?.querySelector<HTMLElement>(sel)?.focus();
    });
  };
  const focusRow = (id: string) =>
    requestAnimationFrame(() =>
      listRef.current
        ?.querySelector<HTMLElement>(`[data-module-row="${CSS.escape(id)}"] .sfx-chain-row-name`)
        ?.focus()
    );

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
      remove(m.id);
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onSelect(OUTPUT_ID);
      listRef.current?.parentElement?.querySelector<HTMLElement>(".sfx-chain-output-row")?.focus();
    }
  };

  const outputSelected = selected === OUTPUT_ID;
  const over = peakDbfs > 0.0001;

  return (
    <div className="sfx-chain">
      <aside className="sfx-chain-list" aria-label="Chain">
        <AddModule defs={defs} error={registryError} onAdd={add} />
        <ul
          ref={listRef}
          className="sfx-chain-rows"
          aria-label="Modules"
          onDragOver={(e) => {
            if (dragId) {
              e.preventDefault();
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
                const r = e.currentTarget.getBoundingClientRect();
                setDropAt(e.clientY < r.top + r.height / 2 ? i : i + 1);
              }}
              onDrop={(e) => {
                if (!dragId) {
                  return;
                }
                e.preventDefault();
                e.stopPropagation(); // not a file drop on the Studio
                const from = doc.modules.findIndex((x) => x.id === dragId);
                let to = dropAt ?? i;
                if (from < to) {
                  to -= 1;
                }
                dispatch({ kind: "move", id: dragId, to });
                setDragId(null);
                setDropAt(null);
              }}
            >
              <GripVertical size={14} className="sfx-chain-grip" aria-hidden="true" />
              <Switch
                on={m.enabled}
                label={`${labelOf(m)} on`}
                onToggle={() => dispatch({ kind: "enable", id: m.id, enabled: !m.enabled })}
              />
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
                onClick={() => remove(m.id)}
              >
                <X size={12} />
              </button>
            </li>
          ))}
        </ul>
        {doc.modules.length === 0 && (
          <p className="sfx-chain-empty-hint">Add a module to start shaping the sound.</p>
        )}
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

      <div className="sfx-chain-cards" ref={rowRef} aria-label="Module settings">
        {doc.modules.length === 0 && (
          <div className="sfx-chain-cards-empty">
            No modules yet: the sound plays as loaded (trimmed). Use Add module.
          </div>
        )}
        {doc.modules.map((m) => {
          const def = defOf(m.type);
          const isCollapsed = collapsed.has(m.id);
          const body = customBody(m);
          return (
            <section
              key={m.id}
              data-module-card={m.id}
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
                  <span className="sfx-module-card-title">{labelOf(m)}</span>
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
                      remove(m.id);
                    }}
                  >
                    <X size={14} />
                  </button>
                </header>
              )}
              {!isCollapsed && (
                <div className="sfx-module-card-body">
                  {body ??
                    (def ? (
                      React.createElement(CARDS[m.type] ?? ModuleControls, {
                        def,
                        module: m,
                        onChange: (params: Record<string, unknown>, key: string) =>
                          dispatch({ kind: "params", id: m.id, params }, `params:${m.id}:${key}`),
                        info: info[m.id],
                        channels,
                        inputSeconds,
                      })
                    ) : (
                      <p className="sfx-module-card-empty">Unknown module type “{m.type}”.</p>
                    ))}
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
        </header>
        <div className="sfx-output-body">
          <div className="sfx-output-fader">
            <DsRange
              aria-label="Output gain (dB)"
              aria-orientation="vertical"
              min={OUTPUT_GAIN_MIN_DB}
              max={OUTPUT_GAIN_MAX_DB}
              step={0.5}
              value={doc.outputGainDb}
              onChange={(e) =>
                dispatch({ kind: "outputGain", db: Number(e.target.value) }, "outputGain")
              }
              onDoubleClick={() => dispatch({ kind: "outputGain", db: 0 })}
              onReset={() => dispatch({ kind: "outputGain", db: 0 })}
            />
          </div>
          <OutputMeter
            getMeters={getMeters}
            channels={channels}
            playing={playing}
            renderedPeakDbfs={peakDbfs}
          />
        </div>
        <div className="sfx-output-readout ds-tnum">
          <span>{`${doc.outputGainDb > 0 ? "+" : ""}${doc.outputGainDb.toFixed(1)} dB`}</span>
          <span className={over ? "over" : ""} title="Peak of the rendered output (dBFS)">
            Peak {peakDbfs.toFixed(1)}
          </span>
        </div>
      </section>
    </div>
  );
};
