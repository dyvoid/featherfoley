/**
 * Requests that follow a drag or a slider (ADR 0029 decision 3): one in flight at a time, and
 * only the latest of those asked for meanwhile waits behind it; the ones it replaced are never
 * sent. Each answer is handed over as it arrives, so the view follows the drag a round trip
 * behind and settles on the latest request.
 */
export interface Coalescer<Req> {
  /** Ask for `req`: now when nothing is in flight, else once the request in flight ends. */
  request(req: Req): void;
  /** Drop the waiting request; an answer still in flight is ignored. */
  cancel(): void;
}

export function coalescer<Req, Res>(
  run: (req: Req) => Promise<Res>,
  onResult: (res: Res, req: Req) => void,
  onError: (err: unknown) => void
): Coalescer<Req> {
  let busy = false;
  let waiting: { req: Req } | null = null;
  let epoch = 0;
  const start = (req: Req): void => {
    busy = true;
    const mine = epoch;
    run(req)
      .then(
        (res) => {
          if (mine === epoch) {
            onResult(res, req);
          }
        },
        (err: unknown) => {
          if (mine === epoch) {
            onError(err);
          }
        }
      )
      .finally(() => {
        busy = false;
        const next = waiting;
        waiting = null;
        if (next) {
          start(next.req);
        }
      });
  };
  return {
    request(req) {
      if (busy) {
        waiting = { req };
      } else {
        start(req);
      }
    },
    cancel() {
      epoch += 1;
      waiting = null;
    },
  };
}
