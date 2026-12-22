import { useEffect, useState } from "react";
import { fetchModelStatus } from "./api";

/** A request shorter than this never asks about the model, so quick searches stay quiet. */
const FIRST_CHECK_MS = 300;
const POLL_MS = 500;
/** A request still in flight after this is shown as slow. */
const SLOW_AFTER_MS = 1000;

/**
 * What a search or similarity request in flight (`busy`) has to tell the user: "model" while it
 * waits for the search model to load (ADR 0024), else "slow" once it has run for a while, else
 * null. "slow" is timed here alone, so it shows however badly the server or network answers.
 */
export function useSearchWait(busy: boolean): "model" | "slow" | null {
  const [loadingModel, setLoadingModel] = useState(false);
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!busy) {
      return;
    }
    const abort = new AbortController();
    let timer: number | undefined;
    const slowTimer = window.setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    const poll = async () => {
      try {
        const st = await fetchModelStatus(abort.signal);
        if (abort.signal.aborted) {
          return;
        }
        // "unloading" is the moment before a reload: the request waits for both.
        setLoadingModel(st.state === "loading" || st.state === "unloading");
      } catch {
        // A failed status check changes nothing; the request reports its own failure.
      }
      if (!abort.signal.aborted) {
        timer = window.setTimeout(() => void poll(), POLL_MS);
      }
    };
    timer = window.setTimeout(() => void poll(), FIRST_CHECK_MS);
    return () => {
      abort.abort();
      window.clearTimeout(timer);
      window.clearTimeout(slowTimer);
      setLoadingModel(false);
      setSlow(false);
    };
  }, [busy]);
  if (!busy) {
    return null;
  }
  return loadingModel ? "model" : slow ? "slow" : null;
}
