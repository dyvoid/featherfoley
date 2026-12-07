import React, { useEffect, useRef } from "react";
import type { OutputScale } from "./outputScale";

/**
 * The Output strip's level meter: live while the Studio plays, one bar per channel, like a
 * DAW's master meter, on the fader's scale (outputScale.ts). Peak bars attack at once and fall at
 * 24 dB/s; a hold line stays 1.5 s; the RMS fill is smoothed over ~300 ms. The highest live peak
 * is reported through `onHoldChange` for the strip's peak box, which clears it (`clearToken`);
 * it also clears when playback starts. Stopped, the bars fall back and a faint tick marks the
 * rendered output's peak.
 */

interface OutputMeterProps {
  /** The fader's scale; its silent floor is the meter's floor. */
  scale: OutputScale;
  /** The transport's meter taps, or null before anything played. */
  getMeters: () => readonly AnalyserNode[] | null;
  channels: number;
  playing: boolean;
  /** Peak of the rendered output (dBFS), for the tick shown when stopped. */
  renderedPeakDbfs: number;
  /** The highest live peak (dBFS) since playback started or the last clear; -Infinity after. */
  onHoldChange: (db: number) => void;
  /** Change it to clear the held peak. */
  clearToken: number;
}

const FALL_DB_PER_S = 24;
const HOLD_S = 1.5;
const RMS_TAU_S = 0.3;

const toDb = (lin: number) => (lin > 1e-6 ? 20 * Math.log10(lin) : -120);

export const OutputMeter: React.FC<OutputMeterProps> = ({
  scale,
  getMeters,
  channels,
  playing,
  renderedPeakDbfs,
  onHoldChange,
  clearToken,
}) => {
  const n = Math.max(1, Math.min(2, channels));
  const FLOOR_DB = scale.range.silent_db;
  const toPct = (db: number) => scale.dbToPos(db) * 100;
  const peakEls = useRef<(HTMLSpanElement | null)[]>([]);
  const rmsEls = useRef<(HTMLSpanElement | null)[]>([]);
  const holdEls = useRef<(HTMLSpanElement | null)[]>([]);
  const getMetersRef = useRef(getMeters);
  getMetersRef.current = getMeters;
  const onHoldRef = useRef(onHoldChange);
  onHoldRef.current = onHoldChange;
  const heldDb = useRef(-Infinity);
  const stateRef = useRef<{
    n: number;
    floorDb: number;
    channels: { peak: number; rms: number; hold: number; holdAt: number }[];
  } | null>(null);

  useEffect(() => {
    if (playing) {
      heldDb.current = -Infinity;
      onHoldRef.current(-Infinity);
    }
  }, [playing]);
  useEffect(() => {
    heldDb.current = -Infinity;
    onHoldRef.current(-Infinity);
  }, [clearToken]);

  useEffect(() => {
    if (!stateRef.current || stateRef.current.n !== n || stateRef.current.floorDb !== FLOOR_DB) {
      stateRef.current = {
        n,
        floorDb: FLOOR_DB,
        channels: Array.from({ length: n }, () => ({
          peak: FLOOR_DB,
          rms: FLOOR_DB,
          hold: FLOOR_DB,
          holdAt: 0,
        })),
      };
    }
    const state = stateRef.current.channels;
    const buf = new Float32Array(2048);
    let last = performance.now();
    let raf = 0;
    const draw = (now: number) => {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const meters = playing ? getMetersRef.current() : null;
      for (let c = 0; c < n; c++) {
        const s = state[c];
        let peakDb = -120;
        let rmsDb = -120;
        const m = meters?.[c];
        if (m) {
          m.getFloatTimeDomainData(buf);
          let peak = 0;
          let sum = 0;
          for (let i = 0; i < buf.length; i++) {
            const a = Math.abs(buf[i]);
            if (a > peak) peak = a;
            sum += buf[i] * buf[i];
          }
          peakDb = toDb(peak);
          rmsDb = toDb(Math.sqrt(sum / buf.length));
          if (peakDb > FLOOR_DB && peakDb > heldDb.current + 0.05) {
            heldDb.current = peakDb;
            onHoldRef.current(peakDb);
          }
        }
        s.peak = peakDb >= s.peak ? peakDb : Math.max(FLOOR_DB, peakDb, s.peak - FALL_DB_PER_S * dt);
        const k = 1 - Math.exp(-dt / RMS_TAU_S);
        s.rms = Math.max(FLOOR_DB, s.rms + (Math.max(FLOOR_DB, rmsDb) - s.rms) * k);
        if (s.peak >= s.hold || (now - s.holdAt) / 1000 > HOLD_S) {
          s.hold = Math.max(FLOOR_DB, s.peak, s.hold - FALL_DB_PER_S * dt);
          if (s.peak >= s.hold) {
            s.holdAt = now;
          }
        }
        const pe = peakEls.current[c];
        const re = rmsEls.current[c];
        const he = holdEls.current[c];
        if (pe) pe.style.height = `${toPct(s.peak)}%`;
        if (re) re.style.height = `${toPct(s.rms)}%`;
        if (he) {
          he.style.bottom = `${toPct(s.hold)}%`;
          he.style.opacity = s.hold > FLOOR_DB + 0.5 ? "1" : "0";
        }
      }
      const settled = !playing && state.every((s) => s.peak <= FLOOR_DB && s.hold <= FLOOR_DB && s.rms <= FLOOR_DB + 0.1);
      if (!settled) {
        raf = requestAnimationFrame(draw);
      }
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
    // `scale` is one object per range (memoised by its owner); FLOOR_DB and toPct follow it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, n, scale]);

  return (
    <div className="sfx-output-meter" aria-hidden="true">
      <div className="sfx-output-meter-bars">
        {Array.from({ length: n }, (_, c) => (
          <div key={c} className="sfx-output-meter-bar">
            <span className="sfx-output-meter-peak" ref={(el) => void (peakEls.current[c] = el)} />
            <span className="sfx-output-meter-rms" ref={(el) => void (rmsEls.current[c] = el)} />
            <span className="sfx-output-meter-hold" ref={(el) => void (holdEls.current[c] = el)} />
            <span
              className="sfx-output-meter-rendered"
              style={{ bottom: `${toPct(renderedPeakDbfs)}%` }}
            />
          </div>
        ))}
      </div>
    </div>
  );
};
