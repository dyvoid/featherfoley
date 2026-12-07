/**
 * The Limiter's card: its knobs, its transfer curve with the sound's level on it, and a
 * gain-reduction meter. The curve follows the knobs at once (chain/limiter.ts); the level and the
 * reduction are measured by the backend from the module's render and arrive with it (ADR 0029).
 */

import React from "react";
import { limiterSettings, limiterTransferDb } from "../limiter";
import { markedReadout, ReductionReadout, TransferGraph, useMarkedHop, type DynamicsLive } from "./DynamicsParts";
import { ParamKnob, paramsWithDefaults, type CardProps } from "./params";

/** The graph's level range (dB): input and output, bottom-left to top-right. */
const GRAPH_MIN_DB = -60;
/** The meter's range (dB of reduction). */
const METER_RANGE_DB = 24;

export const LimiterCard: React.FC<CardProps & { live: DynamicsLive | null }> = (p) => {
  const s = limiterSettings({ ...p.module, params: paramsWithDefaults(p) });
  const trace = p.live?.trace ?? null;
  const { levelDb, gainDb, now } = markedReadout(trace, useMarkedHop(trace, p.live));
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="drive_db" />
        <ParamKnob p={p} k="ceiling_db" />
      </div>
      <div className="sfx-card-col">
        <ParamKnob p={p} k="attack_ms" />
        <ParamKnob p={p} k="release_ms" />
      </div>
      <div className="sfx-card-col">
        <TransferGraph
          transfer={(db) => limiterTransferDb(db, s)}
          thresholdDb={s.ceilingDb - s.driveDb}
          kneeDb={0}
          minDb={GRAPH_MIN_DB}
          levelDb={levelDb}
          now={now}
          label={`Limiter curve: drive ${s.driveDb.toFixed(1)} dB, ceiling ${s.ceilingDb.toFixed(1)} dB`}
        />
        <ReductionReadout db={gainDb} now={now} rangeDb={METER_RANGE_DB} live={p.live} />
      </div>
    </div>
  );
};
