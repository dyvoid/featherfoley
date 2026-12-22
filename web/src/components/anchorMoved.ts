/**
 * For a popup placed against the window: tells whether its anchor has moved since this call.
 * A scroll event arrives a frame after the scroll, so one already under way when the popup
 * opened still reaches its listeners; only a scroll that moved the anchor leaves it adrift.
 */
export function anchorMoved(anchor: Element): () => boolean {
  const at = anchor.getBoundingClientRect();
  return () => {
    const now = anchor.getBoundingClientRect();
    return Math.abs(now.top - at.top) > 0.5 || Math.abs(now.left - at.left) > 0.5;
  };
}
