/**
 * Preview playback via the Web Audio API for the SFX Studio Editor.
 *
 * Two modes share one output and feed an AnalyserNode for real-time metering:
 * - 'loop': the baked/processed loop buffer on repeat (seamless-loop audition).
 * - 'file': the full processed buffer from a cursor position, one-shot to EOF,
 *   or on repeat while file looping is on (the edit page's Loop toggle).
 */
/**
 * Length of the crossfade when what plays switches to different audio at the same position
 * (the edit's result and a module's delta, or one module's delta and another's).
 */
export const SWAP_CROSSFADE_S = 0.03;

export class StudioTransport {
  private ctx: AudioContext;
  private gain: GainNode;
  public readonly analyser: AnalyserNode;
  private split: ChannelSplitterNode;
  private mute: GainNode;
  private source: AudioBufferSourceNode | null = null;
  /** The playing source's own gain, for crossfades. */
  private voice: GainNode | null = null;
  /** Sources still fading out after a crossfade; stopped with everything else. */
  private fading: { source: AudioBufferSourceNode; voice: GainNode }[] = [];
  private loopBuffer: AudioBuffer | null = null;
  private fileBuffer: AudioBuffer | null = null;
  private _mode: "loop" | "file" = "loop";
  private startedAt = 0;
  private startOffset = 0;
  private _playing = false;
  private _fileLoop = false;

  /** Fired when 'file' playback reaches the end of the buffer. */
  onEnded: (() => void) | null = null;

  /**
   * Level meters of what is heard, left and right (a mono sound feeds only the first): a tap
   * after `analyser`, so takes played straight into it are metered too. They feed a muted gain
   * into the output, so the graph keeps pulling audio through them.
   */
  public readonly meters: readonly AnalyserNode[];

  constructor(ctx: AudioContext) {
    this.ctx = ctx;
    this.gain = ctx.createGain();
    this.analyser = ctx.createAnalyser();
    this.analyser.fftSize = 64;
    this.analyser.smoothingTimeConstant = 0.76;
    this.gain.connect(this.analyser);
    this.analyser.connect(ctx.destination);
    const split = ctx.createChannelSplitter(2);
    const mute = ctx.createGain();
    mute.gain.value = 0;
    mute.connect(ctx.destination);
    this.analyser.connect(split);
    this.split = split;
    this.mute = mute;
    this.meters = [0, 1].map((ch) => {
      const m = ctx.createAnalyser();
      m.fftSize = 2048; // ~43 ms at 48 kHz: covers a frame, so no peak falls between reads
      split.connect(m, ch);
      m.connect(mute);
      return m;
    });
  }

  get playing(): boolean {
    return this._playing;
  }

  get mode(): "loop" | "file" {
    return this._mode;
  }

  setVolume(linearGain: number): void {
    this.gain.gain.setTargetAtTime(
      Math.max(0, Math.min(2, linearGain)),
      this.ctx.currentTime,
      0.015
    );
  }

  makeBuffer(
    channels: readonly Float32Array[],
    sampleRate: number
  ): AudioBuffer {
    const numCh = Math.max(1, channels.length);
    const len = Math.max(1, channels[0]?.length ?? 1);
    const b = this.ctx.createBuffer(numCh, len, sampleRate);
    channels.forEach((ch, i) => b.getChannelData(i).set(ch));
    return b;
  }

  /**
   * Swap in a newly baked loop buffer. If loop playback is running it
   * continues at the same relative position; file audition is left alone.
   */
  setLoopAudio(buffer: AudioBuffer): void {
    const pos = this.positionSamples();
    const wasLooping = this._playing && this._mode === "loop";
    if (wasLooping) {
      this.stopInternal(false);
    }
    this.loopBuffer = buffer;
    if (wasLooping && buffer.length > 0) {
      this.startSource("loop", pos !== null ? pos % buffer.length : 0);
    }
  }

  /**
   * The audio 'file' mode plays (the edit's result, or a module's delta). A running file
   * playback continues at the same position: a hard cut by default (a new render of the same
   * audio), or a crossfade of `crossfadeS` seconds when it switches to different audio.
   */
  setFileAudio(buffer: AudioBuffer, crossfadeS = 0): void {
    const pos = this.positionSamples();
    const wasFilePlaying = this._playing && this._mode === "file";
    const fade = wasFilePlaying && crossfadeS > 0 && buffer.length > 0;
    if (wasFilePlaying && !fade) {
      this.stopInternal(false);
    }
    this.fileBuffer = buffer;
    if (wasFilePlaying && buffer.length > 0) {
      this.startSource(
        "file",
        pos !== null ? Math.min(pos, buffer.length - 1) : 0,
        fade ? crossfadeS : 0
      );
    }
  }

  /** Repeat the whole file in 'file' mode; a running file playback switches in place. */
  setFileLoop(on: boolean): void {
    if (on === this._fileLoop) {
      return;
    }
    const wasFilePlaying = this._playing && this._mode === "file";
    const pos = wasFilePlaying ? this.positionSamples() : null;
    this._fileLoop = on;
    if (wasFilePlaying) {
      this.startSource("file", pos ?? 0);
    }
  }

  playLoop(offsetSamples = 0): void {
    if (this.ctx.state === "suspended") {
      void this.ctx.resume();
    }
    this.startSource("loop", offsetSamples);
  }

  playFile(fromSample: number): void {
    if (this.ctx.state === "suspended") {
      void this.ctx.resume();
    }
    this.startSource("file", fromSample);
  }

  /** Start `mode`'s buffer at an offset; with `crossfadeS`, the playing source fades out. */
  private startSource(mode: "loop" | "file", offsetSamples: number, crossfadeS = 0): void {
    const buffer = mode === "loop" ? this.loopBuffer : this.fileBuffer;
    if (!buffer || buffer.length === 0) {
      return;
    }
    const now = this.ctx.currentTime;
    if (crossfadeS > 0 && this.source && this.voice) {
      this.fadeOut(this.source, this.voice, now, crossfadeS);
      this.source = null;
      this.voice = null;
    } else {
      this.stopInternal(false);
    }
    const offset = Math.max(
      0,
      Math.min(Math.round(offsetSamples), buffer.length - 1)
    );
    const s = this.ctx.createBufferSource();
    s.buffer = buffer;
    s.loop = mode === "loop" || this._fileLoop;
    if (mode === "file") {
      s.onended = () => {
        if (this.source !== s) {
          return;
        }
        this.source = null;
        this.voice?.disconnect();
        this.voice = null;
        this._playing = false;
        this.startOffset = buffer.length;
        this.onEnded?.();
      };
    }
    const voice = this.ctx.createGain();
    if (crossfadeS > 0) {
      voice.gain.setValueAtTime(0, now);
      voice.gain.linearRampToValueAtTime(1, now + crossfadeS);
    }
    s.connect(voice);
    voice.connect(this.gain);
    s.start(now, offset / buffer.sampleRate);
    this._mode = mode;
    this.startedAt = now;
    this.startOffset = offset;
    this.source = s;
    this.voice = voice;
    this._playing = true;
  }

  private fadeOut(s: AudioBufferSourceNode, voice: GainNode, now: number, lengthS: number): void {
    voice.gain.cancelScheduledValues(now);
    voice.gain.setValueAtTime(voice.gain.value, now);
    voice.gain.linearRampToValueAtTime(0, now + lengthS);
    const entry = { source: s, voice };
    this.fading.push(entry);
    try {
      s.stop(now + lengthS);
    } catch {
      // already stopped
    }
    s.onended = () => {
      this.fading = this.fading.filter((f) => f !== entry);
      s.disconnect();
      voice.disconnect();
    };
  }

  stop(): void {
    this.stopInternal(true);
  }

  /** Pause keeps the offset — the next play resumes where it stopped. */
  pause(): void {
    const pos = this.positionSamples();
    this.stopInternal(false);
    if (pos !== null) {
      this.startOffset = pos;
    }
  }

  private stopInternal(resetOffset: boolean): void {
    const s = this.source;
    const voice = this.voice;
    this.source = null;
    this.voice = null;
    for (const f of [...this.fading, ...(s && voice ? [{ source: s, voice }] : [])]) {
      f.source.onended = null;
      try {
        f.source.stop();
      } catch {
        // already stopped
      }
      f.source.disconnect();
      f.voice.disconnect();
    }
    this.fading = [];
    this._playing = false;
    if (resetOffset) {
      this.startOffset = 0;
    }
  }

  /** Jump to a sample offset within the active buffer; seamless if playing. */
  seek(samples: number): void {
    const b = this.active();
    if (!b || b.length === 0) {
      return;
    }
    this.startOffset = Math.max(
      0,
      Math.min(Math.round(samples), b.length - 1)
    );
    if (this._playing) {
      this.startSource(this._mode, this.startOffset);
    }
  }

  private active(): AudioBuffer | null {
    return this._mode === "loop" ? this.loopBuffer : this.fileBuffer;
  }

  /** Live position within the active buffer, or null when stopped. */
  playheadSamples(): number | null {
    const b = this.active();
    if (!this._playing || !b || b.length === 0) {
      return null;
    }
    const t =
      (this.ctx.currentTime - this.startedAt) * b.sampleRate + this.startOffset;
    return this._mode === "loop" || this._fileLoop ? t % b.length : Math.min(t, b.length);
  }

  /** Position within the active buffer — playhead when playing, offset when paused. */
  positionSamples(): number | null {
    const b = this.active();
    if (!b || b.length === 0) {
      return null;
    }
    if (this._playing) {
      return this.playheadSamples();
    }
    return this.startOffset;
  }

  dispose(): void {
    this.stopInternal(true);
    for (const node of [this.gain, this.analyser, this.split, ...this.meters, this.mute]) {
      try {
        node.disconnect();
      } catch {
        // ignore
      }
    }
  }
}
