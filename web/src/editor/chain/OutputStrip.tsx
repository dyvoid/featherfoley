import React, { useState } from "react";
import { DsRange } from "../../components/DsRange";
import { OutputMeter } from "./OutputMeter";
import { OUTPUT_FADER_STEPS, type OutputScale } from "./outputScale";

interface OutputStripProps {
  /** The fader's and the meter's scale, on the backend's range. */
  scale: OutputScale;
  gainDb: number;
  /** `burst`: a drag or key (merges into one undo step), not a reset. */
  onGain: (db: number, burst: boolean) => void;
  /** Peak of the rendered output (dBFS): the box's number until something plays. */
  renderedPeakDbfs: number;
  getMeters: () => readonly AnalyserNode[] | null;
  channels: number;
  playing: boolean;
}

/**
 * The chain's master strip, laid out like a DAW's: a peak box that lights red on a clip and holds
 * until clicked, a vertical fader and a meter sharing one dB scale (outputScale.ts), and the
 * fader's value below.
 */
export const OutputStrip: React.FC<OutputStripProps> = ({
  scale,
  gainDb,
  onGain,
  renderedPeakDbfs,
  getMeters,
  channels,
  playing,
}) => {
  const [heldDb, setHeldDb] = useState(-Infinity);
  const [clearToken, setClearToken] = useState(0);
  const live = heldDb > -Infinity;
  const peakDb = live ? heldDb : renderedPeakDbfs;
  const clipped = peakDb > 0.0001;
  const reset = () => onGain(0, false);
  const { dbToPos, dbToStep, formatDb, formatScaleLabel, stepToDb } = scale;

  return (
    <>
      <button
        type="button"
        className={`sfx-output-peak ds-tnum ${clipped ? "clip" : ""}`}
        aria-label={`Peak ${formatDb(peakDb)} dB${clipped ? ", clipped" : ""}. Click to clear.`}
        title={
          live
            ? "Highest live peak (dBFS). Click to clear."
            : "Peak of the rendered output (dBFS). Highest live peak once it plays."
        }
        onClick={() => setClearToken((t) => t + 1)}
      >
        {formatDb(peakDb)}
      </button>
      <div className="sfx-output-body">
        <div className="sfx-output-scale" aria-hidden="true">
          {scale.labels.map((db) => (
            <span key={db} style={{ bottom: `${dbToPos(db) * 100}%` }}>
              {formatScaleLabel(db)}
            </span>
          ))}
        </div>
        <div className="sfx-output-fader">
          {scale.labels.map((db) => (
            <i
              key={db}
              className={`sfx-output-tick ${db === 0 ? "unity" : ""}`}
              style={{ bottom: `${dbToPos(db) * 100}%` }}
              aria-hidden="true"
            />
          ))}
          <DsRange
            aria-label="Output gain (dB)"
            aria-orientation="vertical"
            aria-valuetext={`${formatDb(gainDb)} dB`}
            min={0}
            max={OUTPUT_FADER_STEPS}
            step={1}
            value={dbToStep(gainDb)}
            onChange={(e) => onGain(stepToDb(Number(e.target.value)), true)}
            onDoubleClick={reset}
            onReset={reset}
          />
        </div>
        <OutputMeter
          scale={scale}
          getMeters={getMeters}
          channels={channels}
          playing={playing}
          renderedPeakDbfs={renderedPeakDbfs}
          onHoldChange={setHeldDb}
          clearToken={clearToken}
        />
      </div>
      <div className="sfx-output-readout">
        <span className="sfx-output-value ds-tnum">{`${formatDb(gainDb)} dB`}</span>
        <span className="sfx-output-caption">Gain</span>
      </div>
    </>
  );
};
