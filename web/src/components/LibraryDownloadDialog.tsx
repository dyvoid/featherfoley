import React, { useCallback, useEffect, useRef, useState } from "react";
import { OutputDialog } from "../editor/OutputDialog";
import {
  downloadBlob,
  encodeLibraryFile,
  extensionOf,
  fetchStoredAs,
  normalizeSpec,
  resolveSpec,
  storeOutputSpec,
  StoredAs,
  stripExtension,
} from "../editor/audio/outputFormat";
import {
  trapTab,
  useBusySpinner,
  useFormatCatalog,
  useOpenerFocus,
  useOutputSpec,
} from "../editor/outputDialogShared";
import { SearchHit } from "../types";

interface LibraryDownloadDialogProps {
  hit: SearchHit;
  onClose: () => void;
  /** The formats could not be loaded; the dialog closes after reporting. */
  onError: (message: string) => void;
}

/**
 * Download a library sound as it is stored, in a format of the viewer's choice, without leaving
 * the Library. The backend encodes the file itself (no Studio, no decoding or upload here). The
 * dialog and its state are the Studio's own (`OutputDialog`, `outputDialogShared`).
 */
export const LibraryDownloadDialog: React.FC<LibraryDownloadDialogProps> = ({
  hit,
  onClose,
  onError,
}) => {
  const [fileName, setFileName] = useState<string>("");
  const [storedAs, setStoredAs] = useState<StoredAs | null>(null);
  // What the sound is stored as is asked for with the formats, so the dialog opens settled; a
  // failed answer only loses the "same as source" notes.
  const [storedReady, setStoredReady] = useState<boolean>(false);
  const [busy, setBusy] = useState<boolean>(false);
  const [errMsg, setErrMsg] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const confirmRef = useRef<HTMLButtonElement | null>(null);
  const busyRef = useRef<boolean>(false);
  busyRef.current = busy;
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const showSpinner = useBusySpinner(busy);

  // The dialog opens from a click on the inspector's Download button; focus goes back to it.
  const opener = useOpenerFocus();
  useEffect(() => {
    opener.remember();
    return opener.restore;
  }, [opener]);

  const { formats } = useFormatCatalog(
    (cat) => setOutputSpecState((spec) => normalizeSpec(cat, spec)),
    (msg) => {
      onError(msg);
      onCloseRef.current();
    }
  );
  const { outputSpec, setOutputSpecState, setOutputSpec } = useOutputSpec(formats, setFileName);

  useEffect(() => {
    let live = true;
    fetchStoredAs(hit.file_id)
      .then((stored) => live && setStoredAs(stored))
      .catch(() => undefined)
      .finally(() => live && setStoredReady(true));
    return () => {
      live = false;
    };
  }, [hit.file_id]);

  // The name starts as the sound's own, in the chosen format's extension.
  const ready = formats !== null && storedReady;
  useEffect(() => {
    if (formats && ready) {
      setFileName(`${stripExtension(formats, hit.filename)}${extensionOf(formats, outputSpec)}`);
    }
    // Once, when the dialog opens: later format picks rename through `setOutputSpec`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready]);

  // The dialog owns the keyboard: Escape closes it, Tab stays inside it, and Ctrl/Cmd+S
  // never reaches the browser's Save Page (D7).
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        if (!busyRef.current) {
          onCloseRef.current();
        }
        return;
      }
      trapTab(e, dialogRef.current);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const confirm = useCallback(async () => {
    if (!formats || busyRef.current) {
      return;
    }
    const stem = stripExtension(formats, fileName.trim());
    if (!stem) {
      return;
    }
    // Pressing Enter in the field: keep focus in the dialog once it locks.
    confirmRef.current?.focus();
    setBusy(true);
    setErrMsg(null);
    try {
      const blob = await encodeLibraryFile(
        formats,
        hit.file_id,
        resolveSpec(formats, outputSpec, storedAs)
      );
      downloadBlob(blob, `${stem}${extensionOf(formats, outputSpec)}`);
      storeOutputSpec(outputSpec);
      onCloseRef.current();
    } catch (err) {
      setErrMsg(`Download failed: ${err instanceof Error ? err.message : String(err)}`);
      setBusy(false);
    }
  }, [formats, outputSpec, fileName, storedAs, hit.file_id]);

  if (!formats || !ready) {
    return null;
  }

  return (
    <OutputDialog
      mode="download"
      takeStems={null}
      multiNoun=""
      oneFile={null}
      setOneFile={() => undefined}
      zip={false}
      setZip={() => undefined}
      zipName=""
      setZipName={() => undefined}
      fileName={fileName}
      setFileName={setFileName}
      included={[]}
      formats={formats}
      outputSpec={outputSpec}
      storedAs={storedAs}
      soundRate={hit.sample_rate}
      setOutputSpec={setOutputSpec}
      folder=""
      setFolder={() => undefined}
      folders={[]}
      roots={[]}
      overwrite={false}
      setOverwrite={() => undefined}
      busy={busy}
      showSpinner={showSpinner}
      errMsg={errMsg}
      onConfirm={() => void confirm()}
      onClose={onClose}
      dialogRef={dialogRef}
      confirmRef={confirmRef}
    />
  );
};
