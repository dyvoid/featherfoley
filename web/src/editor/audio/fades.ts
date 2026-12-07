/**
 * Fade gain curves, drawn live over the waveform (ADR 0029 decision 2). They mirror
 * `fade_in_gain` and `fade_out_gain` in backend/fx/dsp.py, which renders every fade and
 * crossfade; e2e/live-parity.spec.ts checks the two agree.
 */

export type FadeCurve = "linear" | "equal-power" | "cosine";

export function fadeInGain(curve: FadeCurve, t: number): number {
  switch (curve) {
    case "linear":
      return t;
    case "equal-power":
      return Math.sin((t * Math.PI) / 2);
    case "cosine":
      return (1 - Math.cos(t * Math.PI)) / 2;
  }
}

export function fadeOutGain(curve: FadeCurve, t: number): number {
  switch (curve) {
    case "linear":
      return 1 - t;
    case "equal-power":
      return Math.cos((t * Math.PI) / 2);
    case "cosine":
      return (1 + Math.cos(t * Math.PI)) / 2;
  }
}
