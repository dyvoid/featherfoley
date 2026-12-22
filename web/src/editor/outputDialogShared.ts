/**
 * The parts of the Save / Download dialog that are the same wherever it opens (the Studio's
 * pages, the Library's inspector): the format catalog, the chosen spec and filename, the busy
 * spinner, focus handling and the Tab trap. `OutputDialog` is the markup; what to encode is the
 * opener's own business.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchFormatCatalog,
  FormatCatalog,
  loadOutputSpec,
  normalizeSpec,
  OutputSpec,
  withExtension,
} from "./audio/outputFormat";

/** The formats the backend can write, fetched on mount. A failed load is reported through
 * `onFailed`; `reload` tries again. `onLoaded` runs with the catalog each time it arrives. */
export function useFormatCatalog(
  onLoaded: (cat: FormatCatalog) => void,
  onFailed: (message: string) => void
): { formats: FormatCatalog | null; reload: () => void } {
  const [formats, setFormats] = useState<FormatCatalog | null>(null);
  const loadedRef = useRef(onLoaded);
  loadedRef.current = onLoaded;
  const failedRef = useRef(onFailed);
  failedRef.current = onFailed;
  const reload = useCallback(() => {
    fetchFormatCatalog()
      .then((cat) => {
        setFormats(cat);
        loadedRef.current(cat);
      })
      .catch((err: unknown) => {
        failedRef.current(err instanceof Error ? err.message : String(err));
      });
  }, []);
  useEffect(reload, [reload]);
  return { formats, reload };
}

/** The dialog's format and quality choice. Picking one renames the file to its extension; the
 * choice is only kept (`storeOutputSpec`) once an output goes through. */
export function useOutputSpec(
  formats: FormatCatalog | null,
  setFileName: (update: (name: string) => string) => void
): {
  outputSpec: OutputSpec;
  setOutputSpecState: React.Dispatch<React.SetStateAction<OutputSpec>>;
  setOutputSpec: (next: OutputSpec) => void;
} {
  const [outputSpec, setOutputSpecState] = useState<OutputSpec>(loadOutputSpec);
  const setOutputSpec = useCallback(
    (next: OutputSpec) => {
      if (!formats) {
        return;
      }
      const spec = normalizeSpec(formats, next);
      setOutputSpecState(spec);
      setFileName((name) => (name ? withExtension(formats, name, spec) : name));
    },
    [formats, setFileName]
  );
  return { outputSpec, setOutputSpecState, setOutputSpec };
}

/** True once an output has been busy for a moment: quick jobs (a WAV download) finish before it
 * and never flash a spinner. */
export function useBusySpinner(busy: boolean): boolean {
  const [show, setShow] = useState<boolean>(false);
  useEffect(() => {
    if (!busy) {
      setShow(false);
      return;
    }
    const t = window.setTimeout(() => setShow(true), 400);
    return () => window.clearTimeout(t);
  }, [busy]);
  return show;
}

/** Focus goes back to what opened the dialog when it closes. `remember` before it opens (the
 * dialog takes focus as it mounts); `restore` once it is gone. */
export function useOpenerFocus(): { remember: () => void; restore: () => void } {
  const openerRef = useRef<HTMLElement | null>(null);
  const remember = useCallback(() => {
    const a = document.activeElement;
    openerRef.current = a instanceof HTMLElement ? a : null;
  }, []);
  const restore = useCallback(() => {
    const opener = openerRef.current;
    openerRef.current = null;
    if (opener && opener.isConnected) {
      opener.focus();
    }
  }, []);
  return useMemo(() => ({ remember, restore }), [remember, restore]);
}

/** The controls Tab can reach inside a dialog `root`, in order, leaving out disabled ones and a
 * DsSelect's open list (it handles its own keys). */
export function dialogFocusables(root: HTMLElement): HTMLElement[] {
  return Array.from(
    root.querySelectorAll<HTMLElement>(
      "input, button, select, textarea, a[href], [tabindex]:not([tabindex='-1'])"
    )
  ).filter((el) => !el.matches(":disabled") && !el.closest(".ds-select-pop"));
}

/** Keep Tab inside the dialog `root`: wrap at either end and pull focus in from outside. Every
 * dialog and modal uses this one trap. */
export function trapTab(e: KeyboardEvent, root: HTMLElement | null): void {
  if (e.key !== "Tab" || !root) {
    return;
  }
  if ((document.activeElement as HTMLElement | null)?.closest?.(".ds-select-pop")) {
    // DsSelect closes its own menu on Tab; let it finish rather than trapping on an option.
    return;
  }
  const f = dialogFocusables(root);
  if (f.length === 0) {
    // Nothing to reach (every control disabled): focus stays on the dialog itself.
    e.preventDefault();
    root.focus();
    return;
  }
  const first = f[0];
  const last = f[f.length - 1];
  const active = document.activeElement;
  if (!root.contains(active)) {
    e.preventDefault();
    (e.shiftKey ? last : first).focus();
  } else if (e.shiftKey && (active === first || active === root)) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && active === last) {
    e.preventDefault();
    first.focus();
  }
}
