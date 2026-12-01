import React, { useEffect, useRef } from "react";

/**
 * The Output strip's level meter: live while the Studio plays, one bar per channel, like a
 * DAW's master meter. Peak bars attack at once and fall at 24 dB/s; a hold line stays 1.5 s;
 * the RMS fill is smoothed over ~300 ms; a clip light holds 2 s after a sample over 0 dBFS.
 * Stopped, the bars fall back and a faint tick marks the rendered output's peak.
 */

interface OutputMeterProps {
  /** The transport's meter taps, or null before anything played. */
  getMeters: () => readonly AnalyserNode[] | null;
  channels: number;
  playing: boolean;
  /** Peak of the rendered output (dBFS), for the tick shown when stopped. */
  renderedPeakDbfs: number;
}

const FLOOR_DB = -60;
const FALL_DB_PER_S = 24;
const HOLD_S = 1.5;
const CLIP_HOLD_S = 2;
const RMS_TAU_S = 0.3;

const toPct = (db: number) => Math.max(0, Math.min(100, ((db - FLOOR_DB) / -FLOOR_DB) * 100));
const toDb = (lin: number) => (lin > 1e-6 ? 20 * Math.log10(lin) : -120);

export const OutputMeter: React.FC<OutputMeterProps> = ({
  getMeters,
  channels,
  playing,
  renderedPeakDbfs,
}) => {
  const n = Math.max(1, Math.min(2, channels));
  const peakEls = useRef<(HTMLSpanElement | null)[]>([]);
  const rmsEls = useRef<(HTMLSpanElement | null)[]>([]);
  const holdEls = useRef<(HTMLSpanElement | null)[]>([]);
  const clipEl = useRef<HTMLSpanElement | null>(null);
  const getMetersRef = useRef(getMeters);
  getMetersRef.current = getMeters;

  useEffect(() => {
    const state = Array.from({ length: n }, () => ({
      peak: FLOOR_DB,
      rms: FLOOR_DB,
      hold: FLOOR_DB,
      holdAt: 0,
    }));
    let clipAt = -Infinity;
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
          if (peak > 1) {
            clipAt = now;
          }
        }
        s.peak = peakDb >= s.peak ? peakDb : Math.max(peakDb, s.peak - FALL_DB_PER_S * dt);
        const k = 1 - Math.exp(-dt / RMS_TAU_S);
        s.rms = Math.max(FLOOR_DB, s.rms + (Math.max(FLOOR_DB, rmsDb) - s.rms) * k);
        if (s.peak >= s.hold || (now - s.holdAt) / 1000 > HOLD_S) {
          s.hold = Math.max(s.peak, s.hold - FALL_DB_PER_S * dt);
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
      if (clipEl.current) {
        clipEl.current.classList.toggle("on", (now - clipAt) / 1000 < CLIP_HOLD_S);
      }
      const settled = !playing && state.every((s) => s.peak <= FLOOR_DB && s.rms <= FLOOR_DB + 0.1);
      if (!settled) {
        raf = requestAnimationFrame(draw);
      }
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [playing, n]);

  return (
    <div className="sfx-output-meter" aria-hidden="true">
      <span className="sfx-output-meter-clip" ref={clipEl} />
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
