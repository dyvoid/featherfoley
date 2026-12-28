// The delta's gain compensation (ADR 0034), checked in Node: deltaOf takes a module's Mix and its
// fixed gain back out, so what is left is only what the module removed. The backend's side (each
// module's delta_gain_db and a null test per module) is tests/test_fx_delta.py.
import { expect, test } from "@playwright/test";
import { deltaOf } from "../src/editor/audio/delta";

const N = 256;
const input = [Float32Array.from({ length: N }, (_, i) => 0.5 * Math.sin(i / 7))];

/** A module's output after its Mix: `removed` taken off, then `gainDb` added, blended by `mix`. */
function rendered(mix: number, gainDb: number, removed: (i: number) => number): Float32Array[] {
  const g = 10 ** (gainDb / 20);
  return input.map((x) => x.map((v, i) => (1 - mix) * v + mix * g * (v - removed(i))));
}

const peak = (chs: Float32Array[]) => Math.max(...chs.map((ch) => Math.max(...ch.map(Math.abs))));

test("an untouched sound gives a silent delta at any Mix and gain", () => {
  for (const mix of [0, 0.25, 0.6, 1]) {
    for (const gainDb of [0, 6, 12, 24]) {
      const d = deltaOf(input, rendered(mix, gainDb, () => 0), mix, gainDb);
      expect(peak(d), `mix ${mix}, gain ${gainDb} dB`).toBeLessThan(1e-6);
    }
  }
});

test("the delta is what the module removed, scaled by the Mix", () => {
  const removed = (i: number) => (i % 16 === 0 ? 0.2 : 0);
  for (const mix of [0, 0.5, 1]) {
    const d = deltaOf(input, rendered(mix, 9, removed), mix, 9);
    for (let i = 0; i < N; i++) {
      expect(Math.abs(d[0][i] - mix * removed(i))).toBeLessThan(1e-6);
    }
  }
});

test("the output gain stays out of the delta", () => {
  const removed = (i: number) => (i % 16 === 0 ? 0.2 : 0);
  for (const outputGainDb of [-24, 6, 24]) {
    const g = 10 ** (outputGainDb / 20);
    const out = rendered(0.5, 9, removed).map((ch) => ch.map((v) => v * g));
    const d = deltaOf(input, out, 0.5, 9, outputGainDb);
    for (let i = 0; i < N; i++) {
      expect(Math.abs(d[0][i] - 0.5 * removed(i))).toBeLessThan(1e-5);
    }
  }
});

test("with no Mix or gain it is the input minus the output", () => {
  const out = [input[0].map((v) => v * 0.5)];
  const d = deltaOf(input, out);
  for (let i = 0; i < N; i++) {
    expect(d[0][i]).toBeCloseTo(input[0][i] - out[0][i], 7);
  }
});
