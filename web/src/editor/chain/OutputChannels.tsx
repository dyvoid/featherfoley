import React from "react";
import { DsSelect } from "../../components/DsSelect";
import type { FxOutputInfo, MonoMode } from "../audio/fxClient";
import type { MonoModeOption } from "./registry";

/** What the closed switch shows in the narrow Output header; the list has the full names. */
const SHORT_LABEL: Record<MonoMode, string> = { off: "St", mix: "M", left: "L", right: "R" };

/**
 * The output's channels (ADR 0039): keep them, or fold them to mono (mixed, left or right) for
 * what plays, saves and downloads. A mix that cancels out-of-phase content outlines the switch
 * in the warning colour, and the tooltip says why.
 */
export const OutputChannels: React.FC<{
  mono: MonoMode;
  /** The modes the backend offers. */
  modes: readonly MonoModeOption[];
  onMono: (mode: MonoMode) => void;
  /** Channels of the source: a mono source has nothing to fold, so the switch is disabled. */
  sourceChannels: number;
  /** What the last render's output stage reported (a mono mix's loss). */
  outputInfo: FxOutputInfo;
}> = ({ mono, modes, onMono, sourceChannels, outputInfo }) => {
  const single = sourceChannels === 1;
  const cancels = mono === "mix" && Boolean(outputInfo.mono_cancels);
  const loss = Math.abs(outputInfo.mono_loss_db ?? 0).toFixed(1);
  const options = single
    ? [{ value: mono, label: "Mono" }]
    : modes.map((m) => ({ value: m.value, label: m.label }));
  const picked = modes.find((m) => m.value === mono);
  const title = single
    ? "The sound is already mono."
    : cancels
      ? `Out-of-phase content cancels in the mono mix: it is ${loss} dB quieter than its channels. Left or Right keeps one channel whole.`
      : `Output channels, for playback, saves and downloads: ${picked?.description ?? ""}`;
  return (
    <div className={`sfx-output-channels ${cancels ? "warn" : ""}`} title={title}>
      <DsSelect
        value={mono}
        options={options}
        valueLabel={single ? SHORT_LABEL.mix : SHORT_LABEL[mono]}
        onChange={(v) => onMono(v as MonoMode)}
        disabled={single}
        width="100%"
        height={28}
        align="end"
        ariaLabel="Output channels"
      />
      <span className="sfx-output-warning" role="status">
        {cancels ? "Cancels" : ""}
      </span>
    </div>
  );
};
