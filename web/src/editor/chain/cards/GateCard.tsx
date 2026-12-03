/**
 * The Gate's card: its knobs, its transfer curve with the sound's level on it, and a
 * gain-reduction meter. Everything drawn follows the knobs at once (ADR 0017): the curve is a
 * pure function of the parameters, and the level and reduction come from running the gate's own
 * detector over the sound reaching it (chain/gate.ts).
 */

import React from "react";
import { gateSettings, gateTransferDb, useGateTrace } from "../gate";
import { markedReadout, ReductionMeter, TransferGraph, useMarkedHop, type DynamicsLive } from "./DynamicsParts";
import { LevelInfo, ParamKnob, paramsWithDefaults, schemaOf, type CardProps } from "./params";

/** The graph's level range (dB): input and output, bottom-left to top-right. */
const GRAPH_MIN_DB = -90;

export const GateCard: React.FC<CardProps & { live: DynamicsLive | null }> = (p) => {
  const s = gateSettings({ ...p.module, params: paramsWithDefaults(p) });
  const trace = useGateTrace(p.live?.input ?? null, p.live?.sampleRate ?? 48000, s);
  const { levelDb, gainDb, now } = markedReadout(trace, useMarkedHop(trace, p.live));
  // A full meter is the most the Range control allows.
  const meterRangeDb = Number(schemaOf(p.def, "range_db").maximum ?? 80);
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="threshold_db" />
        <ParamKnob p={p} k="ratio" />
        <ParamKnob p={p} k="knee_db" />
      </div>
      <div className="sfx-card-col">
        <ParamKnob p={p} k="range_db" />
        <ParamKnob p={p} k="attack_ms" />
        <ParamKnob p={p} k="release_ms" />
      </div>
      <div className="sfx-card-col">
        <TransferGraph
          transfer={(db) => gateTransferDb(db, s)}
          thresholdDb={s.thresholdDb}
          kneeDb={s.kneeDb}
          minDb={GRAPH_MIN_DB}
          levelDb={levelDb}
          now={now}
          label={`Gate curve: threshold ${s.thresholdDb.toFixed(1)} dB, ratio ${s.ratio.toFixed(1)}:1, range ${s.rangeDb.toFixed(1)} dB, knee ${s.kneeDb.toFixed(1)} dB`}
        />
        <ReductionMeter db={gainDb} now={now} rangeDb={meterRangeDb} />
        {!p.live?.input && p.live?.hint && <p className="sfx-card-hint sfx-dyn-hint">{p.live.hint}</p>}
        <LevelInfo info={p.info} />
      </div>
    </div>
  );
};
