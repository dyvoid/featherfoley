/**
 * The Compressor's card: its knobs, its transfer curve with the sound's level on it, and a
 * gain-reduction meter. Everything drawn follows the knobs at once (ADR 0017): the curve is a
 * pure function of the parameters, and the level and reduction come from running the
 * compressor's own detector over the sound reaching it (chain/compressor.ts).
 */

import React from "react";
import { compressorSettings, transferDb, useCompressorTrace } from "../compressor";
import { markedReadout, ReductionMeter, TransferGraph, useMarkedHop, type DynamicsLive } from "./DynamicsParts";
import {
  isShown,
  LevelInfo,
  ParamChoice,
  ParamKnob,
  ParamSwitch,
  paramsWithDefaults,
  schemaOf,
  type CardProps,
} from "./params";

/** The graph's level range (dB): input and output, bottom-left to top-right. */
const GRAPH_MIN_DB = -60;
/** The meter's range (dB of reduction). */
export const METER_RANGE_DB = 24;

export const CompressorCard: React.FC<CardProps & { live: DynamicsLive | null }> = (p) => {
  const s = compressorSettings({ ...p.module, params: paramsWithDefaults(p) });
  const trace = useCompressorTrace(p.live?.input ?? null, p.live?.sampleRate ?? 48000, s);
  const { levelDb, gainDb, now } = markedReadout(trace, useMarkedHop(trace, p.live));
  const auto = isShown(p, schemaOf(p.def, "makeup_db")) === false;
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="threshold_db" />
        <ParamKnob p={p} k="ratio" />
        <ParamKnob p={p} k="knee_db" />
      </div>
      <div className="sfx-card-col">
        <ParamKnob p={p} k="attack_ms" />
        <ParamKnob p={p} k="release_ms" />
        <ParamKnob p={p} k="mix_pct" />
      </div>
      <div className="sfx-card-col">
        <TransferGraph
          transfer={(db) => transferDb(db, s)}
          thresholdDb={s.thresholdDb}
          kneeDb={s.kneeDb}
          minDb={GRAPH_MIN_DB}
          levelDb={levelDb}
          now={now}
          label={`Compressor curve: threshold ${s.thresholdDb.toFixed(1)} dB, ratio ${s.ratio.toFixed(1)}:1, knee ${s.kneeDb.toFixed(1)} dB`}
        />
        <ReductionMeter db={gainDb} now={now} rangeDb={METER_RANGE_DB} />
        {!p.live?.input && p.live?.hint && <p className="sfx-card-hint sfx-dyn-hint">{p.live.hint}</p>}
        <LevelInfo info={p.info} />
      </div>
      <div className="sfx-card-col sfx-dyn-side">
        <ParamSwitch p={p} k="auto_makeup" />
        {auto ? (
          <div className="sfx-card-note ds-tnum sfx-comp-makeup">Makeup +{s.makeupDb.toFixed(1)} dB</div>
        ) : (
          <ParamKnob p={p} k="makeup_db" />
        )}
        <ParamChoice p={p} k="detection" />
      </div>
    </div>
  );
};
