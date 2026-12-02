// The loop bake (web/src/editor/audio/loopdsp.ts), tested directly in Node: no page needed.
// A ramp source (src[i] = i) shows where every output sample comes from, so a seamless loop
// is one whose wrap continues the source and that plays each source sample once per cycle.
import { expect, test } from "@playwright/test";
import { bakeLoop, loopLayout, type BakeMode } from "../src/editor/audio/loopdsp";

const N = 2000;
const S = 600;
const E = 1400;
const F = 100;
const ramp = Float32Array.from({ length: N }, (_, i) => i);
const bake = (mode: BakeMode, fadeLength = F, start = S, end = E) =>
  bakeLoop([ramp], { start, end, fadeLength, curve: "linear", mode });

test.describe("loop bake", () => {
  test("Pre-roll: the end fades into the audio before S; the wrap continues into S", () => {
    const r = bake("pre");
    const o = r.buffers[0];
    expect(r.mode).toBe("pre");
    expect(o.length).toBe(E - S);
    expect(o[0]).toBe(S);
    expect(o[o.length - F - 1]).toBe(E - F - 1); // untouched up to the fade
    // The last sample is (almost) the one before S: the wrap to S is continuous.
    expect(Math.abs(o[o.length - 1] - (S - 1))).toBeLessThan(5);
  });

  test("Post-roll: the start fades in from the audio after E; the wrap continues from E - 1", () => {
    const r = bake("post");
    const o = r.buffers[0];
    expect(r.mode).toBe("post");
    expect(r.fadeAtHead).toBe(true);
    expect(o.length).toBe(E - S);
    expect(o[o.length - 1]).toBe(E - 1);
    expect(Math.abs(o[0] - E)).toBeLessThan(5);
    expect(o[F]).toBe(S + F); // untouched after the fade
  });

  test("Internal: no outside audio, no repeated head, a continuous wrap, one fade shorter", () => {
    const r = bake("head");
    const o = r.buffers[0];
    expect(r.mode).toBe("head");
    expect(r.headSkip).toBe(F);
    expect(o.length).toBe(E - S - F);
    // Starts after the head, which became the tail's fade-in material.
    expect(o[0]).toBe(S + F);
    expect(o[o.length - F - 1]).toBe(E - F - 1);
    // The last sample is (almost) S + F - 1: the wrap to S + F is continuous.
    expect(Math.abs(o[o.length - 1] - (S + F - 1))).toBeLessThan(5);
  });

  test("Internal crossfades are at most half the region", () => {
    const r = bake("head", 600);
    expect(r.headSkip).toBe((E - S) / 2);
    expect(r.buffers[0].length).toBe((E - S) / 2);
  });

  test("Auto picks Pre-roll, else Post-roll, else Internal, by room in the file", () => {
    expect(bake("auto").mode).toBe("pre");
    expect(bake("auto", F, 50, 1400).mode).toBe("post"); // no room before S
    expect(bake("auto", F, 50, 1950).mode).toBe("head"); // no room on either side
    // A requested placement without room falls back the same way.
    expect(bake("pre", F, 50, 1400).mode).toBe("post");
  });

  test("loopLayout matches the bake", () => {
    for (const mode of ["auto", "pre", "post", "head"] as const) {
      const r = bake(mode);
      const l = loopLayout(S, E, F, mode, N);
      expect(l.mode).toBe(r.mode);
      expect(l.headSkip).toBe(r.headSkip);
      expect(l.length).toBe(r.buffers[0].length);
    }
  });
});
