/**
 * The Gate's card: its knobs, its transfer curve with the sound's level on it, and a
 * gain-reduction meter. The curve follows the knobs at once (chain/gate.ts); the level and the
 * reduction are measured by the backend from the module's render and arrive with it (ADR 0029).
 */

import React from "react";
import { gateSettings, gateTransferDb } from "../gate";
import { markedReadout, ReductionReadout, TransferGraph, useMarkedHop, type DynamicsLive } from "./DynamicsParts";
import { LevelInfo, ParamKnob, paramsWithDefaults, schemaOf, type CardProps } from "./params";

/** The graph's level range (dB): input and output, bottom-left to top-right. */
const GRAPH_MIN_DB = -90;

export const GateCard: React.FC<CardProps & { live: DynamicsLive | null }> = (p) => {
  const s = gateSettings({ ...p.module, params: paramsWithDefaults(p) });
  const trace = p.live?.trace ?? null;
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
        <ReductionReadout db={gainDb} now={now} rangeDb={meterRangeDb} live={p.live} />
        <LevelInfo info={p.info} />
      </div>
    </div>
  );
};
