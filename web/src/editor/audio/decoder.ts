/** AudioContext management and audio decoding for the SFX Studio Editor. */

let ctx: AudioContext | null = null;

export function editorAudioContext(): AudioContext {
  if (!ctx) {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext: typeof AudioContext })
        .webkitAudioContext;
    ctx = new AudioCtx();
  }
  if (ctx.state === "suspended") {
    void ctx.resume();
  }
  return ctx;
}

export function formatDuration(samples: number, sampleRate: number): string {
  const s = Math.max(0, samples / Math.max(1, sampleRate));
  const m = Math.floor(s / 60);
  const rem = (s - m * 60).toFixed(2);
  return `${m}:${rem.padStart(5, "0")}`;
}
