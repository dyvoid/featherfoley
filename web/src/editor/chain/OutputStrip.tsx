import React, { useState } from "react";
import { AlertTriangle } from "lucide-react";
import { DsRange } from "../../components/DsRange";
import { DsSelect } from "../../components/DsSelect";
import type { FxOutputInfo, MonoMode } from "../audio/fxClient";
import { OutputMeter } from "./OutputMeter";
import { OUTPUT_FADER_STEPS, type OutputScale } from "./outputScale";
import type { MonoModeOption } from "./registry";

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
  /** The channel switch: its value, the modes the backend offers, and what to do on a pick. */
  mono: MonoMode;
  monoModes: readonly MonoModeOption[];
  onMono: (mode: MonoMode) => void;
  /** Channels of the source: a mono source has nothing to fold, so the switch is disabled. */
  sourceChannels: number;
  /** What the last render's output stage reported (a mono mix's loss). */
  outputInfo: FxOutputInfo;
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
  mono,
  monoModes,
  onMono,
  sourceChannels,
  outputInfo,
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
      {monoModes.length > 0 && (
        <MonoSwitch
          mono={mono}
          modes={monoModes}
          onMono={onMono}
          sourceChannels={sourceChannels}
          outputInfo={outputInfo}
        />
      )}
    </>
  );
};

/**
 * The output's channels (ADR 0039): keep them, or fold them to mono (mixed, left or right) for
 * what plays, saves and downloads. A mix that cancels out-of-phase content says so in place of
 * the caption.
 */
const MonoSwitch: React.FC<{
  mono: MonoMode;
  modes: readonly MonoModeOption[];
  onMono: (mode: MonoMode) => void;
  sourceChannels: number;
  outputInfo: FxOutputInfo;
}> = ({ mono, modes, onMono, sourceChannels, outputInfo }) => {
  const single = sourceChannels === 1;
  const cancels = mono === "mix" && Boolean(outputInfo.mono_cancels);
  const loss = outputInfo.mono_loss_db ?? 0;
  const options = single
    ? [{ value: mono, label: "Mono" }]
    : modes.map((m) => ({ value: m.value, label: m.label }));
  const picked = modes.find((m) => m.value === mono);
  return (
    <div
      className="sfx-output-channels"
      title={
        single
          ? "The sound is already mono."
          : `Output channels, for playback, saves and downloads: ${picked?.description ?? ""}`
      }
    >
      <DsSelect
        value={mono}
        options={options}
        onChange={(v) => onMono(v as MonoMode)}
        disabled={single}
        width="100%"
        height={28}
        ariaLabel="Output channels"
      />
      {cancels ? (
        <span
          className="sfx-output-warning"
          role="status"
          title={`Out-of-phase content cancels in the mono mix: it is ${Math.abs(loss).toFixed(1)} dB quieter than its channels. Left or Right keeps one channel whole.`}
        >
          <AlertTriangle size={12} aria-hidden="true" />
          Cancels
        </span>
      ) : (
        <span className="sfx-output-caption">Channels</span>
      )}
    </div>
  );
};
