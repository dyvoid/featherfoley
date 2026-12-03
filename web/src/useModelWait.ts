import { useEffect, useState } from "react";
import { fetchModelStatus } from "./api";

/** A request shorter than this never asks about the model, so quick searches stay quiet. */
const FIRST_CHECK_MS = 300;
const POLL_MS = 500;

/**
 * True while `busy` (a search or similarity request in flight) is waiting for the search model
 * to load (ADR 0024). Asks the server only while a request is slow, and stops when it ends.
 */
export function useModelWait(busy: boolean): boolean {
  const [waiting, setWaiting] = useState(false);
  useEffect(() => {
    if (!busy) {
      setWaiting(false);
      return;
    }
    let stopped = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const st = await fetchModelStatus();
        if (stopped) {
          return;
        }
        // "unloading" is the moment before a reload: the request waits for both.
        setWaiting(st.state === "loading" || st.state === "unloading");
      } catch {
        // A failed status check changes nothing; the request reports its own failure.
      }
      if (!stopped) {
        timer = window.setTimeout(() => void poll(), POLL_MS);
      }
    };
    timer = window.setTimeout(() => void poll(), FIRST_CHECK_MS);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [busy]);
  return waiting;
}
