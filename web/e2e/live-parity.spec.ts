// The formulas the browser keeps for live drag indicators (ADR 0029 decision 2), checked in Node
// against what the backend gives for the same cases. tests/fixtures/live_parity.json holds the
// cases and the backend's answers; tests/test_live_parity.py keeps it current with the backend.
import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { eqResponseCurveDb } from "../src/editor/audio/eq";
import { fadeInGain, fadeOutGain, type FadeCurve } from "../src/editor/audio/fades";
import { autoMakeupDb, staticGainDb } from "../src/editor/chain/compressor";
import { deessFrequencyOption, type DeEsserTables } from "../src/editor/chain/deesser";
import { eqSpecFromParams } from "../src/editor/chain/eqParams";
import { gateStaticGainDb } from "../src/editor/chain/gate";
import { limiterStaticGainDb } from "../src/editor/chain/limiter";
import { clipCurve, clipKneeStart, clipThreshold } from "../src/editor/liveParams";

interface Fixture {
  compressor_static_gain: { level_db: number; threshold_db: number; ratio: number; knee_db: number; gain_db: number }[];
  compressor_auto_makeup: { threshold_db: number; ratio: number; knee_db: number; makeup_db: number }[];
  gate_static_gain: {
    level_db: number;
    threshold_db: number;
    ratio: number;
    knee_db: number;
    range_db: number;
    gain_db: number;
  }[];
  limiter_static_gain: { level_db: number; drive_db: number; ceiling_db: number; gain_db: number }[];
  deesser_tables: DeEsserTables;
  deesser_frequency: { frequency_hz: number; sample_rate: number; option: number; hz: number }[];
  clip_threshold: { peak: number; reduction_db: number; max_reduction_db: number; threshold: number | null }[];
  clip_curve: { reduction_db: number; knee: number; x: number[]; y: number[] }[];
  eq_response: {
    params: Record<string, unknown>;
    sample_rate: number;
    freqs_hz: number[];
    response_db: number[];
  }[];
  fades: { curve: FadeCurve; t: number[]; fade_in: number[]; fade_out: number[] }[];
}

const fx: Fixture = JSON.parse(
  readFileSync(new URL("../../tests/fixtures/live_parity.json", import.meta.url), "utf-8")
);

/** Within `tol` of the backend's value, naming the case on failure. */
function near(got: number, want: number, tol: number, what: string): void {
  expect(Math.abs(got - want), `${what}: got ${got}, backend ${want}`).toBeLessThanOrEqual(tol);
}

test("the Compressor's static curve and Auto makeup match the backend", () => {
  for (const c of fx.compressor_static_gain) {
    near(staticGainDb(c.level_db, c.threshold_db, c.ratio, c.knee_db), c.gain_db, 1e-9, JSON.stringify(c));
  }
  for (const c of fx.compressor_auto_makeup) {
    near(autoMakeupDb(c.threshold_db, c.ratio, c.knee_db), c.makeup_db, 1e-9, JSON.stringify(c));
  }
});

test("the Gate's static curve matches the backend", () => {
  for (const c of fx.gate_static_gain) {
    const s = { thresholdDb: c.threshold_db, ratio: c.ratio, kneeDb: c.knee_db, rangeDb: c.range_db };
    near(gateStaticGainDb(c.level_db, s), c.gain_db, 1e-9, JSON.stringify(c));
  }
});

test("the Limiter's static curve matches the backend", () => {
  for (const c of fx.limiter_static_gain) {
    near(limiterStaticGainDb(c.level_db, c.drive_db, c.ceiling_db), c.gain_db, 1e-9, JSON.stringify(c));
  }
});

test("the De-esser's split mapping matches the backend, on the table it serves", () => {
  for (const c of fx.deesser_frequency) {
    const got = deessFrequencyOption(c.frequency_hz, c.sample_rate, fx.deesser_tables);
    near(got.option, c.option, 1e-9, JSON.stringify(c));
    near(got.hz, c.hz, 1e-6, JSON.stringify(c));
  }
});

test("the Clipper's threshold matches the backend", () => {
  for (const c of fx.clip_threshold) {
    const got = clipThreshold(c.peak, c.reduction_db, c.max_reduction_db);
    if (c.threshold === null) {
      expect(got, JSON.stringify(c)).toBeNull();
    } else {
      near(got ?? NaN, c.threshold, 1e-12, JSON.stringify(c));
    }
  }
});

test("the Clipper's curve matches the backend", () => {
  for (const c of fx.clip_curve) {
    const t = 10 ** (-c.reduction_db / 20);
    const k = clipKneeStart(t, c.knee);
    c.x.forEach((x, i) => near(clipCurve(x, t, k), c.y[i], 1e-12, `${JSON.stringify({ ...c, x, y: c.y[i] })}`));
  }
});

test("the EQ's response curve matches the backend's filter design", () => {
  for (const c of fx.eq_response) {
    const got = eqResponseCurveDb(eqSpecFromParams(c.params, true), c.freqs_hz, c.sample_rate);
    c.freqs_hz.forEach((hz, i) => {
      // The browser's curve is float32.
      near(got[i], c.response_db[i], 1e-4, `${c.sample_rate} Hz rate, ${hz} Hz, ${JSON.stringify(c.params)}`);
    });
  }
});

test("the fade curves drawn over the waveform match the backend's", () => {
  for (const c of fx.fades) {
    c.t.forEach((t, i) => {
      near(fadeInGain(c.curve, t), c.fade_in[i], 1e-12, `${c.curve} in at ${t}`);
      near(fadeOutGain(c.curve, t), c.fade_out[i], 1e-12, `${c.curve} out at ${t}`);
    });
  }
});
