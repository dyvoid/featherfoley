/**
 * Save chain and Load chain, at the end of the Edit / Create row (ADR 0043). On the host, chains
 * are files in one folder, which also is the way to import, export, rename and delete them. A LAN
 * client may not write there: it saves a chain as a download and opens one from its own disk.
 */

import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { ChevronDown, FileUp, FolderOpen, Save } from "lucide-react";
import { downloadBlob } from "../audio/outputFormat";
import {
  chainDownload,
  chainNames,
  openChain,
  readChainFile,
  revealChains,
  saveChain,
} from "./chainFiles";
import { toChainFile, type ChainDoc, type ChainFile } from "./model";
import { focusMenu, menuKeyDown, usePopup } from "./usePopup";

interface ChainFilesProps {
  doc: ChainDoc;
  isLocal: boolean;
  onLoad: (chain: ChainFile) => void;
  onSaved: (name: string) => void;
  onError: (message: string) => void;
}

const reason = (err: unknown) => (err instanceof Error ? err.message : String(err));

/** A name as the backend compares it: without case, surrounding spaces or a typed extension. */
const nameKey = (name: string) =>
  name.normalize("NFC").trim().replace(/\.json$/i, "").trimEnd().toLowerCase();

/** Closes a popup when focus moves on to something outside it. */
const leaves = (e: React.FocusEvent, wrap: HTMLElement | null) =>
  e.relatedTarget !== null && !wrap?.contains(e.relatedTarget as Node);

export const ChainFiles: React.FC<ChainFilesProps> = (p) => (
  <div className="sfx-chain-files">
    {p.doc.modules.length > 0 && <SaveChain {...p} />}
    <LoadChain {...p} />
  </div>
);

const SaveChain: React.FC<ChainFilesProps> = ({ doc, isLocal, onSaved }) => {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [names, setNames] = useState<string[]>([]);
  const [error, setError] = useState("");
  const busy = useRef(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popupRef = useRef<HTMLDivElement>(null);
  const fieldId = useId();
  const close = useCallback(() => setOpen(false), []);
  usePopup(open, close, { wrap: wrapRef, trigger: triggerRef, popup: popupRef });

  // The names in use decide between Save and Replace. Should they not load, the backend still
  // refuses a name in use.
  const refreshNames = useCallback(() => {
    if (isLocal) {
      chainNames().then(setNames, () => setNames([]));
    }
  }, [isLocal]);
  useEffect(() => {
    if (open) {
      setName("");
      setError("");
      refreshNames();
    }
  }, [open, refreshNames]);

  const key = nameKey(name);
  const exists = isLocal && names.some((n) => nameKey(n) === key);
  const confirm = async () => {
    if (busy.current || !key) {
      return;
    }
    busy.current = true;
    setError("");
    try {
      if (isLocal) {
        onSaved(await saveChain(name, toChainFile(doc), exists));
      } else {
        const { blob, fileName } = await chainDownload(name, toChainFile(doc));
        downloadBlob(blob, fileName);
      }
      // Focus goes back only when it was still in here.
      const inside = popupRef.current?.contains(document.activeElement);
      close();
      if (inside) {
        triggerRef.current?.focus();
      }
    } catch (err) {
      setError(reason(err));
      refreshNames();
    } finally {
      busy.current = false;
    }
  };

  return (
    <div
      ref={wrapRef}
      className="sfx-chain-files-item"
      onBlur={(e) => leaves(e, wrapRef.current) && close()}
    >
      <button
        ref={triggerRef}
        type="button"
        className="ds-btn ds-btn-ghost ds-btn-sm"
        aria-haspopup="dialog"
        aria-expanded={open}
        title={
          isLocal
            ? "Save the modules and Output settings under a name"
            : "Download the modules and Output settings as a chain file"
        }
        onClick={() => setOpen((o) => !o)}
      >
        <Save size={14} aria-hidden="true" />
        Save chain
      </button>
      {open && (
        <div
          ref={popupRef}
          className="ds-menu sfx-chain-save"
          role="dialog"
          aria-label="Save chain"
          tabIndex={-1} // a press on its padding keeps focus, and so Escape, in here
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              close();
              triggerRef.current?.focus();
            }
          }}
        >
          <label className="ds-input-label" htmlFor={fieldId}>
            Chain name
          </label>
          <div className={`ds-input-box ${error ? "error" : ""}`}>
            <input
              id={fieldId}
              type="text"
              className="ds-input"
              autoFocus
              autoComplete="off"
              value={name}
              aria-invalid={error !== ""}
              aria-describedby={error ? `${fieldId}-error` : undefined}
              onChange={(e) => {
                setName(e.target.value);
                setError("");
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  if (!e.repeat) {
                    void confirm();
                  }
                }
              }}
            />
          </div>
          {error && (
            <span id={`${fieldId}-error`} className="ds-input-error" role="alert">
              {error}
            </span>
          )}
          <div className="sfx-chain-save-actions">
            <button
              type="button"
              className="ds-btn ds-btn-ghost ds-btn-sm"
              onClick={(e) => {
                close();
                if (e.detail === 0) {
                  triggerRef.current?.focus();
                }
              }}
            >
              Cancel
            </button>
            <button
              type="button"
              className="ds-btn ds-btn-primary ds-btn-sm"
              disabled={!key}
              onClick={() => void confirm()}
            >
              {!isLocal ? "Download" : exists ? "Replace" : "Save"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

const LoadChain: React.FC<ChainFilesProps> = ({ isLocal, onLoad, onError }) => {
  /** The names while the menu is open; read from the folder each time it opens. */
  const [names, setNames] = useState<string[] | null>(null);
  const open = names !== null;
  const wrapRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  /** The latest request: an older one that answers late is dropped. */
  const latest = useRef(0);
  useEffect(() => () => void latest.current++, []);
  const close = useCallback(() => setNames(null), []);
  usePopup(open, close, { wrap: wrapRef, trigger: triggerRef, popup: menuRef });
  useEffect(() => {
    if (open) {
      focusMenu(menuRef.current);
    }
  }, [open]);

  const ask = async <T,>(what: string, request: Promise<T>, then: (value: T) => void) => {
    const mine = ++latest.current;
    try {
      const value = await request;
      if (mine === latest.current) {
        then(value);
      }
    } catch (err) {
      if (mine === latest.current) {
        onError(`${what}: ${reason(err)}`);
      }
    }
  };
  /** Closes the menu on a pick; by keyboard, focus returns to the button. */
  const pick = (e: React.MouseEvent, act: () => void) => {
    close();
    if (e.detail === 0) {
      triggerRef.current?.focus();
    }
    act();
  };

  return (
    <div ref={wrapRef} className="sfx-chain-files-item">
      <button
        ref={triggerRef}
        type="button"
        className="ds-btn ds-btn-ghost ds-btn-sm"
        aria-haspopup="menu"
        aria-expanded={open}
        title="Put a saved chain in place of this one (the trim stays)"
        onClick={() => (open ? close() : void ask("Could not list the chains", chainNames(), setNames))}
      >
        Load chain
        <ChevronDown size={12} aria-hidden="true" />
      </button>
      {names && (
        <div
          ref={menuRef}
          className="ds-menu sfx-chain-menu"
          role="menu"
          aria-label="Load chain"
          // A press on the menu's padding keeps focus on its item (and Escape with the menu).
          onMouseDown={(e) => e.preventDefault()}
          onBlur={(e) => leaves(e, wrapRef.current) && close()}
          onKeyDown={(e) => menuKeyDown(e, menuRef.current, triggerRef.current, close)}
        >
          {names.length > 0 ? (
            <div className="sfx-chain-menu-names" role="group" aria-label="Saved chains">
              {names.map((n) => (
                <button
                  key={n}
                  type="button"
                  role="menuitem"
                  className="ds-menu-item"
                  title={n}
                  onClick={(e) =>
                    pick(e, () => void ask("Could not load the chain", openChain(n), onLoad))
                  }
                >
                  <span className="l">{n}</span>
                </button>
              ))}
            </div>
          ) : (
            <p className="sfx-chain-menu-empty">No saved chains yet</p>
          )}
          <div className="ds-menu-sep" role="separator" />
          {isLocal ? (
            <button
              type="button"
              role="menuitem"
              className="ds-menu-item"
              title="Copy chain files in or out, rename or delete them"
              onClick={(e) =>
                pick(e, () => void ask("Could not open the folder", revealChains(), () => {}))
              }
            >
              <FolderOpen aria-hidden="true" />
              <span className="l">Open chains folder</span>
            </button>
          ) : (
            <button
              type="button"
              role="menuitem"
              className="ds-menu-item"
              onClick={(e) => pick(e, () => fileRef.current?.click())}
            >
              <FileUp aria-hidden="true" />
              <span className="l">Open chain file…</span>
            </button>
          )}
        </div>
      )}
      {!isLocal && (
        <input
          ref={fileRef}
          type="file"
          accept=".json,application/json"
          hidden
          aria-label="Chain file"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) {
              void ask("Could not load the chain", readChainFile(file), onLoad);
            }
          }}
        />
      )}
    </div>
  );
};
