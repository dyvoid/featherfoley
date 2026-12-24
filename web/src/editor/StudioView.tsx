import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import {
  ArrowLeft,
  Check,
  Dices,
  Download,
  FolderOpen,
  Maximize2,
  Pause,
  Play,
  Repeat,
  Scissors,
  FoldHorizontal,
  Sliders,
  SkipBack,
  Save,
  Sparkles,
  Square,
  Upload,
  Wand2,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { revealInExplorer, saveToLibraryFolder } from "../api";
import { useHostAccess } from "../hostAccess";
import { ErrorToast } from "../components/ErrorToast";
import { KeyHints } from "../components/KeyHints";
import { SpectrumMeter } from "../components/SpectrumMeter";
import { matchRegion } from "../matchRegion";
import { FolderEntry, SearchHit } from "../types";
import {
  editorAudioContext,
  formatDuration,
} from "./audio/decoder";
import { EqSpec } from "./audio/eq";
import {
  FxChainSpec,
  FxModuleInfo,
  FxOutputInfo,
  FxSession,
  type MonoMode,
  FxSourceRef,
  FxSuperseded,
  VariationSpec,
  LoopCandidate,
  type BakeMode,
  type LoopResult,
  type LoopSpec,
  type ManualCut,
  type SplitCut,
  type SplitRequest,
  type SplitResult,
  type SplitSegment,
  type SplitSpec,
} from "./audio/fxClient";
import { measureSignalStats, SignalStats } from "./audio/levels";
import { ChainFiles } from "./chain/ChainFiles";
import { ChainPanel, OUTPUT_ID } from "./chain/ChainPanel";
import { ClipperCard } from "./chain/cards/ClipperCard";
import { CompressorCard } from "./chain/cards/CompressorCard";
import type { DynamicsLive } from "./chain/cards/DynamicsParts";
import { DeEsserCard } from "./chain/cards/DeEsserCard";
import { GateCard } from "./chain/cards/GateCard";
import { LimiterCard } from "./chain/cards/LimiterCard";
import { MultibandCard } from "./chain/cards/MultibandCard";
import { MIX_KEY } from "./chain/cards/MixStrip";
import type { DynamicsTrace } from "./chain/dynamics";
import { outputScale, type OutputRange } from "./chain/outputScale";
import { summarizeChain } from "./chain/describe";
import { eqParamsFromSpec, eqSpecFromParams } from "./chain/eqParams";
import {
  ChainAction,
  ChainDoc,
  ChainFile,
  ChainModule,
  EMPTY_CHAIN,
  historyReducer,
  initialHistory,
  playedChain,
  rendersNothing,
  toFxChain,
  trimRegion,
} from "./chain/model";
import { fetchRegistry, ModuleDef, type MonoModeOption, type Registry } from "./chain/registry";
import { clipThreshold, peakOf, useSettled } from "./liveParams";
import { TimeField } from "./TimeField";
import type { FadeCurve } from "./audio/fades";
import { deltaOf, reversedCopy } from "./audio/delta";
import { StudioTransport, SWAP_CROSSFADE_S } from "./audio/transport";
import {
  describeSpec,
  downloadBlob,
  encodeForDownload,
  extensionOf,
  loadOutputSpec,
  loadZipMulti,
  normalizeSpec,
  OutputMarker,
  OutputSource,
  OutputSpec,
  resolveSpec,
  sourceParams,
  specParams,
  StoredAs,
  storeOutputSpec,
  storeZipMulti,
  stripExtension,
  uploadWav,
  withExtension,
} from "./audio/outputFormat";
import { coalescer } from "./audio/coalesce";
import { encodeWav, WavFormat } from "./audio/wav";
import { buildZip } from "./audio/zip";
import { EditorWaveform, EditorWaveformHandle, type LoopMarkers, type ReductionTrace } from "./EditorWaveform";
import { OutputDialog } from "./OutputDialog";
import {
  trapTab,
  useBusySpinner,
  useFormatCatalog,
  useOpenerFocus,
  useOutputSpec,
} from "./outputDialogShared";
import { LoopPanels, LoopSearchMode } from "./panels/LoopPanels";
import { SplitPanels } from "./panels/SplitPanels";
import { TakesPanel } from "./panels/TakesPanel";
import { EqCardHead, ToneEqPanels } from "./panels/ToneEqPanels";
import { VariationControls } from "./panels/VariationControls";
import { GeneratedVariation } from "./panels/TakesPanel";
import {
  DerivedSource,
  originHit,
  sourceFilename,
  StudioSource,
  StudioStatus,
} from "./studioSource";

/** The edit page is the base; Loop, Variations and Split are made from its output. */
export type StudioPage = "edit" | "loop" | "variations" | "split";

/** Several outputs (selected takes, split pieces) saved or downloaded together. */
/** A request for the loop of the sound on screen (backend/fx/loop.py): the chain whose output
 * loops and its length, the loop points, the crossfade, and whether the baked loop comes too. */
interface LoopQuery {
  chain: FxChainSpec;
  len: number;
  start: number;
  end: number;
  snap: boolean;
  align: boolean;
  spec: LoopSpec;
  audio: boolean;
}

/** The loop points as the user set them, and whether the backend may still move them: onto zero
 * crossings, and to bring the crossfade's sides into phase. */
type LoopPoints = Pick<LoopQuery, "start" | "end" | "snap" | "align">;

/** The backend moved the points of such a request: they follow its answer. */
const movesPoints = (q: Pick<LoopQuery, "snap" | "align">): boolean => q.snap || q.align;

/** The whole sound, `length` frames, as a loop. */
const wholeLoop = (length: number): LoopPoints => ({ start: 0, end: length, snap: false, align: true });

/** Requests that ask for the same loop share a key (the chain is the one on screen). */
const loopKey = (q: Omit<LoopQuery, "chain" | "audio">): string =>
  JSON.stringify([q.len, q.start, q.end, q.snap, q.align, q.spec.fade_ms, q.spec.placement]);

/** Answers kept for keys seen lately (their seam views and crossfades are small). */
const LOOP_ANSWERS_KEPT = 16;

function rememberLoop(map: Map<string, LoopResult>, key: string, res: LoopResult): void {
  map.delete(key);
  // The baked audio stays with the one loop that plays, not here.
  map.set(key, res.channels ? { ...res, channels: null } : res);
  while (map.size > LOOP_ANSWERS_KEPT) {
    const oldest = map.keys().next();
    if (oldest.done) {
      break;
    }
    map.delete(oldest.value);
  }
}

/** The baked loop, when it is of the points and crossfade on screen (`key`). */
function currentBake(
  baked: { keys: string[]; res: LoopResult } | null,
  key: string | null
): LoopResult | null {
  return baked && key !== null && baked.keys.includes(key) ? baked.res : null;
}

/** The seam audition starts this long before the loop's wrap, at most 3/4 into the loop. */
const SEAM_PREROLL_S = 1.2;

function seamAuditionOffset(length: number, sampleRate: number): number {
  const loopLen = Math.max(2, length);
  const preRoll = Math.min(Math.floor(loopLen * 0.75), Math.round(sampleRate * SEAM_PREROLL_S));
  return Math.max(0, loopLen - preRoll);
}

interface MultiOutput {
  id: string;
  name: string;
  channels: Float32Array[];
  sampleRate: number;
  /** First frame within the edited sound, or null when it is not a stretch of it. */
  start: number | null;
}

/** Renders the source as it is: what the Studio shows and plays before any edit. */
const DRY_CHAIN: FxChainSpec = { version: 1, region: null, modules: [] };

/** A module's Mix in a chain (0 to 1), as it was sent to the backend; 1 when it has none. */
function mixOf(chain: FxChainSpec, id: string): number {
  const pct = chain.modules.find((m) => m.id === id)?.params?.[MIX_KEY];
  return typeof pct === "number" ? pct / 100 : 1;
}
/** After the loop points stop moving this long (ms), the baked loop is fetched to play. */
const LOOP_SETTLE_MS = 120;
/** How long the Save button says "Saved to Library" after a save lands. */
const SAVED_CONFIRM_MS = 2000;

/** The status colour of a seam measure in [0, 1]. */
const seamStatusColor = (score: number): string =>
  score >= 0.7 ? "var(--success-500)" : score >= 0.4 ? "var(--warning-500)" : "var(--danger-400)";

/** A level change with its sign and one decimal; no sign on zero. */
function signedDb(db: number): string {
  const tenths = Math.round(db * 10) / 10;
  return `${tenths > 0 ? "+" : ""}${tenths === 0 ? "0.0" : tenths.toFixed(1)} dB`;
}

interface StudioViewProps {
  /** What this session edits; fixed for the session (a new source is a new session). */
  source: StudioSource;
  /** Visible and in front: owns the keyboard and may play audio. */
  active: boolean;
  /** Library folders, for choosing where Save to Library writes. */
  libraryFolders: FolderEntry[];
  libraryRoots: string[];
  onOpenFile: (file: File) => void;
  /** A rendered loop or take becomes the file being edited (undoable from the app). */
  onReplaceSource: (source: DerivedSource) => void;
  onFindSimilarFromAudio: (file: File) => void;
  onSavedToLibrary: (newHit: SearchHit) => void;
  onStatus: (status: StudioStatus) => void;
}

/** The dynamics modules with cards of their own, and how their trace is drawn over the waveform:
 * a line with `waveRangeDb` of reduction reaching its middle, or (the Gate, where *where* it acts
 * matters most) shading that is full at `waveRangeDb`. */
const DYNAMICS: Readonly<Record<string, { wave: "line" | "shade"; waveRangeDb: number }>> = {
  compressor: { wave: "line", waveRangeDb: 24 },
  gate: { wave: "shade", waveRangeDb: 24 },
  de_esser: { wave: "line", waveRangeDb: 48 },
  limiter: { wave: "line", waveRangeDb: 24 },
};
const isDynamics = (type: string): boolean => Object.prototype.hasOwnProperty.call(DYNAMICS, type);

/** The Split page before the backend has answered: no pieces. */
const EMPTY_SPLIT: SplitResult = {
  frames: 0,
  segments: [],
  rows: [],
  cuts: [],
  names: [],
  included: [],
  joined: { spans: [], starts: [], cut: false },
};

/** `frames` without those inside `cut`'s pause. */
const withoutPause = (frames: ReadonlySet<number>, cut: SplitCut): Set<number> =>
  new Set([...frames].filter((a) => a < cut.pause.start || a >= cut.pause.end));

/** The Split page's default settings, from the backend's table. */
const splitDefaults = (limits: Registry["split"]): SplitSpec => ({
  threshold_db: limits.threshold_db.default,
  min_pause_ms: limits.min_pause_ms.default,
  padding_ms: limits.padding_ms.default,
  min_piece_ms: limits.min_piece_ms.default,
  fade: limits.fade.default,
  fade_ms: limits.fade_ms.default,
});

/** `channels`' spans [start, end), copied one after another. */
function concatSpans(
  channels: readonly Float32Array[],
  spans: readonly (readonly [number, number])[]
): Float32Array[] {
  const len = spans.reduce((n, [a, b]) => n + (b - a), 0);
  return channels.map((ch) => {
    const out = new Float32Array(len);
    let o = 0;
    for (const [a, b] of spans) {
      out.set(ch.subarray(a, b), o);
      o += b - a;
    }
    return out;
  });
}


/** The source as one channel the way a mono output folds it, to draw around a mono edit. */
function foldForView(channels: Float32Array[], mode: MonoMode): Float32Array[] {
  if (channels.length < 2) {
    return channels;
  }
  if (mode === "left" || mode === "right") {
    return [channels[mode === "left" ? 0 : 1]];
  }
  const out = new Float32Array(channels[0].length);
  for (const ch of channels) {
    for (let i = 0; i < out.length; i++) {
      out[i] += ch[i] / channels.length;
    }
  }
  return [out];
}

export const StudioView: React.FC<StudioViewProps> = ({
  source,
  active,
  libraryFolders,
  libraryRoots,
  onOpenFile,
  onReplaceSource,
  onFindSimilarFromAudio,
  onSavedToLibrary,
  onStatus,
}) => {
  const { isLocal } = useHostAccess();
  const waveRef = useRef<EditorWaveformHandle | null>(null);
  /** The edit page; inert while Loop or Variations covers it. */
  const baseRef = useRef<HTMLDivElement | null>(null);
  /** The edit page's header stays in view above the sheet, so the sheet opens below it. */
  const editHeaderRef = useRef<HTMLElement | null>(null);
  const transportRef = useRef<StudioTransport | null>(null);
  const searchAbortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const takesGridRef = useRef<HTMLDivElement | null>(null);

  const sourceName = sourceFilename(source);
  const libHit = source.kind === "library" ? source.hit : null;
  const origin = originHit(source);
  const baseName = useMemo(
    () => sourceName.replace(/\.[^.]+$/, "") || "sound",
    [sourceName]
  );

  // Source audio state
  const [sourceChannels, setSourceChannels] = useState<Float32Array[] | null>(
    null
  );
  const [sampleRate, setSampleRate] = useState<number>(48000);
  const [decoding, setDecoding] = useState<boolean>(source.kind !== "derived");
  const [decodeError, setDecodeError] = useState<string>("");

  const [page, setPage] = useState<StudioPage>("edit");
  /** The panel under the waveform: the edit modules, or what to make from the edit. */
  const [panelTab, setPanelTab] = useState<"edit" | "create">("edit");

  // Loop page state. The whole sound loops by default; nothing needs changing for that.
  const [loopStart, setLoopStart] = useState<number>(0);
  const [loopEnd, setLoopEnd] = useState<number>(0);
  /** The points as last set by hand (loopStart and loopEnd are where the backend put them). A new
   * crossfade starts from these, so however often it changes, the points stay near where they
   * were set. */
  const [loopSet, setLoopSet] = useState<LoopPoints>(() => wholeLoop(0));
  /** The backend has yet to place `loopSet`; its answer's points replace the ones shown. */
  const [loopUnplaced, setLoopUnplaced] = useState<boolean>(false);
  const placeLoop = useCallback((points: LoopPoints, shown: { start: number; end: number } = points) => {
    setLoopSet(points);
    setLoopStart(shown.start);
    setLoopEnd(shown.end);
    setLoopUnplaced(true);
  }, []);
  /** The crossfade settings, and their defaults from the backend; null until the registry has
   * loaded. */
  const [loopDefaults, setLoopDefaults] = useState<LoopSpec | null>(null);
  const [loopSpec, setLoopSpec] = useState<LoopSpec | null>(null);
  const fadeMs = loopSpec?.fade_ms ?? 0;
  /** Another crossfade has other sides to bring into phase. The markers stay until it answers. */
  const changeCrossfade = useCallback((change: Partial<LoopSpec>) => {
    setLoopSpec((s) => s && { ...s, ...change });
    setLoopSet((p) => ({ ...p, align: true }));
    setLoopUnplaced(true);
  }, []);
  const setFadeMs = useCallback((ms: number) => changeCrossfade({ fade_ms: ms }), [changeCrossfade]);
  const setBakeMode = useCallback(
    (placement: BakeMode) => changeCrossfade({ placement }),
    [changeCrossfade]
  );
  const [snapZero, setSnapZero] = useState<boolean>(true);
  const [activeMarker, setActiveMarker] = useState<"start" | "end">("start");

  // Auto-loop search state
  const [minLoopSec, setMinLoopSec] = useState<number>(1.5);
  const [searchWindowMs, setSearchWindowMs] = useState<number>(400);
  const [searchModePref, setSearchModePref] = useState<LoopSearchMode>("auto");
  const [searching, setSearching] = useState<boolean>(false);
  const [candidates, setCandidates] = useState<LoopCandidate[]>([]);
  /** Why the last loop search came back empty, shown where its suggestions would be. */
  const [noLoopsReason, setNoLoopsReason] = useState<string | null>(null);
  const [candIndex, setCandIndex] = useState<number>(-1);

  // Edit page state
  // The edit page's chain (trim, modules, output fader) with its undo history (ADR 0011).
  const [history, dispatchHistory] = useReducer(historyReducer, undefined, () => initialHistory());
  /** The edited chain, as the chain panel shows it (each module's own switch). */
  const editedDoc = history.present;
  const docRef = useRef(editedDoc);
  docRef.current = editedDoc;
  /** The chain as it plays and is saved: everything that renders or measures reads this. */
  const doc = useMemo(() => playedChain(editedDoc), [editedDoc]);
  /** The chain's switch acts only when there is a module to bypass. */
  const canBypassChain = editedDoc.modules.length > 0;
  const toggleChainBypass = useCallback(
    () =>
      dispatchHistory({
        kind: "do",
        action: { kind: "bypass", bypassed: !docRef.current.bypassed },
        now: performance.now(),
      }),
    []
  );
  /** Apply a chain edit; edits with the same `key` in quick succession are one undo step. */
  const dispatchChain = useCallback(
    (action: ChainAction, key?: string) =>
      dispatchHistory({ kind: "do", action, key, now: performance.now() }),
    []
  );
  const undoChain = useCallback(() => dispatchHistory({ kind: "undo" }), []);
  const redoChain = useCallback(() => dispatchHistory({ kind: "redo" }), []);
  // View state, not undone: which module is selected and which cards are collapsed.
  const [selectedModule, setSelectedModule] = useState<string>(OUTPUT_ID);
  const [collapsedModules, setCollapsedModules] = useState<ReadonlySet<string>>(() => new Set());
  /** Put a saved chain in place of this one: one undo step, the trim stays. */
  const loadChain = useCallback(
    (chain: ChainFile) => {
      dispatchChain({ kind: "load", chain });
      setSelectedModule(OUTPUT_ID);
    },
    [dispatchChain]
  );
  const toggleCollapsed = useCallback(
    (id: string) =>
      setCollapsedModules((s) => {
        const next = new Set(s);
        if (!next.delete(id)) {
          next.add(id);
        }
        return next;
      }),
    []
  );
  const [moduleDefs, setModuleDefs] = useState<ModuleDef[] | null>(null);
  const [moduleCategories, setModuleCategories] = useState<string[]>([]);
  /** The module types whose gain-reduction trace the backend measures. */
  const traceTypes = useMemo(
    () => new Set((moduleDefs ?? []).filter((d) => d.trace).map((d) => d.type)),
    [moduleDefs]
  );
  const [outputRange, setOutputRange] = useState<OutputRange | null>(null);
  const [monoModes, setMonoModes] = useState<MonoModeOption[]>([]);
  const outputFaderScale = useMemo(() => (outputRange ? outputScale(outputRange) : null), [outputRange]);
  const [registryError, setRegistryError] = useState<string>("");
  useEffect(() => {
    let live = true;
    fetchRegistry()
      .then((reg) => {
        if (live) {
          setModuleDefs(reg.modules);
          setModuleCategories(reg.categories);
          setOutputRange(reg.output_gain);
          setMonoModes(reg.mono_modes);
          setVarDefaults(reg.variation_defaults);
          setVarSpec((s) => s ?? reg.variation_defaults);
          setSplitLimits(reg.split);
          setSplitSpec((s) => s ?? splitDefaults(reg.split));
          setLoopDefaults(reg.loop);
          setLoopSpec((s) => s ?? reg.loop);
        }
      })
      .catch((err: unknown) => {
        if (live) {
          setRegistryError(err instanceof Error ? err.message : String(err));
        }
      });
    return () => {
      live = false;
    };
  }, []);

  // Variations page state
  /** The backend's default settings; null until the registry has loaded. */
  const [varDefaults, setVarDefaults] = useState<VariationSpec | null>(null);
  const [varSpec, setVarSpec] = useState<VariationSpec | null>(null);
  /** Takes being made by the backend: the whole batch, or the index of a re-rolled take. */
  const [generating, setGenerating] = useState<"all" | number | null>(null);
  const [variations, setVariations] = useState<GeneratedVariation[]>([]);
  /** The edited sound the current takes were generated from. */
  const [takesBasis, setTakesBasis] = useState<Float32Array[] | null>(null);
  const [activeVarIdx, setActiveVarIdx] = useState<number>(-1);
  const [playingVarIdx, setPlayingVarIdx] = useState<number | null>(null);
  const [varPlayRatio, setVarPlayRatio] = useState<number | null>(null);
  const [savingBatch, setSavingBatch] = useState<boolean>(false);
  const varSourceRef = useRef<{
    source: AudioBufferSourceNode;
    startedAt: number;
    durationS: number;
  } | null>(null);

  // Split page state
  /** The settings' defaults and ranges from the backend; null until the registry has loaded. */
  const [splitLimits, setSplitLimits] = useState<Registry["split"] | null>(null);
  const [splitSpec, setSplitSpec] = useState<SplitSpec | null>(null);
  /** Pause midpoints joined by hand; a join holds while its pause contains the sample. */
  const [joinedCuts, setJoinedCuts] = useState<ReadonlySet<number>>(() => new Set());
  /** Pause midpoints whose cut was dragged away: a cut by hand took over, so the pause is no
   * cut any more, and no join either. */
  const [movedCuts, setMovedCuts] = useState<ReadonlySet<number>>(() => new Set());
  /**
   * Split files left out of the output, by a sample inside each (a file is left out while it
   * contains one): survives setting changes that move the piece edges, as joins do.
   */
  const [leftOutAt, setLeftOutAt] = useState<ReadonlySet<number>>(() => new Set());
  // Names given to files by hand: a frame inside the file's first piece (as leftOutAt) and its
  // name, so a name stays put while the settings move the edges or pieces are joined and unjoined.
  const [pieceNames, setPieceNames] = useState<ReadonlyMap<number, string>>(() => new Map());
  /** Cuts placed or moved by hand on the Split page. */
  const [manualCuts, setManualCuts] = useState<readonly ManualCut[]>([]);
  const nextCutId = useRef(1);
  /** While an automatic cut is dragged: the manual cut that replaced it. */
  const draggedAutoCut = useRef<{ at: number; id: number } | null>(null);
  /** The piece in focus: an index into the listed rows. */
  const [splitActive, setSplitActive] = useState<number>(0);
  /** The whole joined file of the piece in focus is selected, not only that piece. */
  const [splitWhole, setSplitWhole] = useState(false);
  /** What plays alone on the Split page: a piece (row index) or a joined file (file index). */
  const [splitPlaying, setSplitPlaying] = useState<{ kind: "piece" | "file"; idx: number } | null>(null);
  const playingPieceIdx = splitPlaying?.kind === "piece" ? splitPlaying.idx : null;
  const playingFileIdx = splitPlaying?.kind === "file" ? splitPlaying.idx : null;
  /** While a piece plays, the sample where playback stops. */
  const splitStopAtRef = useRef<number | null>(null);
  /** Several files download as one zip (remembered per browser). */
  /** The Split page outputs one file with a marker per piece instead of the pieces. */
  const [splitOneFile, setSplitOneFileState] = useState<boolean>(false);
  const [zipMulti, setZipMultiState] = useState<boolean>(loadZipMulti);
  const setZipMulti = useCallback((on: boolean) => {
    setZipMultiState(on);
    storeZipMulti(on);
  }, []);
  const [zipName, setZipName] = useState<string>("");

  // Processed & Baked buffers
  const [processedChannels, setProcessedChannels] = useState<
    Float32Array[] | null
  >(null);
  /** The source region `processedChannels` was rendered from, and what its modules reported. */
  const [processedRegion, setProcessedRegion] = useState<[number, number] | null>(null);
  /** The chain `processedChannels` is the output of: Variations asks the backend for takes of it. */
  const processedChainRef = useRef<FxChainSpec | null>(null);
  /** What each module reported in the last render (levels, clip threshold, stereo), by id. */
  const [renderInfo, setRenderInfo] = useState<Record<string, FxModuleInfo>>({});
  /** What the output stage reported in the last render (a mono mix's loss). */
  const [outputInfo, setOutputInfo] = useState<FxOutputInfo>({});
  /**
   * The module view: the selected module's output and its input (the output of everything
   * before it), over the trimmed region, for the waveform. Null with Output selected.
   */
  const [moduleView, setModuleView] = useState<{
    id: string;
    out: Float32Array[];
    input: Float32Array[];
    info: FxModuleInfo | undefined;
    /** The module's Mix in this render (0 to 1; 1 without a Mix), for its delta. */
    mix: number;
    region: [number, number];
    /** A dynamics module's gain-reduction trace of this render (the backend's). */
    trace: DynamicsTrace | null;
  } | null>(null);
  /**
   * What the waveform shows with a module selected (the "<module> Output | Delta | Final output"
   * switch): the module's output, its delta (input minus output, which then also plays instead
   * of the result), or the chain's final output. The user's last pick, kept across selections:
   * where it does not apply (Delta on a module without one, any module view with Output
   * selected) the view falls back without changing it. Monitoring only: never saved, exported,
   * baked or undone.
   */
  const [viewPref, setViewPref] = useState<"output" | "delta" | "final">("output");
  const showFinal = viewPref === "final";
  /** A backend render of the edit is queued or running. */
  const [rendering, setRendering] = useState<boolean>(false);
  /** The backend's latest answer for the loop: its layout, seam view, metrics and crossfade,
   * with the request it answers. Follows the loop points a round trip behind. */
  const [loopView, setLoopView] = useState<{ q: LoopQuery; res: LoopResult } | null>(null);
  /** The baked loop that plays and is output, and the keys of the requests it answers. */
  const [loopBaked, setLoopBaked] = useState<{ keys: string[]; res: LoopResult } | null>(null);
  const bakedChannels = loopBaked?.res.channels ?? null;
  /** Frame of the edited sound where the playing loop's first frame sits (past an Internal
   * loop's head). */
  const loopPlayStart = loopBaked ? loopBaked.res.start + loopBaked.res.headSkip : loopStart;
  const [signalStats, setSignalStats] = useState<SignalStats>({
    peakDbfs: -120,
    rmsDbfs: -120,
    crestDb: 0,
  });

  // Transport state
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  // The edit page's Loop toggle, kept per module: repeat the whole edited sound.
  const [editLoop, setEditLoop] = useState<boolean>(false);
  const timePosTextRef = useRef<string>("0:00.00");
  const editTimeRef = useRef<HTMLSpanElement | null>(null);
  const sheetTimeRef = useRef<HTMLSpanElement | null>(null);
  const setTimePosText = useCallback((text: string) => {
    if (text === timePosTextRef.current) {
      return;
    }
    timePosTextRef.current = text;
    if (editTimeRef.current) {
      editTimeRef.current.textContent = text;
    }
    if (sheetTimeRef.current) {
      sheetTimeRef.current.textContent = text;
    }
  }, []);
  useLayoutEffect(() => {
    if (editTimeRef.current) {
      editTimeRef.current.textContent = timePosTextRef.current;
    }
    if (sheetTimeRef.current) {
      sheetTimeRef.current.textContent = timePosTextRef.current;
    }
  }, [page]);
  const cursorRef = useRef<number>(0);
  const cursorVisibleRef = useRef<boolean>(false);
  const activeRef = useRef<boolean>(active);
  activeRef.current = active;
  const pageRef = useRef<StudioPage>(page);
  pageRef.current = page;

  // Find similar sends the edit as 24-bit WAV; Save and Download use outputSpec.
  const exportFormat: WavFormat = "int24";
  /** The output filename in the open dialog. */
  const [saveName, setSaveName] = useState<string>("");
  /** What can be exported, from the backend (`output_formats`); null until it is in. */
  const { formats, reload: loadFormats } = useFormatCatalog(
    (cat) => setOutputSpecState((spec) => normalizeSpec(cat, spec)),
    (msg) => {
      setPendingDlg(null);
      reportError(msg);
    }
  );
  // Kept for the open dialog only; remembered once a save or download goes through.
  const { outputSpec, setOutputSpecState, setOutputSpec } = useOutputSpec(formats, setSaveName);
  /** The Split page as one file: markers live in WAV only, so that output is WAV whatever
   * format is remembered for the rest (which this choice leaves alone). */
  const splitAsOneFile = page === "split" && splitOneFile;
  const [splitWavSpec, setSplitWavSpec] = useState<{
    bitDepth?: number | null;
    sampleRate?: number | null;
  }>({});
  const exportSpec = useMemo(
    () =>
      splitAsOneFile && formats
        ? normalizeSpec(formats, { ...outputSpec, ...splitWavSpec, format: "wav" })
        : outputSpec,
    [splitAsOneFile, formats, outputSpec, splitWavSpec]
  );
  /** What the source file was stored as: the values "Source" stands for; null for audio
   * made in the Studio, or until the source is registered. */
  const [storedAs, setStoredAs] = useState<StoredAs | null>(null);
  const resolvedExport = useMemo(
    () => (formats ? resolveSpec(formats, exportSpec, storedAs) : null),
    [formats, exportSpec, storedAs]
  );
  const resolvedOutput = useMemo(
    () => (formats ? resolveSpec(formats, outputSpec, storedAs) : null),
    [formats, outputSpec, storedAs]
  );
  const setSplitOneFile = useCallback(
    (on: boolean) => {
      if (!formats) {
        return;
      }
      setSplitOneFileState(on);
      const spec = on
        ? normalizeSpec(formats, { ...outputSpec, ...splitWavSpec, format: "wav" })
        : outputSpec;
      setSaveName((name) => (name ? withExtension(formats, name, spec) : name));
    },
    [formats, outputSpec, splitWavSpec]
  );
  /** The dialog's format and quality choices; with one file, WAV depth and sample rate change. */
  const setExportSpec = useCallback(
    (next: OutputSpec) => {
      if (!formats) {
        return;
      }
      if (!splitAsOneFile) {
        setSplitWavSpec({});
        setOutputSpec(next);
        return;
      }
      const wav = normalizeSpec(formats, {
        ...outputSpec,
        ...splitWavSpec,
        bitDepth: next.bitDepth,
        sampleRate: next.sampleRate,
        format: "wav",
      });
      setSplitWavSpec({ bitDepth: wav.bitDepth, sampleRate: wav.sampleRate });
      setSaveName((name) => (name ? withExtension(formats, name, wav) : name));
    },
    [formats, splitAsOneFile, outputSpec, splitWavSpec, setOutputSpec]
  );
  const [savingToLibrary, setSavingToLibrary] = useState<boolean>(false);
  /** A save just landed: the Save button says so for SAVED_CONFIRM_MS, then goes back. */
  const [justSaved, setJustSaved] = useState<boolean>(false);
  const savedTimerRef = useRef<number | null>(null);
  const confirmSaved = useCallback(() => {
    if (savedTimerRef.current !== null) {
      window.clearTimeout(savedTimerRef.current);
    }
    setJustSaved(true);
    savedTimerRef.current = window.setTimeout(() => {
      savedTimerRef.current = null;
      setJustSaved(false);
    }, SAVED_CONFIRM_MS);
  }, []);
  useEffect(
    () => () => {
      if (savedTimerRef.current !== null) {
        window.clearTimeout(savedTimerRef.current);
      }
    },
    []
  );
  const [statusMsg, setStatusMsg] = useState<string>("");
  const [errMsg, setErrMsg] = useState<string | null>(null);
  // Errors show as a toast (ErrorToast), not in the status line too.
  const reportError = useCallback((msg: string) => {
    setErrMsg(msg);
  }, []);
  /** Save or Download asked for before the formats were in; opens once they are. */
  const [pendingDlg, setPendingDlg] = useState<"save" | "download" | null>(null);
  // A failed load is reported; opening Save or Download tries again (`loadFormats`).
  /** Which output dialog is open; it acts on the current page's output. */
  const [saveDlg, setSaveDlg] = useState<"save" | "download" | null>(null);
  const [saveOverwrite, setSaveOverwrite] = useState<boolean>(false);
  /** Library folder Save to Library writes into; starts at the source's own folder. */
  const [saveFolder, setSaveFolder] = useState<string>(() => origin?.folder ?? "");
  const [downloading, setDownloading] = useState<boolean>(false);
  /** A confirm is preparing its output (the Loop page may bake the loop first). */
  const [preparingOutput, setPreparingOutput] = useState<boolean>(false);
  const confirmingRef = useRef(false);
  // Any save/download in flight: the dialog locks at once, the spinner waits.
  const outputBusy = savingToLibrary || savingBatch || downloading || preparingOutput;
  const showBusySpinner = useBusySpinner(outputBusy);
  const saveDlgRef = useRef<HTMLDivElement | null>(null);
  const saveConfirmRef = useRef<HTMLButtonElement | null>(null);
  const saveOpener = useOpenerFocus();
  useEffect(() => {
    if (!saveDlg) {
      saveOpener.restore();
    }
  }, [saveDlg, saveOpener]);

  // Saving writes into the host's library folders, so only the host machine offers it.
  const canSaveToLibrary = isLocal && libraryRoots.length > 0;
  const onLoopPage = page === "loop";
  // The trim markers belong to the edit page, whichever module or tab is in front.
  const showCrop = page === "edit";
  // The Loop page always previews the loop region on repeat.
  const loopAudition = onLoopPage;
  const fileLoopOn = page === "edit" && editLoop;
  const fileLoopRef = useRef(fileLoopOn);
  fileLoopRef.current = fileLoopOn;

  // Ensure Web Audio transport exists
  const ensureTransport = useCallback((): StudioTransport => {
    if (!transportRef.current) {
      const t = new StudioTransport(editorAudioContext());
      t.onEnded = () => {
        // Played through: park at the start, so the next play doesn't
        // replay the last frame before the end.
        cursorRef.current = 0;
        cursorVisibleRef.current = false;
        splitStopAtRef.current = null;
        setSplitPlaying(null);
        setIsPlaying(false);
      };
      t.setFileLoop(fileLoopRef.current);
      transportRef.current = t;
    }
    return transportRef.current;
  }, []);

  useEffect(() => {
    transportRef.current?.setFileLoop(fileLoopOn);
  }, [fileLoopOn]);

  const stopVariationPlayback = useCallback(() => {
    const activeVar = varSourceRef.current;
    varSourceRef.current = null;
    if (activeVar) {
      try {
        activeVar.source.onended = null;
        activeVar.source.stop();
        activeVar.source.disconnect();
      } catch {
        // ignore
      }
    }
    setPlayingVarIdx(null);
    setVarPlayRatio(null);
  }, []);

  useEffect(() => {
    return () => {
      searchAbortRef.current?.abort();
      const activeVar = varSourceRef.current;
      varSourceRef.current = null;
      try {
        activeVar?.source.stop();
      } catch {
        // ignore
      }
      transportRef.current?.dispose();
      transportRef.current = null;
    };
  }, []);

  // The session's source, registered with the backend once (ADR 0011): a library file or a
  // local file is decoded there, rendered audio is uploaded. The browser keeps a copy of the
  // source as decoded for display, analysis and the trimmed-away parts.
  const fxRef = useRef<FxSession | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const show = (chs: Float32Array[], sr: number) => {
      const len = chs[0]?.length ?? 0;
      setSourceChannels(chs);
      setSampleRate(sr);
      placeLoop(wholeLoop(len));
      cursorRef.current = 0;
      cursorVisibleRef.current = false;
      setTimePosText("0:00.00");
      setDecoding(false);
      setStatusMsg(
        `${sourceName} · ${chs.length}ch · ${(sr / 1000).toFixed(
          1
        )} kHz · ${formatDuration(len, sr)}`
      );
    };
    const ref: FxSourceRef =
      source.kind === "library"
        ? { kind: "library", fileId: source.hit.file_id }
        : source.kind === "file"
        ? { kind: "file", file: source.file }
        : { kind: "pcm", channels: source.channels, sampleRate: source.sampleRate };
    const session = new FxSession(ref);
    fxRef.current = session;
    setStoredAs(source.kind === "derived" ? source.storedAs : null);
    if (source.kind === "derived") {
      show(source.channels, source.sampleRate);
    } else {
      setDecoding(true);
      setDecodeError("");
      setStatusMsg(`Loading ${sourceName}…`);
      session
        .render(DRY_CHAIN, controller.signal)
        .then((r) => {
          if (!controller.signal.aborted) {
            show(r.channels, r.sampleRate);
            setStoredAs(r.storedAs);
          }
        })
        .catch((err) => {
          if (controller.signal.aborted) {
            return;
          }
          setDecoding(false);
          const msg = err instanceof Error ? err.message : String(err);
          setDecodeError(msg);
          reportError(`Loading audio failed: ${msg}`);
        });
    }
    return () => {
      controller.abort();
      session.close();
      if (fxRef.current === session) {
        fxRef.current = null;
      }
    };
  }, [source, sourceName, reportError]);

  // The edited sound, rendered by the backend whenever source, shaper or eq change. One
  // render is in flight at a time and only the latest settings wait behind it, so a slider
  // drag updates as fast as renders come back.
  const prevProcRef = useRef<{
    len: number;
    trimStartMs: number;
    trimEndMs: number;
    reversed: boolean;
  } | null>(null);
  const editSpec = useMemo(
    () =>
      sourceChannels && sourceChannels.length > 0
        ? toFxChain(doc, sampleRate, sourceChannels[0].length)
        : null,
    [sourceChannels, doc, sampleRate]
  );
  // Renders follow the settled chain: a changed parameter waits until it holds still (live
  // parameter feedback, liveParams.ts); a changed structure or source is rendered at once.
  const liveChain = useMemo(() => ({ spec: editSpec, doc }), [editSpec, doc]);
  const chainStructure = useMemo(
    () =>
      JSON.stringify([
        doc.modules.map((m) => [m.id, m.type, m.version, m.enabled]),
        // A pick on the Output's channel switch renders at once, like a module's switch.
        doc.mono,
        sampleRate,
        sourceChannels?.[0]?.length ?? 0,
      ]),
    [doc.modules, doc.mono, sampleRate, sourceChannels]
  );
  const { settled: renderChain, pending: paramsPending } = useSettled(liveChain, chainStructure);
  const renderSpec = renderChain.spec;
  const renderDoc = renderChain.doc;
  const editKey = renderSpec ? JSON.stringify(renderSpec) : "";
  /** One request at a time: the chain's output first, then the module view's two stages. */
  type ViewJob = {
    seq: number;
    id: string;
    out: FxChainSpec;
    /** The stage before the module, or null when it is the first (the trimmed source). */
    input: FxChainSpec | null;
    region: [number, number];
    /** The module is on and the backend measures its trace (ModuleDef.trace). */
    traced: boolean;
  };
  const renderJobs = useRef<{
    busy: boolean;
    next: { seq: number; chain: FxChainSpec; doc: ChainDoc } | null;
    viewNext: ViewJob | null;
    seq: number;
    applied: number;
    viewSeq: number;
    controller: AbortController;
  }>({
    busy: false,
    next: null,
    viewNext: null,
    seq: 0,
    applied: 0,
    viewSeq: 0,
    controller: new AbortController(),
  });
  useEffect(() => {
    // Made on mount (not with the ref) so a remount after StrictMode's cleanup can render.
    const controller = new AbortController();
    renderJobs.current.controller = controller;
    return () => controller.abort();
  }, []);

  const applyRender = useCallback(
    (
      seq: number,
      channels: Float32Array[],
      region: [number, number],
      chain: FxChainSpec,
      done: ChainDoc,
      info: Record<string, FxModuleInfo>,
      output: FxOutputInfo
    ) => {
      const jobs = renderJobs.current;
      if (seq <= jobs.applied) {
        return; // a newer result is already showing
      }
      jobs.applied = seq;
      const newLen = channels[0]?.length ?? 0;
      const prev = prevProcRef.current;
      // An odd number of enabled Reverse modules plays the sound backwards.
      const reversed =
        done.modules.filter((m) => m.enabled && m.type === "reverse").length % 2 === 1;
      prevProcRef.current = {
        len: newLen,
        trimStartMs: done.trim.startMs,
        trimEndMs: done.trim.endMs,
        reversed,
      };
      processedChainRef.current = chain;
      setProcessedChannels(channels);
      setProcessedRegion(region);
      setRenderInfo(info);
      setOutputInfo(output);
      if (
        prev &&
        (prev.len !== newLen ||
          prev.trimStartMs !== done.trim.startMs ||
          prev.trimEndMs !== done.trim.endMs ||
          prev.reversed !== reversed)
      ) {
        // The markers pointed into the old audio, even when the length stayed
        // the same (a shifted trim): loop the whole edited sound again.
        placeLoop(wholeLoop(newLen));
        setCandidates([]);
        setNoLoopsReason(null);
        setCandIndex(-1);
      }
    },
    []
  );

  const pumpRenders = useCallback(() => {
    const jobs = renderJobs.current;
    const session = fxRef.current;
    const job = jobs.next;
    if (jobs.busy || !session || !sourceChannels) {
      return;
    }
    if (!job) {
      const view = jobs.viewNext;
      if (!view) {
        setRendering(false);
        return;
      }
      jobs.viewNext = null;
      jobs.busy = true;
      const stale = () => jobs.next !== null || jobs.viewNext !== null || view.seq !== jobs.viewSeq;
      const slice = () => sourceChannels.map((ch) => ch.slice(view.region[0], view.region[1]));
      (async () => {
        const out = await session.render(view.out, jobs.controller.signal);
        if (stale()) {
          return;
        }
        const input = view.input
          ? (await session.render(view.input, jobs.controller.signal)).channels
          : slice();
        if (stale()) {
          return;
        }
        // Measured from the two stages just rendered, so it describes this render. A failed
        // trace leaves the card's meter empty; the module view still shows.
        const trace = view.traced
          ? await session.trace(view.out, jobs.controller.signal).catch((err: unknown) => {
              if (jobs.controller.signal.aborted) {
                throw err;
              }
              reportError(`Gain reduction measurement failed: ${err instanceof Error ? err.message : String(err)}`);
              return null;
            })
          : null;
        if (stale()) {
          return;
        }
        setModuleView({
          id: view.id,
          out: out.channels,
          input,
          info: out.info[view.id],
          mix: mixOf(view.out, view.id),
          region: view.region,
          trace,
        });
      })()
        .catch((err) => {
          if (jobs.controller.signal.aborted || err instanceof FxSuperseded) {
            return;
          }
          reportError(`Render failed: ${err instanceof Error ? err.message : String(err)}`);
        })
        .finally(() => {
          jobs.busy = false;
          pumpRenders();
        });
      return;
    }
    jobs.next = null;
    jobs.busy = true;
    const frames = sourceChannels[0]?.length ?? 0;
    const region = job.chain.region ?? [0, frames];
    session
      .render(job.chain, jobs.controller.signal)
      .then((r) => applyRender(job.seq, r.channels, region, job.chain, job.doc, r.info, r.output))
      .catch((err) => {
        if (jobs.controller.signal.aborted || err instanceof FxSuperseded) {
          return;
        }
        reportError(`Render failed: ${err instanceof Error ? err.message : String(err)}`);
      })
      .finally(() => {
        jobs.busy = false;
        pumpRenders();
      });
  }, [sourceChannels, applyRender, reportError]);

  useEffect(() => {
    const jobs = renderJobs.current;
    if (!sourceChannels || sourceChannels.length === 0 || !renderSpec) {
      jobs.next = null;
      jobs.applied = ++jobs.seq;
      setProcessedChannels(null);
      setProcessedRegion(null);
      setOutputInfo({});
      prevProcRef.current = null;
      return;
    }
    const seq = ++jobs.seq;
    const frames = sourceChannels[0].length;
    const region = renderSpec.region ?? [0, frames];
    if (rendersNothing(renderDoc)) {
      // Nothing to process: the trimmed source, without a round trip.
      jobs.next = null;
      setRendering(false);
      const chs =
        renderSpec.region === null
          ? sourceChannels.slice()
          : sourceChannels.map((ch) => ch.slice(region[0], region[1]));
      applyRender(seq, chs, region, renderSpec, renderDoc, {}, {});
      return;
    }
    jobs.next = { seq, chain: renderSpec, doc: renderDoc };
    setRendering(true);
    pumpRenders();
    // editKey stands for renderSpec (and the chain fields it uses).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editKey, sourceChannels, pumpRenders, applyRender]);

  // The module view follows the selection: with a module selected, its output and its input
  // are rendered after the chain's output (both stages are usually in the backend's cache).
  useEffect(() => {
    const jobs = renderJobs.current;
    const seq = ++jobs.viewSeq;
    const at = renderDoc.modules.findIndex((m) => m.id === selectedModule);
    if (!sourceChannels || sourceChannels.length === 0 || !renderSpec || at < 0) {
      jobs.viewNext = null;
      setModuleView(null);
      return;
    }
    const frames = sourceChannels[0].length;
    const region: [number, number] = renderSpec.region ?? [0, frames];
    const prev = at > 0 ? renderDoc.modules[at - 1].id : null;
    const spec = renderSpec.modules.find((m) => m.id === selectedModule);
    jobs.viewNext = {
      seq,
      id: selectedModule,
      out: { ...renderSpec, stop_after: selectedModule },
      input: prev ? { ...renderSpec, stop_after: prev } : null,
      region,
      traced: Boolean(spec && spec.enabled !== false && traceTypes.has(spec.type)),
    };
    setRendering(true);
    pumpRenders();
    // editKey stands for renderSpec and renderDoc's modules.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editKey, selectedModule, sourceChannels, pumpRenders, traceTypes]);

  const rawTotalSamples = sourceChannels?.[0]?.length ?? 0;
  const [cropStartSamples, cropEndSamples] = useMemo(
    () => trimRegion(doc.trim, sampleRate, rawTotalSamples),
    [doc.trim, sampleRate, rawTotalSamples]
  );

  // The part of a library file its search matched (the Library row's highlight), shown on the
  // edit page's waveform; the trim leaves it alone until "Trim to match".
  const matchTrim = useMemo(() => {
    const m = libHit ? matchRegion(libHit) : null;
    if (!m || rawTotalSamples <= 0) {
      return null;
    }
    const fileMs = (rawTotalSamples / sampleRate) * 1000;
    const startMs = Math.round(m.startS * 1000);
    const endMs = Math.max(0, Math.round(fileMs - m.endS * 1000));
    if (startMs + endMs >= fileMs) {
      return null;
    }
    return { startMs, endMs };
  }, [libHit, rawTotalSamples, sampleRate]);
  const matchBand = useMemo(() => {
    if (!matchTrim) {
      return null;
    }
    const [start, end] = trimRegion(matchTrim, sampleRate, rawTotalSamples);
    return { start, end };
  }, [matchTrim, sampleRate, rawTotalSamples]);

  const monoMode = doc.mono;
  // In Trim & Gain the waveform shows the whole source so the IN/OUT handles can be dragged:
  // the edited sound between them and the source, dimmed, outside. Kept while Loop or
  // Variations covers the edit page, which stays visible behind them.
  const placeInSource = useCallback(
    (edited: Float32Array[] | null, region: [number, number] | null): Float32Array[] | null => {
      if (!sourceChannels || !edited || !region) {
        return null;
      }
      const [r0, r1] = region;
      const len = sourceChannels[0]?.length ?? 0;
      if (r0 === 0 && r1 === len) {
        return edited;
      }
      // A mono output (ADR 0039) sits in the source folded the same way, so the dimmed parts
      // outside the trim match the channel shown between them. Display only: the backend folds
      // what plays and is saved.
      const around =
        edited.length === 1 && sourceChannels.length > 1
          ? foldForView(sourceChannels, monoMode)
          : sourceChannels;
      return around.map((ch, c) => {
        const out = new Float32Array(ch);
        const e = edited[c];
        if (e) {
          out.set(e.subarray(0, Math.max(0, Math.min(e.length, len - r0))), r0);
        }
        return out;
      });
    },
    [sourceChannels, monoMode]
  );
  const trimViewChannels = useMemo(
    () => placeInSource(processedChannels, processedRegion),
    [placeInSource, processedChannels, processedRegion]
  );

  // The module view (FX4b): with a module selected, the waveform shows its output, with its
  // input drawn faintly behind it, and its own overlays at its own scale.
  const viewedModule = doc.modules.find((m) => m.id === selectedModule) ?? null;
  const moduleViewActive = Boolean(moduleView && viewedModule && moduleView.id === viewedModule.id);
  // The module's stages still render with Final shown: an EQ's input spectrum uses them.
  const moduleOnWave = moduleViewActive && !showFinal;
  const viewedDef = viewedModule ? moduleDefs?.find((d) => d.type === viewedModule.type) : undefined;
  const viewedLabel = viewedModule ? viewedDef?.label ?? viewedModule.type : "";
  const deltaSupported = page === "edit" && Boolean(viewedDef?.delta);
  const deltaActive = viewPref === "delta" && deltaSupported;
  /** D: the delta, or back to the module's output. */
  const toggleDelta = useCallback(
    () => setViewPref((p) => (p === "delta" ? "output" : "delta")),
    []
  );
  const delta = useMemo(
    () =>
      deltaActive && moduleViewActive && moduleView
        ? deltaOf(
            moduleView.input,
            moduleView.out,
            moduleView.mix,
            moduleView.info?.delta_gain_db ?? 0
          )
        : null,
    [deltaActive, moduleViewActive, moduleView]
  );
  const deltaWave = useMemo(
    () => (delta && moduleOnWave && moduleView ? placeInSource(delta, moduleView.region) : null),
    [delta, moduleOnWave, moduleView, placeInSource]
  );
  // The module's own output and overlays, unless its delta is on the waveform instead.
  const moduleOutOnWave = moduleOnWave && !delta;
  const viewChannels = useMemo(
    () =>
      moduleOutOnWave && moduleView ? placeInSource(moduleView.out, moduleView.region) : null,
    [moduleOutOnWave, moduleView, placeInSource]
  );
  const viewGhost = useMemo(
    () => (moduleOnWave && moduleView ? placeInSource(moduleView.input, moduleView.region) : null),
    [moduleOnWave, moduleView, placeInSource]
  );
  // Superseded audio is emptied (the list, not its channels) once nothing shows it. React
  // keeps memoized callbacks from older renders alive, and each one keeps its whole render's
  // scope, so without this every render's copies of the audio stay in memory: enough to run
  // out of memory on long files after a few edits. Whoever needs a list beyond the render
  // that made it keeps its own copy of the list (see replaceSourceWith).
  const shownAudio = useRef(new Set<Float32Array[]>());
  useEffect(() => {
    const now = new Set<Float32Array[]>();
    for (const a of [
      processedChannels,
      bakedChannels,
      takesBasis,
      moduleView?.out,
      moduleView?.input,
      trimViewChannels,
      viewChannels,
      viewGhost,
      delta,
      deltaWave,
    ]) {
      if (a) {
        now.add(a);
      }
    }
    for (const a of shownAudio.current) {
      if (!now.has(a) && a !== sourceChannels) {
        a.length = 0;
      }
    }
    shownAudio.current = now;
  });

  // The Clipper's threshold lines follow its knobs at once (from the peak reaching it); the
  // value the backend reported takes over when its render of the settled knobs is showing.
  const clipperInputPeak = useMemo(
    () => (moduleView?.input ? peakOf(moduleView.input) : 0),
    [moduleView?.input]
  );
  const clipperMaxReduction = Number(
    moduleDefs?.find((d) => d.type === "clipper")?.params.properties.reduction_db?.maximum ?? 12
  );
  // The Limiter's ceiling is a level its output stays under: drawn straight from the knob.
  const limiterDefaultCeiling = Number(
    moduleDefs?.find((d) => d.type === "limiter")?.params.properties.ceiling_db?.default ?? -1
  );
  // The Gate's threshold is a level its peak detector opens at: drawn straight from the knob.
  const gateDefaultThreshold = Number(
    moduleDefs?.find((d) => d.type === "gate")?.params.properties.threshold_db?.default ?? -40
  );
  const gateThresholdDb =
    viewedModule?.type === "gate"
      ? Number(viewedModule.params.threshold_db ?? gateDefaultThreshold)
      : gateDefaultThreshold;
  const viewClipLevel =
    moduleOutOnWave && viewedModule?.type === "gate" && viewedModule.enabled
      ? 10 ** (gateThresholdDb / 20)
      : moduleOutOnWave && viewedModule?.type === "limiter" && viewedModule.enabled
      ? 10 ** (Number(viewedModule.params.ceiling_db ?? limiterDefaultCeiling) / 20)
      : moduleOutOnWave && viewedModule?.type === "clipper" && viewedModule.enabled
      ? paramsPending || rendering
        ? clipThreshold(
            clipperInputPeak,
            Number(viewedModule.params.reduction_db ?? 0),
            clipperMaxReduction
          )
        : moduleView?.info?.threshold ?? null
      : null;
  const viewFades =
    moduleOutOnWave && viewedModule?.type === "fades" && viewedModule.enabled ? viewedModule : null;
  // A viewed dynamics module draws its gain reduction over the waveform: the backend's trace of
  // its last render, the same one its card's meter reads (ADR 0029).
  const viewedDynamics =
    moduleOutOnWave && viewedModule?.enabled && isDynamics(viewedModule.type) ? viewedModule : null;
  const viewedKind = viewedDynamics ? DYNAMICS[viewedDynamics.type] : null;
  const viewDynTrace = viewedDynamics && moduleViewActive ? moduleView?.trace ?? null : null;
  const viewReduction = useMemo(
    (): ReductionTrace | null =>
      viewDynTrace && moduleView && viewedKind
        ? {
            db: viewDynTrace.gainDb,
            hop: viewDynTrace.hop,
            offset: moduleView.region[0],
            style: viewedKind.wave,
            rangeDb: viewedKind.waveRangeDb,
            // The threshold follows its knob at once; the shading comes with the render.
            label:
              viewedKind.wave === "shade"
                ? `Gate closed (full shade at -${viewedKind.waveRangeDb} dB), threshold ${gateThresholdDb.toFixed(1)} dB`
                : `Gain reduction (top 0 dB, middle -${viewedKind.waveRangeDb} dB)`,
          }
        : null,
    [viewDynTrace, moduleView, viewedKind, gateThresholdDb]
  );
  // Latest marker positions for the keyboard handler. Synced every render and
  // advanced immediately on each nudge, so keys pressed faster than React
  // re-registers the handler build on the newest position, not a stale one.
  const markersRef = useRef({ cropIn: 0, cropOut: 0, loopStart: 0, loopEnd: 0, loopPlayStart: 0 });
  markersRef.current = {
    cropIn: cropStartSamples,
    cropOut: cropEndSamples,
    loopStart,
    loopEnd,
    loopPlayStart,
  };

  // Where the playhead is in an EQ's input, for its live input spectrum: `reversed` when an
  // odd number of Reverse modules flip the sound on the way to the output. Null when stopped.
  const eqInputPosition = useCallback(
    (reversed: boolean, inRegion: boolean): number | null => {
      const tp = transportRef.current;
      const p = tp?.playheadSamples() ?? null;
      if (!tp || p === null) {
        return null;
      }
      const m = markersRef.current;
      const inEdit = tp.mode === "loop" ? m.loopPlayStart + p : p;
      const { cropIn, cropOut } = markersRef.current;
      // In the trimmed region's frame (the module view's input) or in the source's.
      const base = inRegion ? 0 : cropIn;
      const end = inRegion ? cropOut - cropIn : cropOut;
      return reversed ? end - 1 - inEdit : base + inEdit;
    },
    []
  );

  /** Move the trim markers; drags and nudges in quick succession are one undo step. */
  const updateCropPoints = useCallback(
    (nextInSample: number, nextOutSample: number, coalesce = true): [number, number] | null => {
      if (rawTotalSamples < 4) {
        return null;
      }
      const clampedIn = Math.max(
        0,
        Math.min(Math.round(nextInSample), rawTotalSamples - 4)
      );
      const clampedOut = Math.max(
        clampedIn + 4,
        Math.min(Math.round(nextOutSample), rawTotalSamples)
      );
      const nextTrimStartMs = Math.round((clampedIn / sampleRate) * 1000);
      const nextTrimEndMs = Math.round(
        ((rawTotalSamples - clampedOut) / sampleRate) * 1000
      );
      dispatchChain(
        { kind: "trim", startMs: nextTrimStartMs, endMs: nextTrimEndMs },
        coalesce ? "trim" : undefined
      );
      // The positions the new state will derive (ms-rounded, as cropStart/EndSamples do).
      const inSamples = Math.round((nextTrimStartMs / 1000) * sampleRate);
      return [
        inSamples,
        Math.max(
          inSamples + 4,
          rawTotalSamples - Math.round((nextTrimEndMs / 1000) * sampleRate)
        ),
      ];
    },
    [rawTotalSamples, sampleRate, dispatchChain]
  );

  const trimToMatch = useCallback(() => {
    if (!matchTrim || !matchBand) {
      return;
    }
    dispatchChain({ kind: "trim", startMs: matchTrim.startMs, endMs: matchTrim.endMs });
    setStatusMsg(
      `Trimmed to the search match: ${(matchBand.start / sampleRate).toFixed(1)}s to ${(
        matchBand.end / sampleRate
      ).toFixed(1)}s`
    );
  }, [matchTrim, matchBand, sampleRate, dispatchChain]);

  const handleAutoTrimSilence = useCallback(() => {
    const session = fxRef.current;
    if (!session || !sourceChannels || sourceChannels.length === 0) {
      return;
    }
    const signal = renderJobs.current.controller.signal;
    session
      .detectSilence(signal)
      .then((found) => {
        if (signal.aborted) {
          return;
        }
        const trimStartMs = Math.round((found.start / sampleRate) * 1000);
        const trimEndMs = Math.round(((found.frames - found.end) / sampleRate) * 1000);
        dispatchChain({ kind: "trim", startMs: trimStartMs, endMs: trimEndMs });
        setStatusMsg(
          `Auto-trimmed silence: ${trimStartMs}ms from start, ${trimEndMs}ms from end`
        );
      })
      .catch((err) => {
        if (signal.aborted) {
          return;
        }
        reportError(`Trim silence failed: ${err instanceof Error ? err.message : String(err)}`);
      });
  }, [sourceChannels, sampleRate, dispatchChain, reportError]);

  // The loop (ADR 0029): the backend bakes it. Every change to the points or the crossfade asks
  // for its layout, seam view, metrics and crossfade (coalesced: one request in flight, only the
  // latest waits); once the points settle, the baked loop itself comes, to play and output.
  /** Answers without audio, by request key, newest last: a change back, or the placed points'
   * own request, needs no round trip. Cleared with the sound. */
  const loopAnswers = useRef(new Map<string, LoopResult>());
  /** The key of the loop on screen now; an answer for another one is only shown, never played. */
  const loopKeyRef = useRef<string | null>(null);
  const loopBakedRef = useRef(loopBaked);
  loopBakedRef.current = loopBaked;
  /** Play was asked for before any baked loop arrived: from the loop's start, or shortly
   * before its wrap (the seam audition). */
  const playLoopOnBake = useRef<"start" | "seam" | null>(null);
  /** The next baked loop is fetched without waiting for the points to settle. */
  const loopSettleNow = useRef(false);
  /** The key of the loop the seam view, metrics and crossfade on screen describe. */
  const loopViewKeyRef = useRef<string | null>(null);
  const showLoop = (key: string, q: LoopQuery, res: LoopResult): void => {
    loopViewKeyRef.current = key;
    setLoopView({ q, res });
  };
  /** An answer to a request that may move the points: they move to where the backend put them,
   * and the answer stands for those points too. Returns the key it stands for now. */
  const adoptPlaced = (q: Omit<LoopQuery, "audio">, res: LoopResult): string => {
    const placed = loopKey({ ...q, start: res.start, end: res.end, snap: false, align: false });
    rememberLoop(loopAnswers.current, placed, res);
    loopKeyRef.current = placed;
    setLoopStart(res.start);
    setLoopEnd(res.end);
    setLoopUnplaced(false);
    return placed;
  };
  const loopRequests = useMemo(
    () =>
      coalescer(
        (q: LoopQuery) => {
          const session = fxRef.current;
          return session
            ? session.loop(q.chain, q, renderJobs.current.controller.signal)
            : Promise.reject(new Error("No sound loaded"));
        },
        (res: LoopResult, q) => {
          // The edit changed meanwhile: its positions point into other audio.
          if (res.frames !== q.len || (processedChainRef.current ?? DRY_CHAIN) !== q.chain) {
            return;
          }
          const key = loopKey(q);
          const current = key === loopKeyRef.current;
          const keys = [key];
          rememberLoop(loopAnswers.current, key, res);
          if (current && movesPoints(q)) {
            keys.push(adoptPlaced(q, res));
          }
          // An answer for points left behind is shown while it is the newest there is, never
          // over the view of the points on screen.
          if (current || loopViewKeyRef.current !== loopKeyRef.current) {
            showLoop(key, q, res);
          }
          if (res.channels && current) {
            setLoopBaked({ keys, res });
            const tp = ensureTransport();
            tp.setLoopAudio(tp.makeBuffer(res.channels, res.sampleRate));
            const pending = playLoopOnBake.current;
            playLoopOnBake.current = null;
            if (pending) {
              tp.playLoop(pending === "seam" ? seamAuditionOffset(res.length, res.sampleRate) : 0);
            }
          }
        },
        (err: unknown) => {
          if (playLoopOnBake.current) {
            playLoopOnBake.current = null;
            // A loop that was playing before goes on playing.
            if (!transportRef.current?.playing) {
              setIsPlaying(false);
            }
          }
          if (!renderJobs.current.controller.signal.aborted) {
            reportError(`Loop failed: ${err instanceof Error ? err.message : String(err)}`);
          }
        }
      ),
    [ensureTransport, reportError]
  );
  // Answers belong to the sound they were made of: dropped while it renders anew.
  const [loopBasis, setLoopBasis] = useState(processedChannels);
  if (loopBasis !== processedChannels) {
    setLoopBasis(processedChannels);
    setLoopView(null);
    setLoopBaked(null);
    loopAnswers.current.clear();
    loopViewKeyRef.current = null;
  }
  const loopQuery = useMemo(
    (): Omit<LoopQuery, "audio"> | null =>
      onLoopPage && processedChannels && loopSpec
        ? {
            chain: processedChainRef.current ?? DRY_CHAIN,
            len: processedChannels[0]?.length ?? 0,
            ...(loopUnplaced ? loopSet : { start: loopStart, end: loopEnd, snap: false, align: false }),
            spec: loopSpec,
          }
        : null,
    [onLoopPage, processedChannels, loopSpec, loopStart, loopEnd, loopSet, loopUnplaced]
  );
  useEffect(() => {
    if (!loopQuery) {
      loopRequests.cancel();
      loopKeyRef.current = null;
      return;
    }
    const key = loopKey(loopQuery);
    loopKeyRef.current = key;
    const baked = loopBakedRef.current;
    if (baked?.keys.includes(key)) {
      if (movesPoints(loopQuery)) {
        setLoopBaked({ keys: [...baked.keys, adoptPlaced(loopQuery, baked.res)], res: baked.res });
      }
      showLoop(key, { ...loopQuery, audio: true }, baked.res);
      // Play asked for while the points were elsewhere: this loop is baked and loaded already.
      const pending = playLoopOnBake.current;
      playLoopOnBake.current = null;
      if (pending) {
        const res = baked.res;
        ensureTransport().playLoop(
          pending === "seam" ? seamAuditionOffset(res.length, res.sampleRate) : 0
        );
      }
      return;
    }
    const known = loopAnswers.current.get(key);
    if (known && movesPoints(loopQuery)) {
      adoptPlaced(loopQuery, known);
      return;
    }
    // Nothing to play yet: the baked loop comes at once, with the rest of the answer.
    const now = !baked || loopSettleNow.current;
    loopSettleNow.current = false;
    if (known) {
      showLoop(key, { ...loopQuery, audio: false }, known);
    } else if (!now) {
      loopRequests.request({ ...loopQuery, audio: false });
    }
    const timer = window.setTimeout(
      () => loopRequests.request({ ...loopQuery, audio: true }),
      now ? 0 : LOOP_SETTLE_MS
    );
    return () => window.clearTimeout(timer);
  }, [loopQuery, loopRequests, ensureTransport]);
  const loopQueryRef = useRef(loopQuery);
  loopQueryRef.current = loopQuery;
  /** Play (or audition the seam) as soon as the loop on screen is baked: asked for now. */
  const playWhenBaked = useCallback(
    (how: "start" | "seam") => {
      playLoopOnBake.current = how;
      const q = loopQueryRef.current;
      if (q) {
        loopRequests.request({ ...q, audio: true });
      }
    },
    [loopRequests]
  );

  // What 'file' playback plays: the edit's result, or the selected module's delta while that is
  // on. The delta is in the module's own frame; an odd number of Reverse modules after it flips
  // it into the result's frame, so both play the same moment at the same position. Switching
  // between the two (or between two modules' deltas) crossfades; a new render of the same one
  // swaps in place, as before. While a newly selected module's delta renders, the last one plays.
  const deltaReversed = useMemo(() => {
    const at = doc.modules.findIndex((m) => m.id === moduleView?.id);
    return (
      at >= 0 &&
      doc.modules.slice(at + 1).filter((m) => m.enabled && m.type === "reverse").length % 2 === 1
    );
  }, [doc.modules, moduleView?.id]);
  const fileAudioSet = useRef<{ key: string; channels: Float32Array[]; reversed: boolean } | null>(
    null
  );
  useEffect(() => {
    const last = fileAudioSet.current;
    let next: { key: string; channels: Float32Array[]; reversed: boolean } | null = null;
    if (deltaActive && delta && moduleView) {
      next = { key: `delta:${moduleView.id}`, channels: delta, reversed: deltaReversed };
    } else if (deltaActive && last?.key.startsWith("delta:")) {
      return;
    } else if (processedChannels && processedChannels.length > 0) {
      next = { key: "result", channels: processedChannels, reversed: false };
    }
    if (
      !next ||
      (last &&
        last.key === next.key &&
        last.channels === next.channels &&
        last.reversed === next.reversed)
    ) {
      return;
    }
    const tp = ensureTransport();
    const chs = next.reversed ? reversedCopy(next.channels) : next.channels;
    tp.setFileAudio(tp.makeBuffer(chs, sampleRate), last && last.key !== next.key ? SWAP_CROSSFADE_S : 0);
    fileAudioSet.current = next;
  }, [deltaActive, delta, moduleView, deltaReversed, processedChannels, sampleRate, ensureTransport]);

  // Peak/RMS of what this page outputs: the loop on the loop page, else the edit.
  useEffect(() => {
    const chs = onLoopPage ? bakedChannels : processedChannels;
    if (chs && chs.length > 0) {
      setSignalStats(measureSignalStats(chs));
    }
  }, [onLoopPage, bakedChannels, processedChannels]);

  /** Move the loop points (kept inside the sound, at least two frames apart). With `shouldSnap`
   * and `align` the backend moves them (onto zero crossings, the crossfade's sides into phase)
   * when it bakes them, and they follow; a marker nudged by key stays exactly where it is put. */
  const updateLoopPoints = useCallback(
    (
      nextStart: number,
      nextEnd: number,
      shouldSnap = snapZero,
      align = true
    ): [number, number] | null => {
      const len = (processedChannels ?? sourceChannels)?.[0]?.length ?? 0;
      if (len < 2) {
        return null;
      }
      const s = Math.max(0, Math.min(Math.round(nextStart), len - 2));
      const e = Math.max(s + 2, Math.min(Math.round(nextEnd), len));
      // The marker left alone keeps the place it was set to, not the one it was aligned to, or
      // it would wander off as the other one is dragged.
      const kept = align
        ? { start: s === loopStart ? loopSet.start : s, end: e === loopEnd ? loopSet.end : e }
        : { start: s, end: e };
      placeLoop({ ...kept, snap: shouldSnap, align }, { start: s, end: e });
      return [s, e];
    },
    [processedChannels, sourceChannels, snapZero, loopStart, loopEnd, loopSet, placeLoop]
  );

  // Playhead RAF loop (only for the session in front)
  useEffect(() => {
    if (!active) {
      return;
    }
    let rafId = 0;
    const tick = () => {
      const tp = transportRef.current;
      let shown: number | null = null;
      const offsetInRaw = showCrop ? cropStartSamples : 0;
      if (tp && processedChannels) {
        if (tp.playing) {
          const p = tp.positionSamples();
          shown =
            p === null
              ? null
              : tp.mode === "loop"
              ? offsetInRaw + loopPlayStart + p
              : offsetInRaw + p;
          if (shown !== null) {
            cursorRef.current = shown - offsetInRaw;
          }
          const stopAt = splitStopAtRef.current;
          if (stopAt !== null && tp.mode === "file" && shown !== null && shown >= stopAt) {
            // A piece played through: park at its end, as the output would.
            tp.pause();
            tp.seek(stopAt);
            cursorRef.current = stopAt;
            shown = stopAt;
            splitStopAtRef.current = null;
            setSplitPlaying(null);
            setIsPlaying(false);
          }
        } else if (cursorVisibleRef.current) {
          shown = offsetInRaw + cursorRef.current;
        }
      }
      waveRef.current?.setPlayhead(shown);
      if (processedChannels) {
        setTimePosText(
          formatDuration(
            Math.max(0, (shown ?? 0) - offsetInRaw),
            sampleRate
          )
        );
      }

      // Independent mini playhead for variation take cards
      const varActive = varSourceRef.current;
      if (varActive) {
        const ctx = editorAudioContext();
        const elapsed = Math.max(0, ctx.currentTime - varActive.startedAt);
        const ratio = Math.min(
          1,
          elapsed / Math.max(0.01, varActive.durationS)
        );
        setVarPlayRatio(ratio);
      }

      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [active, processedChannels, loopPlayStart, sampleRate, showCrop, cropStartSamples]);

  // Transport actions
  /** Plain playback takes over from a piece: no stop at its end any more. */
  const clearPiecePlayback = useCallback(() => {
    splitStopAtRef.current = null;
    setSplitPlaying(null);
  }, []);

  const togglePlay = useCallback(() => {
    if (!processedChannels) {
      return;
    }
    stopVariationPlayback();
    clearPiecePlayback();
    const tp = ensureTransport();
    if (tp.playing || playLoopOnBake.current) {
      playLoopOnBake.current = null;
      tp.pause();
      const p = tp.positionSamples();
      if (p !== null) {
        cursorRef.current = tp.mode === "loop" ? loopPlayStart + p : p;
      }
      setIsPlaying(false);
    } else {
      cursorVisibleRef.current = true;
      const cur = cursorRef.current;
      const len = processedChannels[0]?.length ?? 0;
      if (loopAudition) {
        const baked = currentBake(loopBaked, loopKeyRef.current);
        if (baked) {
          const rel = cur - loopPlayStart;
          tp.playLoop(rel >= 0 && rel < baked.length ? rel : 0);
        } else {
          // The loop on screen is not baked yet (the points just moved): it plays once it is.
          playWhenBaked("start");
        }
      } else {
        tp.playFile(cur >= len - 1 ? 0 : cur);
      }
      setIsPlaying(true);
    }
  }, [
    processedChannels,
    ensureTransport,
    loopBaked,
    loopPlayStart,
    loopAudition,
    playWhenBaked,
    stopVariationPlayback,
    clearPiecePlayback,
  ]);

  const stopPlayback = useCallback(() => {
    stopVariationPlayback();
    clearPiecePlayback();
    playLoopOnBake.current = null;
    const tp = transportRef.current;
    if (!tp) {
      return;
    }
    tp.stop();
    cursorRef.current = onLoopPage ? loopStart : 0;
    cursorVisibleRef.current = false;
    setIsPlaying(false);
  }, [onLoopPage, loopStart, stopVariationPlayback, clearPiecePlayback]);

  const restartLoop = useCallback(() => {
    const tp = transportRef.current;
    const from = onLoopPage ? loopStart : 0;
    cursorRef.current = from;
    cursorVisibleRef.current = true;
    // From the start means the whole sound again, not the Split piece that was playing.
    clearPiecePlayback();
    if (tp?.playing) {
      if (loopAudition) {
        tp.playLoop(0);
      } else {
        tp.playFile(from);
      }
    }
  }, [onLoopPage, loopStart, loopAudition, clearPiecePlayback]);

  const auditionSeam = useCallback(() => {
    if (!processedChannels) {
      return;
    }
    const tp = ensureTransport();
    const baked = currentBake(loopBaked, loopKeyRef.current);
    if (baked) {
      // Start shortly before the wrap, so the listener hears it at once.
      const offset = seamAuditionOffset(baked.length, sampleRate);
      cursorRef.current = loopPlayStart + offset;
      tp.playLoop(offset);
    } else {
      playWhenBaked("seam");
    }
    cursorVisibleRef.current = true;
    setIsPlaying(true);
    setStatusMsg("Playing across the loop join (E → S)…");
  }, [processedChannels, ensureTransport, loopBaked, loopPlayStart, sampleRate, playWhenBaked]);

  const seekToSample = useCallback(
    (sample: number) => {
      if (!processedChannels) {
        return;
      }
      const localSample = showCrop ? sample - cropStartSamples : sample;
      const len = processedChannels[0].length;
      const s = Math.max(0, Math.min(Math.round(localSample), len - 1));
      splitStopAtRef.current = null;
      setSplitPlaying(null);
      cursorRef.current = s;
      cursorVisibleRef.current = true;
      const tp = transportRef.current;
      if (!tp || !tp.playing) {
        return;
      }
      const baked = loopBaked?.res;
      if (loopAudition && baked && s >= loopStart && s < loopEnd) {
        tp.playLoop(Math.max(0, Math.min(baked.length - 1, s - loopPlayStart)));
      } else {
        tp.playFile(s);
      }
    },
    [
      processedChannels,
      showCrop,
      cropStartSamples,
      loopAudition,
      loopBaked,
      loopStart,
      loopEnd,
      loopPlayStart,
    ]
  );

  useLayoutEffect(() => {
    const base = baseRef.current;
    if (base) {
      base.inert = page !== "edit";
      if (page === "edit") {
        base.removeAttribute("aria-hidden");
      } else {
        base.setAttribute("aria-hidden", "true");
      }
    }
  }, [page]);

  useLayoutEffect(() => {
    const header = editHeaderRef.current;
    const base = baseRef.current;
    if (!header || !base) {
      return;
    }
    const ro = new ResizeObserver(() => {
      base.parentElement?.style.setProperty("--sfx-sheet-top", `${header.offsetHeight}px`);
    });
    ro.observe(header);
    return () => ro.disconnect();
  }, []);

  /** Leave for another Studio page: playback stops, the page opens at the start. */
  const goToPage = useCallback(
    (next: StudioPage) => {
      if (next === page) {
        return;
      }
      if (page === "loop") {
        searchAbortRef.current?.abort();
        searchAbortRef.current = null;
        setSearching(false);
      }
      stopVariationPlayback();
      clearPiecePlayback();
      playLoopOnBake.current = null;
      transportRef.current?.stop();
      cursorRef.current = 0;
      cursorVisibleRef.current = false;
      setIsPlaying(false);
      // A page plays its own output: a delta left on would come back unasked.
      setViewPref((p) => (p === "delta" ? "output" : p));
      setPage(next);
    },
    [page, stopVariationPlayback, clearPiecePlayback]
  );

  // Leaving the tab (or being held for Undo) stops playback; the position is kept.
  useEffect(() => {
    if (active) {
      return;
    }
    // A replaced session is held for Undo: it comes back without a dialog in front.
    setSaveDlg(null);
    stopVariationPlayback();
    // A Split piece stops with the rest, so coming back plays nothing of it (T3, S18).
    clearPiecePlayback();
    if (playLoopOnBake.current) {
      playLoopOnBake.current = null;
      setIsPlaying(false);
    }
    const tp = transportRef.current;
    if (tp?.playing) {
      const p = tp.positionSamples();
      tp.pause();
      if (p !== null) {
        cursorRef.current =
          tp.mode === "loop"
            ? markersRef.current.loopPlayStart + p
            : p;
      }
      setIsPlaying(false);
    }
  }, [active, stopVariationPlayback, clearPiecePlayback]);

  // Auto-Loop Search via Web Worker
  const applyCandidate = useCallback(
    (index: number, list: LoopCandidate[] = candidates) => {
      const c = list[index];
      if (!c || !processedChannels) {
        return;
      }
      setCandIndex(index);
      const pts = updateLoopPoints(c.start, c.end, snapZero);
      if (!pts) {
        return;
      }
      cursorRef.current = pts[0];
      cursorVisibleRef.current = true;
      const tp = transportRef.current;
      if (tp?.playing) {
        const len = processedChannels[0]?.length ?? 0;
        const newKey = loopSpec
          ? loopKey({ len, start: pts[0], end: pts[1], snap: snapZero, align: true, spec: loopSpec })
          : null;
        const same = newKey !== null && loopBaked?.keys.includes(newKey);
        if (loopAudition && same) {
          tp.playLoop(0);
        } else if (loopAudition && loopKeyRef.current === newKey) {
          // The same points, not baked yet: ask for them now.
          playWhenBaked("start");
        } else if (loopAudition) {
          // The new loop plays from its start as soon as it is baked; the old one plays until.
          playLoopOnBake.current = "start";
          loopSettleNow.current = true;
        } else {
          tp.playFile(pts[0]);
        }
      }
      const pct = Math.round(c.score * 100);
      const durS = ((c.end - c.start) / sampleRate).toFixed(2);
      setStatusMsg(
        `Applied loop suggestion #${index + 1}/${
          list.length
        } (${pct}% match · ${durS}s)`
      );
    },
    [
      candidates,
      processedChannels,
      updateLoopPoints,
      snapZero,
      sampleRate,
      loopAudition,
      loopSpec,
      loopBaked,
      playWhenBaked,
    ]
  );

  const runLoopSearch = useCallback(() => {
    const chs = processedChannels ?? sourceChannels;
    const session = fxRef.current;
    if (!chs || chs.length === 0 || !session) {
      return;
    }
    searchAbortRef.current?.abort();
    const controller = new AbortController();
    searchAbortRef.current = controller;
    setSearching(true);
    setNoLoopsReason(null);

    const fileLen = chs[0].length;
    const isEndNearEof = loopEnd >= fileLen - Math.round(0.05 * sampleRate);
    const pairMode =
      searchModePref === "pairs"
        ? true
        : searchModePref === "fixed-end"
        ? false
        : isEndNearEof;

    setStatusMsg(
      pairMode
        ? "Finding loop points…"
        : "Finding loop starts that match the end marker…"
    );

    const chain = (processedChannels && processedChainRef.current) || DRY_CHAIN;
    session
      .loopCandidates(
        chain,
        {
          mode: pairMode ? "pairs" : "fixed_end",
          loopEnd: pairMode ? undefined : loopEnd,
          minLengthS: minLoopSec || 1.5,
          windowMs: searchWindowMs || 400,
        },
        controller.signal
      )
      .then((res) => {
        if (controller.signal.aborted || pageRef.current !== "loop") {
          return;
        }
        if (
          res.frames !== fileLen ||
          (processedChainRef.current ?? DRY_CHAIN) !== chain
        ) {
          // The edit changed while the search ran; its positions point into other audio.
          const msg = "The sound changed during the search. Find loops again.";
          setCandidates([]);
          setCandIndex(-1);
          setNoLoopsReason(msg);
          setStatusMsg(msg);
          return;
        }
        setCandidates(res.candidates);
        if (res.candidates.length === 0) {
          const msg = res.reason ?? "Try a shorter minimum loop length.";
          setCandIndex(-1);
          setNoLoopsReason(msg);
          setStatusMsg(`No loops found. ${msg}`);
          return;
        }
        applyCandidate(0, res.candidates);
      })
      .catch((err) => {
        if (controller.signal.aborted) {
          return;
        }
        reportError(`Loop search failed: ${err instanceof Error ? err.message : String(err)}`);
      })
      .finally(() => {
        if (searchAbortRef.current === controller) {
          searchAbortRef.current = null;
          setSearching(false);
        }
      });
  }, [
    processedChannels,
    sourceChannels,
    loopEnd,
    sampleRate,
    searchModePref,
    minLoopSec,
    searchWindowMs,
    applyCandidate,
    reportError,
  ]);

  const resetLoop = useCallback(() => {
    placeLoop(wholeLoop(processedChannels?.[0]?.length ?? 0));
    setLoopSpec(loopDefaults);
    setCandidates([]);
    setNoLoopsReason(null);
    setCandIndex(-1);
    setStatusMsg("The whole sound loops again");
  }, [processedChannels, loopDefaults, placeLoop]);

  /** The baked loop of the points and crossfade on screen, and the frame of the edited sound
   * it starts at: the one playing when it is current, else baked now. */
  const bakedLoopNow = useCallback(async (): Promise<{
    channels: Float32Array[];
    start: number;
  } | null> => {
    const session = fxRef.current;
    if (!loopQuery || !session) {
      return null;
    }
    const baked = loopBaked?.keys.includes(loopKey(loopQuery)) ? loopBaked.res : null;
    const res = baked ?? (await session.loop(loopQuery.chain, { ...loopQuery, audio: true }));
    return res.channels && { channels: res.channels, start: res.start + res.headSkip };
  }, [loopQuery, loopBaked]);

  // A loop made here and edited again saves as "x.edit", not "x.loop.edit";
  // only derived names are stripped, so a real "foo.edit.wav" keeps its name.
  const stemBase =
    source.kind === "derived" ? baseName.replace(/\.(loop|edit)$/i, "") : baseName;

  // ----- Split -----
  const onSplitPage = page === "split";
  /** The backend's plan for the sound on screen (backend/fx/split.py); empty until it answers. */
  const [splitResult, setSplitResult] = useState<SplitResult>(EMPTY_SPLIT);
  /** While a cut line is dragged: where the pointer has it (drawn at once, before the plan). */
  const [draggedCut, setDraggedCut] = useState<{ id: number; at: number; from: number | null } | null>(
    null
  );
  /** The request that made `splitResult`, so the faded output is made from the same cuts. */
  const splitPlanReqRef = useRef<{ chain: FxChainSpec; req: SplitRequest } | null>(null);
  const dragIdRef = useRef<number | null>(null);
  dragIdRef.current = draggedCut?.id ?? null;
  const splitRequests = useMemo(
    () =>
      coalescer(
        (q: { chain: FxChainSpec; len: number; req: SplitRequest }) => {
          const session = fxRef.current;
          return session
            ? session.split(q.chain, q.req, renderJobs.current.controller.signal)
            : Promise.reject(new Error("No sound loaded"));
        },
        (res: SplitResult, q) => {
          // The edit changed meanwhile: its positions point into other audio.
          if (res.frames === q.len && (processedChainRef.current ?? DRY_CHAIN) === q.chain) {
            splitPlanReqRef.current = { chain: q.chain, req: q.req };
            setSplitResult(res);
            // A cut by hand that snapped onto another one's frame was dropped by the backend:
            // forget it too, or removing the other would bring it back.
            const kept = new Set(res.cuts.flatMap((c) => (c.id !== undefined ? [c.id] : [])));
            setManualCuts((prev) =>
              prev === q.req.manualCuts && prev.some((m) => !kept.has(m.id) && m.id !== dragIdRef.current)
                ? prev.filter((m) => kept.has(m.id) || m.id === dragIdRef.current)
                : prev
            );
          }
        },
        (err: unknown) => {
          if (!renderJobs.current.controller.signal.aborted) {
            reportError(`Split failed: ${err instanceof Error ? err.message : String(err)}`);
          }
        }
      ),
    [reportError]
  );
  // Joins, hand-placed cuts and left-out pieces belong to the sound they were made on: cleared
  // while rendering, so no request ever pairs them with a new sound.
  const [splitBasis, setSplitBasis] = useState(processedChannels);
  if (splitBasis !== processedChannels) {
    setSplitBasis(processedChannels);
    setJoinedCuts(new Set());
    setMovedCuts(new Set());
    setManualCuts([]);
    setLeftOutAt(new Set());
    setPieceNames(new Map());
    setSplitResult(EMPTY_SPLIT);
    setDraggedCut(null);
  }
  // Every change asks the backend again; while a request runs, only the latest waits.
  useEffect(() => {
    if (!onSplitPage || !processedChannels || !splitSpec) {
      splitRequests.cancel();
      setDraggedCut(null);
      return;
    }
    splitRequests.request({
      chain: processedChainRef.current ?? DRY_CHAIN,
      len: processedChannels[0]?.length ?? 0,
      req: {
        spec: splitSpec,
        joinedAt: [...joinedCuts],
        movedAt: [...movedCuts],
        manualCuts,
        leftOutAt: [...leftOutAt],
        names: [...pieceNames].map(([at, name]) => ({ at, name })),
        baseName: stemBase,
      },
    });
  }, [
    onSplitPage,
    processedChannels,
    splitSpec,
    joinedCuts,
    movedCuts,
    manualCuts,
    leftOutAt,
    pieceNames,
    stemBase,
    splitRequests,
  ]);
  const splitPlan = splitResult;
  // With fades on, the audio Download and Save write comes from the backend (the fades are made
  // there, backend/fx/split.py); without them the pieces are cut from the sound on screen.
  const splitFade = splitSpec?.fade ?? false;
  const [splitOutputs, setSplitOutputs] = useState<{
    plan: SplitResult;
    oneFile: boolean;
    items: { name: string; channels: Float32Array[] }[];
  } | null>(null);
  useEffect(() => {
    const q = splitPlanReqRef.current;
    const session = fxRef.current;
    // The plan on screen was made with the settings now set (else its answer is on its way).
    if (
      !onSplitPage ||
      !splitFade ||
      !q ||
      !session ||
      q.req.spec !== splitSpec ||
      splitResult.segments.length === 0
    ) {
      setSplitOutputs(null);
      return;
    }
    const oneFile = splitOneFile;
    const ctl = new AbortController();
    const plan = splitResult;
    session.splitOutput(q.chain, q.req, oneFile, ctl.signal).then(
      (items) => setSplitOutputs({ plan, oneFile, items }),
      (err: unknown) => {
        if (!ctl.signal.aborted) {
          reportError(`Split failed: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
    );
    return () => ctl.abort();
  }, [onSplitPage, splitFade, splitSpec, splitResult, splitOneFile, reportError]);
  /** The faded audio for the plan on screen; null while the backend is still making it. */
  const fadedOutputs =
    splitFade && splitOutputs && splitOutputs.plan === splitResult && splitOutputs.oneFile === splitOneFile
      ? splitOutputs.items
      : null;
  /** The faded audio is still being made: Download and Save wait for it. */
  const outputWaiting = onSplitPage && splitFade && !fadedOutputs && splitResult.segments.length > 0;
  const splitIncluded = splitResult.included;
  const splitStems = splitResult.names;
  /** The first piece in file `idx`: a file's name and left-out mark sit on its middle frame, so
   * they stay there when the pieces after it are unjoined. */
  const markFrame = useCallback(
    (idx: number) => {
      const row = splitPlan.rows.find((r) => r.piece === idx);
      return row ? Math.floor((row.start + row.end) / 2) : 0;
    },
    [splitPlan.rows]
  );
  /** Include file `idx` in the output, or leave it out. */
  const toggleIncluded = useCallback(
    (idx: number) => {
      const seg = splitPlan.segments[idx];
      if (!seg) {
        return;
      }
      setLeftOutAt((prev) => {
        const inside = [...prev].filter((a) => a >= seg.start && a < seg.end);
        if (inside.length > 0) {
          return new Set([...prev].filter((a) => !inside.includes(a)));
        }
        return new Set(prev).add(markFrame(idx));
      });
    },
    [splitPlan.segments, markFrame]
  );
  /** Name file `idx` (an empty name goes back to its default); the backend makes it a safe,
   * unique file name. */
  const renamePiece = useCallback(
    (idx: number, name: string) => {
      const seg = splitPlan.segments[idx];
      if (!seg) {
        return;
      }
      setPieceNames((prev) => {
        const next = new Map([...prev].filter(([at]) => at < seg.start || at >= seg.end));
        if (name.trim() !== "") {
          next.set(markFrame(idx), name.trim());
        }
        return next;
      });
    },
    [splitPlan.segments, markFrame]
  );
  const pieceCount = splitPlan.rows.length;
  useEffect(() => {
    setSplitActive((i) => Math.max(0, Math.min(i, pieceCount - 1)));
  }, [pieceCount]);

  const selectPiece = useCallback((idx: number) => {
    setSplitActive(idx);
    setSplitWhole(false);
  }, []);
  /** Select file `idx` with all its joined pieces. */
  const selectFile = useCallback(
    (idx: number) => {
      setSplitActive(Math.max(0, splitPlan.rows.findIndex((r) => r.piece === idx)));
      setSplitWhole(true);
    },
    [splitPlan.rows]
  );
  /** The selected file and its first and last piece; null while a single piece is selected. */
  const activeFile = useMemo(() => {
    const idx = splitPlan.rows[splitActive]?.piece;
    if (!splitWhole || idx === undefined) {
      return null;
    }
    const first = splitPlan.rows.findIndex((r) => r.piece === idx);
    const last = first + splitPlan.rows.filter((r) => r.piece === idx).length - 1;
    return last > first ? { idx, first, last } : null;
  }, [splitPlan.rows, splitActive, splitWhole]);

  const addCut = useCallback(
    (sample: number) => {
      const len = processedChannels?.[0]?.length ?? 0;
      const at = Math.round(sample);
      if (at <= 0 || at >= len) {
        return;
      }
      clearPiecePlayback();
      // The backend snaps it to the nearest zero crossing (within 5 ms), so it doesn't click.
      setManualCuts((prev) =>
        prev.some((m) => m.at === at) ? prev : [...prev, { id: nextCutId.current++, at }]
      );
      setStatusMsg("Added a cut");
    },
    [processedChannels, clearPiecePlayback]
  );

  /** A cut line dragged: a manual cut moves; an automatic one gives way to a manual cut that
   * follows the pointer. A joined line dragged is a cut again where it lands. The line follows
   * the pointer at once; the pieces follow when the backend answers (it snaps the cut to a zero
   * crossing). */
  const moveCut = useCallback(
    (cut: SplitCut, sample: number, done: boolean) => {
      const at = Math.round(sample);
      let id = cut.id;
      if (id === undefined) {
        const d = draggedAutoCut.current;
        if (d && d.at === cut.at) {
          id = d.id;
        } else {
          id = nextCutId.current++;
          draggedAutoCut.current = { at: cut.at, id };
          clearPiecePlayback();
          setMovedCuts((prev) => new Set(prev).add(cut.at));
          setJoinedCuts((prev) => withoutPause(prev, cut));
        }
      }
      const moving = id;
      setManualCuts((prev) =>
        prev.some((m) => m.id === moving)
          ? prev.map((m) => (m.id === moving ? { id: moving, at } : m))
          : [...prev, { id: moving, at }]
      );
      if (done) {
        draggedAutoCut.current = null;
        setDraggedCut(null);
        setStatusMsg("Moved a cut");
      } else {
        setDraggedCut({ id: moving, at, from: cut.id !== undefined ? null : cut.at });
      }
    },
    [clearPiecePlayback]
  );

  /** Click on a cut line: join there, cut again where it was joined or moved away, or remove a
   * manual cut (joined or not). */
  const toggleCut = useCallback(
    (cut: SplitCut) => {
      if (cut.state === "merged") {
        return;
      }
      clearPiecePlayback();
      if (cut.id !== undefined) {
        setManualCuts((prev) => prev.filter((m) => m.id !== cut.id));
        setStatusMsg("Removed a cut");
        return;
      }
      setMovedCuts((prev) => withoutPause(prev, cut));
      setJoinedCuts((prev) => {
        const next = withoutPause(prev, cut);
        return cut.state === "cut" ? next.add(cut.at) : next;
      });
      setStatusMsg(cut.state === "cut" ? "Joined two pieces" : "Cut again at this pause");
    },
    [clearPiecePlayback]
  );

  /** Join piece `idx` with the next one, or unjoin the two. Cuts by hand between them stay, so
   * either can be taken back. A joined pause such a cut stands in is the cut's from here on
   * (moved): else joining both would leave no edge between the pieces to unjoin at. */
  const toggleJoin = useCallback(
    (idx: number) => {
      const row = splitPlan.rows[idx];
      const next = splitPlan.rows[idx + 1];
      if (!row || !next) {
        return;
      }
      clearPiecePlayback();
      const join = row.piece !== next.piece;
      const cuts = row.link.map((i) => splitPlan.cuts[i]);
      const hand = new Set(cuts.flatMap((c) => (c.id !== undefined ? [c.id] : [])));
      if (hand.size > 0) {
        setManualCuts((prev) => prev.map((m) => (hand.has(m.id) ? { ...m, joined: join } : m)));
        const taken = splitPlan.cuts.filter(
          (p) =>
            p.state === "joined" &&
            p.id === undefined &&
            !cuts.includes(p) &&
            cuts.some((c) => c.id !== undefined && c.at >= p.pause.start && c.at <= p.pause.end)
        );
        if (taken.length > 0) {
          setMovedCuts((prev) => new Set([...prev, ...taken.map((p) => p.at)]));
          setJoinedCuts((prev) => taken.reduce(withoutPause, new Set(prev)));
        }
      }
      const pauses = cuts.filter((c) => c.id === undefined);
      if (pauses.length > 0) {
        setJoinedCuts((prev) => {
          const kept = pauses.reduce(withoutPause, new Set(prev));
          return join ? new Set([...kept, ...pauses.map((c) => c.at)]) : kept;
        });
      }
      setStatusMsg(join ? "Joined two pieces" : "Unjoined two pieces");
    },
    [splitPlan, clearPiecePlayback]
  );

  /** Play one stretch of the sound and stop at its end. */
  const playSpan = useCallback(
    (span: SplitSegment) => {
      stopVariationPlayback();
      const tp = ensureTransport();
      cursorRef.current = span.start;
      cursorVisibleRef.current = true;
      tp.playFile(span.start);
      splitStopAtRef.current = span.end;
      setIsPlaying(true);
    },
    [stopVariationPlayback, ensureTransport]
  );

  const playPiece = useCallback(
    (idx: number) => {
      const row = splitPlan.rows[idx];
      if (!row || !processedChannels) {
        return;
      }
      playSpan(row);
      selectPiece(idx);
      setSplitPlaying({ kind: "piece", idx });
    },
    [splitPlan.rows, processedChannels, playSpan, selectPiece]
  );

  /** Play file `idx` whole: its joined pieces with the pauses between them. */
  const playJoined = useCallback(
    (idx: number) => {
      const file = splitPlan.segments[idx];
      if (!file || !processedChannels) {
        return;
      }
      playSpan(file);
      setSplitActive((i) =>
        splitPlan.rows[i]?.piece === idx ? i : splitPlan.rows.findIndex((r) => r.piece === idx)
      );
      setSplitPlaying({ kind: "file", idx });
    },
    [splitPlan, processedChannels, playSpan]
  );

  const stopPiece = useCallback(() => {
    clearPiecePlayback();
    transportRef.current?.pause();
    setIsPlaying(false);
  }, [clearPiecePlayback]);

  /** What is selected (a piece, or a whole joined file) plays on its own. */
  const selectionPlaying = activeFile
    ? playingFileIdx === activeFile.idx
    : playingPieceIdx === splitActive;
  const togglePlaySelection = useCallback(() => {
    if (selectionPlaying) {
      stopPiece();
    } else if (activeFile) {
      playJoined(activeFile.idx);
    } else {
      playPiece(splitActive);
    }
  }, [selectionPlaying, activeFile, splitActive, stopPiece, playJoined, playPiece]);

  /** Click on the Split waveform: focus the piece there, then seek as usual. */
  const seekOnSplit = useCallback(
    (sample: number) => {
      const idx = splitPlan.rows.findIndex((s) => sample >= s.start && sample < s.end);
      if (idx >= 0) {
        selectPiece(idx);
      }
      seekToSample(sample);
    },
    [splitPlan.rows, seekToSample, selectPiece]
  );

  const splitOverlay = useMemo(() => {
    let cuts = splitPlan.cuts;
    const d = draggedCut;
    if (d && manualCuts.some((m) => m.id === d.id)) {
      // The dragged line is drawn where the pointer has it; an automatic cut it came from
      // shows as moved.
      cuts = cuts
        .filter((c) => c.id !== d.id)
        .map((c): SplitCut => (c.id === undefined && c.at === d.from ? { ...c, state: "moved" } : c));
      cuts = [...cuts, { at: d.at, pause: { start: d.at, end: d.at }, state: "manual" as const, id: d.id }];
      cuts.sort((a, b) => a.at - b.at);
    }
    return {
      segments: splitPlan.segments,
      cuts,
      active: (activeFile ? splitPlan.segments[activeFile.idx] : splitPlan.rows[splitActive]) ?? null,
      included: splitIncluded,
    };
  }, [splitPlan, draggedCut, manualCuts, splitActive, activeFile, splitIncluded]);

  // ----- Output: each page saves and downloads its own result -----
  const selectedTakes = useMemo(
    () => variations.filter((v) => v.selected),
    [variations]
  );
  /** The loop is baked when it is output, so it needs only the sound and its settings. */
  const outputReady = Boolean(processedChannels && (!onLoopPage || loopSpec));
  const outputStem = `${stemBase}${onLoopPage ? ".loop" : ".edit"}`;
  /** The Variations and Split pages output several files; the others one. */
  const multiOutputs = useMemo((): MultiOutput[] | null => {
    if (page === "variations") {
      return selectedTakes.map((v) => ({
        id: v.id,
        name: v.name,
        channels: v.channels,
        sampleRate: v.sampleRate,
        // Takes made before the edit changed no longer match its place in the source.
        start: takesBasis === processedChannels ? 0 : null,
      }));
    }
    if (page === "split") {
      const chs = processedChannels ?? [];
      // One file: the single output is splitJoined's, this list is not written.
      const fadedPieces = splitOneFile ? null : fadedOutputs;
      if (splitFade && !splitOneFile && !fadedPieces) {
        return [];
      }
      // Left-out pieces are not written; the rest keep the names the list shows.
      let n = 0;
      return splitPlan.segments.flatMap((seg, i) => {
        if (!splitIncluded[i]) {
          return [];
        }
        const faded = fadedPieces?.[n++];
        return [
          {
            id: `split:${seg.start}-${seg.end}`,
            name: splitStems[i],
            channels: faded ? faded.channels : chs.map((ch) => ch.subarray(seg.start, seg.end)),
            sampleRate,
            start: seg.start,
          },
        ];
      });
    }
    return null;
  }, [
    page,
    selectedTakes,
    takesBasis,
    processedChannels,
    splitPlan.segments,
    splitIncluded,
    splitStems,
    sampleRate,
    splitFade,
    splitOneFile,
    fadedOutputs,
  ]);
  const multiCount = multiOutputs?.length ?? 0;
  const splitFileCount = splitIncluded.filter(Boolean).length;
  /** The listed pieces that end up in the output, joined ones counted each. */
  const splitPieceCount = splitPlan.rows.filter((r) => splitIncluded[r.piece]).length;

  const handleFindSimilarEdited = useCallback(() => {
    if (!processedChannels) {
      return;
    }
    const wav = encodeWav(processedChannels, sampleRate, exportFormat);
    onFindSimilarFromAudio(
      new File([wav], `${baseName}.edit.wav`, { type: "audio/wav" })
    );
  }, [processedChannels, sampleRate, exportFormat, baseName, onFindSimilarFromAudio]);

  /** Where an output starting at `frame` of the edited sound comes from (ADR 0027). Its
   * place in the library file is known only when the session edits that file itself and
   * the edit plays forwards. */
  const outputSource = useCallback(
    (frame: number | null, loop: boolean): OutputSource => {
      const placed =
        frame !== null &&
        source.kind === "library" &&
        processedRegion !== null &&
        !(prevProcRef.current?.reversed ?? false);
      return {
        fileId: origin?.file_id ?? null,
        startS: placed ? (processedRegion[0] + frame) / sampleRate : null,
        loop,
      };
    },
    [source.kind, processedRegion, origin, sampleRate]
  );

  /** The Split page as one file: the included pieces joined with a marker at each piece; a left-out piece is cut out with the pause after it. */
  const splitJoined = useMemo(() => {
    if (!splitAsOneFile || !processedChannels) {
      return null;
    }
    // The backend laid the pieces out (backend/fx/split.py join_layout); here they are copied.
    const { spans, starts, cut } = splitResult.joined;
    if (splitFade && !fadedOutputs?.[0]) {
      return null;
    }
    const channels = fadedOutputs?.[0]
      ? fadedOutputs[0].channels
      : cut
        ? concatSpans(processedChannels, spans)
        : processedChannels;
    const names = splitStems.filter((_, i) => splitIncluded[i]);
    const markers: OutputMarker[] = starts.map((at, i) => ({ at, label: names[i] }));
    return { channels, markers, cut };
  }, [
    splitAsOneFile,
    processedChannels,
    splitResult.joined,
    splitIncluded,
    splitStems,
    splitFade,
    fadedOutputs,
  ]);

  /** This page's single-file output, rendered now (the debounced bake may lag the markers). */
  const currentOutput = useCallback(async (): Promise<{
    channels: Float32Array[];
    source: OutputSource;
    markers?: OutputMarker[];
  } | null> => {
    if (splitAsOneFile) {
      return (
        splitJoined && {
          channels: splitJoined.channels,
          // With a piece cut out, the file is no longer one stretch of the source.
          source: outputSource(splitJoined.cut ? null : 0, false),
          markers: splitJoined.markers,
        }
      );
    }
    if (onLoopPage) {
      const baked = await bakedLoopNow().catch((err: unknown) => {
        reportError(`Loop failed: ${err instanceof Error ? err.message : String(err)}`);
        return null;
      });
      return baked && { channels: baked.channels, source: outputSource(baked.start, true) };
    }
    return processedChannels && { channels: processedChannels, source: outputSource(0, false) };
  }, [
    splitAsOneFile,
    splitJoined,
    onLoopPage,
    bakedLoopNow,
    reportError,
    processedChannels,
    outputSource,
  ]);

  const downloadOutput = useCallback(
    async (filename: string): Promise<boolean> => {
      const out = await currentOutput();
      if (!formats || !resolvedExport || !out || out.channels.length === 0) {
        return false;
      }
      setStatusMsg(`Encoding ${filename}…`);
      setErrMsg(null);
      setDownloading(true);
      try {
        const blob = await encodeForDownload(
          formats,
          out.channels,
          sampleRate,
          resolvedExport,
          out.source,
          out.markers
        );
        downloadBlob(blob, filename);
        setStatusMsg(
          `Downloaded ${filename} (${(blob.size / 1024 / 1024).toFixed(2)} MB)`
        );
        return true;
      } catch (err) {
        reportError(
          `Download failed: ${err instanceof Error ? err.message : String(err)}`
        );
        return false;
      } finally {
        setDownloading(false);
      }
    },
    [formats, currentOutput, sampleRate, exportSpec, resolvedExport, reportError]
  );

  const saveOutputToLibrary = useCallback(
    async (name: string, overwrite: boolean): Promise<boolean> => {
      const out = await currentOutput();
      if (!formats || !resolvedExport || !saveFolder || !out || out.channels.length === 0) {
        return false;
      }
      const targetLabel = `${name}${extensionOf(formats, exportSpec)}`;
      setSavingToLibrary(true);
      setErrMsg(null);
      setStatusMsg(
        overwrite
          ? `Saving ${targetLabel} (replace existing) and indexing…`
          : `Saving ${targetLabel} to the library and indexing…`
      );
      try {
        const savedHit = await saveToLibraryFolder(
          uploadWav(out.channels, sampleRate, resolvedExport),
          {
            folder: saveFolder,
            name,
            overwrite,
            encode: specParams(formats, resolvedExport),
            source: sourceParams(out.source),
            markers: out.markers,
          }
        );
        onSavedToLibrary(savedHit);
        confirmSaved();
        setStatusMsg(
          `Saved & indexed in library: ${savedHit.filename} (${savedHit.duration_s.toFixed(
            2
          )}s)`
        );
        return true;
      } catch (err) {
        reportError(
          `Save failed: ${err instanceof Error ? err.message : String(err)}`
        );
        return false;
      } finally {
        setSavingToLibrary(false);
      }
    },
    [
      formats,
      saveFolder,
      currentOutput,
      sampleRate,
      exportSpec,
      resolvedExport,
      onSavedToLibrary,
      reportError,
      confirmSaved,
    ]
  );

  /** Takes saved by this dialog so far: a retry after a failure skips them. */
  const savedTakeIdsRef = useRef<Set<string>>(new Set());
  // Another folder or format is a different save: nothing is skipped.
  useEffect(() => {
    savedTakeIdsRef.current = new Set();
  }, [saveFolder, outputSpec]);
  const saveTakesToLibrary = useCallback(async (): Promise<boolean> => {
    if (!formats || !resolvedOutput || !saveFolder || !multiOutputs || multiOutputs.length === 0) {
      return false;
    }
    setSavingBatch(true);
    setErrMsg(null);
    let savedCount = 0;
    try {
      for (const v of multiOutputs) {
        if (savedTakeIdsRef.current.has(v.id)) {
          savedCount++;
          continue;
        }
        setStatusMsg(
          `Saving file ${savedCount + 1}/${multiOutputs.length} (${v.name}${extensionOf(
            formats,
            outputSpec
          )})…`
        );
        const savedHit = await saveToLibraryFolder(
          uploadWav(v.channels, v.sampleRate, resolvedOutput),
          {
            folder: saveFolder,
            name: v.name,
            overwrite: false,
            encode: specParams(formats, resolvedOutput),
            source: sourceParams(outputSource(v.start, false)),
          }
        );
        onSavedToLibrary(savedHit);
        savedTakeIdsRef.current.add(v.id);
        savedCount++;
      }
      confirmSaved();
      setStatusMsg(
        `Saved and indexed ${savedCount} file${savedCount === 1 ? "" : "s"}`
      );
      return true;
    } catch (err) {
      reportError(
        `Save failed after ${savedCount} files: ${
          err instanceof Error ? err.message : String(err)
        }`
      );
      return false;
    } finally {
      setSavingBatch(false);
    }
  }, [
    formats,
    saveFolder,
    multiOutputs,
    outputSpec,
    resolvedOutput,
    outputSource,
    onSavedToLibrary,
    reportError,
    confirmSaved,
  ]);

  /** Download every file, one by one or (zipName given) as one zip. */
  const downloadTakes = useCallback(async (zipFile: string | null): Promise<boolean> => {
    if (!formats || !resolvedOutput || !multiOutputs || multiOutputs.length === 0) {
      return false;
    }
    setSavingBatch(true);
    setErrMsg(null);
    let done = 0;
    const n = multiOutputs.length;
    try {
      const entries: { name: string; data: Blob }[] = [];
      for (const v of multiOutputs) {
        setStatusMsg(`${zipFile ? "Encoding" : "Downloading"} file ${done + 1}/${n}…`);
        const blob = await encodeForDownload(
          formats,
          v.channels,
          v.sampleRate,
          resolvedOutput,
          outputSource(v.start, false)
        );
        const name = `${v.name}${extensionOf(formats, outputSpec)}`;
        if (zipFile) {
          entries.push({ name, data: blob });
        } else {
          downloadBlob(blob, name);
        }
        done++;
      }
      if (zipFile) {
        setStatusMsg(`Zipping ${n} files…`);
        const zip = await buildZip(entries);
        downloadBlob(zip, zipFile);
        setStatusMsg(
          `Downloaded ${zipFile}: ${n} file${n === 1 ? "" : "s"} (${describeSpec(
            formats,
            resolvedOutput
          )}, ${(zip.size / 1024 / 1024).toFixed(2)} MB)`
        );
        return true;
      }
      setStatusMsg(
        `Downloaded ${done} file${done === 1 ? "" : "s"} (${describeSpec(formats, resolvedOutput)})`
      );
      return true;
    } catch (err) {
      reportError(
        `Download failed after ${done} files: ${
          err instanceof Error ? err.message : String(err)
        }`
      );
      return false;
    } finally {
      setSavingBatch(false);
    }
  }, [formats, multiOutputs, outputSpec, resolvedOutput, outputSource, reportError]);

  const openOutputDialog = useCallback(
    (mode: "save" | "download") => {
      if (!formats) {
        setPendingDlg(mode);
        loadFormats();
        return;
      }
      if (mode === "save" && !canSaveToLibrary) {
        return;
      }
      // Every dialog starts from the last format actually exported: what was clicked in a
      // dialog that was then cancelled is forgotten.
      const start = normalizeSpec(formats, loadOutputSpec());
      if (multiOutputs) {
        if (multiOutputs.length === 0) {
          return;
        }
        const stem = `${stemBase}${page === "split" ? "_pieces" : "_takes"}`;
        setZipName(`${stem}.zip`);
        const ext = splitAsOneFile ? normalizeSpec(formats, { ...start, format: "wav" }) : start;
        setSaveName(`${stem}${extensionOf(formats, ext)}`);
      } else {
        if (!outputReady) {
          return;
        }
        setSaveName(`${outputStem}${extensionOf(formats, start)}`);
      }
      setOutputSpecState(start);
      setSplitWavSpec({});
      setSaveOverwrite(false);
      setErrMsg(null);
      savedTakeIdsRef.current = new Set();
      saveOpener.remember();
      setSaveDlg(mode);
    },
    [
      formats,
      loadFormats,
      canSaveToLibrary,
      page,
      multiOutputs,
      stemBase,
      outputReady,
      outputStem,
      splitAsOneFile,
    ]
  );
  useEffect(() => {
    if (pendingDlg && formats) {
      setPendingDlg(null);
      openOutputDialog(pendingDlg);
    }
  }, [pendingDlg, formats, openOutputDialog]);

  const confirmOutput = useCallback(async (mode: "save" | "download") => {
    if (!formats) {
      return;
    }
    let ok = false;
    if (multiOutputs && !splitAsOneFile) {
      if (mode === "save") {
        ok = await saveTakesToLibrary();
      } else if (zipMulti) {
        const zipStem = zipName.trim().replace(/\.zip$/i, "").trim();
        if (!zipStem) {
          return;
        }
        ok = await downloadTakes(`${zipStem}.zip`);
      } else {
        ok = await downloadTakes(null);
      }
    } else {
      const stem = stripExtension(formats, saveName.trim());
      if (!stem) {
        return;
      }
      ok =
        mode === "save"
          ? await saveOutputToLibrary(stem, saveOverwrite)
          : await downloadOutput(`${stem}${extensionOf(formats, exportSpec)}`);
    }
    if (ok) {
      storeOutputSpec(outputSpec);
      setSaveDlg(null);
    }
  }, [
    formats,
    outputSpec,
    multiOutputs,
    splitAsOneFile,
    zipMulti,
    zipName,
    saveName,
    saveOverwrite,
    exportSpec,
    saveTakesToLibrary,
    downloadTakes,
    saveOutputToLibrary,
    downloadOutput,
  ]);

  const confirmSave = useCallback(async () => {
    const mode = saveDlg;
    if (!mode || outputBusy || outputWaiting || !formats || confirmingRef.current) {
      return;
    }
    // Pressing Enter in the field: keep focus in the dialog once it locks.
    saveConfirmRef.current?.focus();
    // Locked from the first moment: preparing the output can take a while (a loop not yet
    // baked), and a second Enter or an Escape must not act meanwhile (D4).
    confirmingRef.current = true;
    setPreparingOutput(true);
    try {
      await confirmOutput(mode);
    } finally {
      confirmingRef.current = false;
      setPreparingOutput(false);
    }
  }, [saveDlg, outputBusy, outputWaiting, formats, confirmOutput]);

  // ----- Variations -----
  const playVariationOnce = useCallback(
    (v: GeneratedVariation, idx: number) => {
      if (!activeRef.current || pageRef.current !== "variations") {
        return;
      }
      // Pause main transport if it was playing, without touching main playhead
      if (transportRef.current?.playing) {
        transportRef.current.pause();
        setIsPlaying(false);
      }
      const prev = varSourceRef.current;
      varSourceRef.current = null;
      if (prev) {
        try {
          prev.source.onended = null;
          prev.source.stop();
          prev.source.disconnect();
        } catch {
          // ignore
        }
      }

      const tp = ensureTransport();
      const ctx = editorAudioContext();
      if (ctx.state === "suspended") {
        void ctx.resume();
      }
      const buf = tp.makeBuffer(v.channels, v.sampleRate);
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(tp.analyser);

      setActiveVarIdx(idx);
      setPlayingVarIdx(idx);
      setVarPlayRatio(0);
      varSourceRef.current = {
        source: src,
        startedAt: ctx.currentTime,
        durationS: Math.max(0.01, buf.duration),
      };

      src.onended = () => {
        if (varSourceRef.current?.source === src) {
          varSourceRef.current = null;
          setPlayingVarIdx(null);
          setVarPlayRatio(null);
        }
      };
      src.start(0);
    },
    [ensureTransport]
  );

  const auditionVariation = useCallback(
    (v: GeneratedVariation, idx: number) => {
      playVariationOnce(v, idx);
      setStatusMsg(
        `Auditioning ${v.name} (${v.semitones >= 0 ? "+" : ""}${Math.round(
          v.semitones * 100
        )} cents · ${v.durationS.toFixed(2)}s)`
      );
    },
    [playVariationOnce]
  );

  const handleGenerateVariations = useCallback(() => {
    const session = fxRef.current;
    const chain = processedChainRef.current;
    const basis = processedChannels;
    if (!session || !chain || !basis || basis.length === 0 || !varSpec || generating !== null) {
      return;
    }
    const signal = renderJobs.current.controller.signal;
    setGenerating("all");
    session
      .variations({ chain, spec: varSpec, baseName }, signal)
      .then(({ takes }) => {
        const batch = takes.map((t) => ({ ...t, id: `${t.seed}-${t.index}`, selected: true }));
        setVariations(batch);
        // The edit these takes were made from: when it changes, they are marked stale.
        setTakesBasis(basis);
        if (batch.length > 0) {
          if (activeRef.current && pageRef.current === "variations") {
            auditionVariation(batch[0], 0);
          }
          // On a short window the page scrolls: bring the new takes into view.
          window.requestAnimationFrame(() =>
            takesGridRef.current?.scrollIntoView({ block: "nearest" })
          );
        }
        setStatusMsg(`Generated ${batch.length} takes`);
      })
      .catch((err: unknown) => {
        if (!signal.aborted) {
          reportError(`Takes failed: ${err instanceof Error ? err.message : String(err)}`);
        }
      })
      .finally(() => setGenerating(null));
  }, [processedChannels, varSpec, generating, baseName, auditionVariation, reportError]);

  const handleRerollSingleVariation = useCallback(
    (idx: number) => {
      const session = fxRef.current;
      const chain = processedChainRef.current;
      if (!session || !chain || !varSpec || generating !== null) {
        return;
      }
      const signal = renderJobs.current.controller.signal;
      setGenerating(idx);
      // The same index of a batch of the same size under a new seed: one of that batch's pitch
      // slots, picked by the new seed.
      session
        .variations(
          { chain, spec: { ...varSpec, count: variations.length }, indices: [idx], baseName },
          signal
        )
        .then(({ takes }) => {
          const fresh = takes[0];
          if (!fresh) {
            return;
          }
          const take = { ...fresh, id: `${fresh.seed}-${fresh.index}`, selected: true };
          setVariations((prev) =>
            prev.map((item, i) => (i === idx ? { ...take, selected: item.selected } : item))
          );
          if (activeRef.current && pageRef.current === "variations") {
            auditionVariation(take, idx);
          }
        })
        .catch((err: unknown) => {
          if (!signal.aborted) {
            reportError(`Re-roll failed: ${err instanceof Error ? err.message : String(err)}`);
          }
        })
        .finally(() => setGenerating(null));
    },
    [varSpec, generating, variations.length, baseName, auditionVariation, reportError]
  );

  const toggleTakeSelected = useCallback((idx: number) => {
    setVariations((prev) =>
      prev.map((item, i) =>
        i === idx ? { ...item, selected: !item.selected } : item
      )
    );
  }, []);

  // ----- Edit: a loop or take becomes the file being edited -----
  const replaceSourceWith = useCallback(
    (name: string, channels: Float32Array[] | null, sr: number) => {
      if (!channels || channels.length === 0) {
        return;
      }
      stopVariationPlayback();
      transportRef.current?.stop();
      setIsPlaying(false);
      onReplaceSource({
        kind: "derived",
        name,
        channels: [...channels],
        sampleRate: sr,
        origin,
        // Its per-format values hold only at the rate they were worked out for.
        storedAs: storedAs?.sample_rate === sr ? storedAs : null,
      });
    },
    [origin, storedAs, onReplaceSource, stopVariationPlayback]
  );

  // ----- Status for the app: tab label and the guards around replacing work -----
  const procLen = processedChannels?.[0]?.length ?? 0;
  const loopTouched =
    loopSet.start !== 0 ||
    (procLen > 0 && loopSet.end !== procLen) ||
    (loopSpec !== null &&
      loopDefaults !== null &&
      (loopSpec.fade_ms !== loopDefaults.fade_ms ||
        loopSpec.placement !== loopDefaults.placement));
  const chainActive =
    doc.modules.some((m) => m.enabled) || Math.abs(doc.outputGainDb) > 0.01 || doc.mono !== "off";
  const dirty =
    source.kind === "derived" ||
    editedDoc !== EMPTY_CHAIN ||
    loopTouched ||
    variations.length > 0 ||
    // Split work done by hand: joins, cuts, pieces left out and names.
    joinedCuts.size > 0 ||
    movedCuts.size > 0 ||
    manualCuts.length > 0 ||
    leftOutAt.size > 0 ||
    pieceNames.size > 0;
  /** Save to Library only has something to write once the sound differs from its source; the split and loop pages always produce new output. */
  const saveHasEdits = dirty || page === "split" || page === "loop";
  const onStatusRef = useRef(onStatus);
  onStatusRef.current = onStatus;
  // A layout effect: the app knows about the edit before the next key or click is handled,
  // so an immediate Edit in Studio still treats it as work to keep (T4).
  const soundPlaying = isPlaying || playingVarIdx !== null || splitPlaying !== null;
  useLayoutEffect(() => {
    onStatusRef.current({ name: sourceName, dirty, playing: soundPlaying });
  }, [sourceName, dirty, soundPlaying]);

  // Keyboard shortcuts inside StudioView. Attached in a layout effect: a key pressed right
  // after a render (e.g. as soon as the audio is in) meets the handler of that render.
  useLayoutEffect(() => {
    if (!active) {
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (saveDlg && e.key === "Tab" && saveDlgRef.current) {
        trapTab(e, saveDlgRef.current);
        return;
      }
      const inputType =
        tag === "input" ? (target as HTMLInputElement).type : "";
      const nonTextInput = ["range", "checkbox", "radio"].includes(
        inputType
      );
      const isSaveChord =
        (e.ctrlKey || e.metaKey) &&
        !e.shiftKey &&
        !e.altKey &&
        e.key.toLowerCase() === "s";
      const runSave = () => {
        if (saveDlg || !processedChannels || e.repeat) {
          return;
        }
        openOutputDialog(canSaveToLibrary && saveHasEdits ? "save" : "download");
      };
      if (
        (tag === "input" && !nonTextInput) ||
        tag === "textarea" ||
        tag === "select" ||
        target?.isContentEditable
      ) {
        if (isSaveChord) {
          e.preventDefault(); // block the browser's "Save page" dialog
          runSave();
        }
        if (e.key === "Escape") {
          target?.blur();
        }
        return;
      }
      // Custom toggles (<label role="checkbox"> etc.) blur on Escape like
      // native ones, so the first Escape never leaves the page from them.
      const toggleControl =
        nonTextInput ||
        Boolean(
          target?.closest("[role='checkbox'], [role='switch'], [role='radio']")
        );
      if (toggleControl && e.key === "Escape" && !saveDlg) {
        target?.blur();
        return;
      }

      if (saveDlg) {
        if (isSaveChord) {
          e.preventDefault();
        }
        if (e.key === "Escape") {
          e.preventDefault();
          if (!outputBusy) {
            setSaveDlg(null);
          }
        }
        return;
      }

      if (e.key === "Escape") {
        // Back from Loop or Variations to the edit page; nothing above the edit page.
        if (page !== "edit") {
          e.preventDefault();
          goToPage("edit");
        }
        return;
      }

      if (isSaveChord) {
        e.preventDefault(); // block the browser's "Save page" dialog
      }
      if (!processedChannels) {
        return;
      }

      // Undo / redo the chain (text fields keep their own: they returned above).
      const mod = (e.ctrlKey || e.metaKey) && !e.altKey;
      const k = e.key.toLowerCase();
      if (mod && page === "edit" && (k === "z" || k === "y")) {
        e.preventDefault();
        if (k === "y" || e.shiftKey) {
          redoChain();
        } else {
          undoChain();
        }
        return;
      }
      if ((e.ctrlKey || e.metaKey || e.altKey) && !isSaveChord) {
        return;
      }
      if (
        e.repeat &&
        e.code !== "ArrowLeft" &&
        e.code !== "ArrowRight"
      ) {
        if (isSaveChord) {
          e.preventDefault(); // still block the browser's "Save page" dialog
        }
        return;
      }

      // The save chord is matched on the typed key (layout-independent), so it
      // can't be dispatched through the e.code switch below.
      if (isSaveChord) {
        runSave();
        return;
      }

      const stepSamples = Math.max(
        1,
        Math.round((e.shiftKey ? 10 : 1) * 0.001 * sampleRate)
      );

      const onControl = Boolean(
        target?.closest(
          "button, a, [role='button'], [role='option'], [role='menuitem'], [role='switch'], [role='checkbox'], [role='tab']"
        )
      );

      // Keep native keys native on focused sliders / checkboxes.
      if (
        inputType === "range" &&
        [
          "ArrowLeft",
          "ArrowRight",
          "ArrowUp",
          "ArrowDown",
          "Home",
          "End",
          "PageUp",
          "PageDown",
        ].includes(e.code)
      ) {
        return;
      }
      if (
        (inputType === "checkbox" || inputType === "radio") &&
        (e.code === "Space" || e.code === "Enter")
      ) {
        return;
      }

      // Markers exist only in Trim & Gain (crop handles) and on the loop page;
      // on the Split page the arrows step through the pieces.
      const hasMarkers = showCrop || onLoopPage || onSplitPage;
      if (
        !hasMarkers &&
        ["BracketLeft", "BracketRight", "ArrowLeft", "ArrowRight"].includes(e.code)
      ) {
        return;
      }

      switch (e.code) {
        case "Space":
          if (onControl) {
            return;
          }
          e.preventDefault();
          togglePlay();
          break;
        case "Home":
          e.preventDefault();
          restartLoop();
          break;
        case "KeyF":
          if (onLoopPage) {
            e.preventDefault();
            runLoopSearch();
          }
          break;
        case "KeyS":
          if (onLoopPage) {
            e.preventDefault();
            auditionSeam();
          }
          break;
        case "KeyG":
          if (page === "variations") {
            e.preventDefault();
            handleGenerateVariations();
          }
          break;
        case "KeyP":
          if (onSplitPage && !e.repeat) {
            e.preventDefault();
            togglePlaySelection();
          }
          break;
        case "KeyJ":
          if (onSplitPage && !e.repeat) {
            e.preventDefault();
            // A whole file joins with the piece after it; that edge's piece is then selected, so
            // J again takes the join back.
            const edge = activeFile ? activeFile.last : splitActive;
            if (activeFile && edge < pieceCount - 1) {
              selectPiece(edge);
            }
            toggleJoin(edge);
          }
          break;
        case "BracketLeft":
          if (onSplitPage) {
            return;
          }
          e.preventDefault();
          setActiveMarker("start");
          setStatusMsg(
            showCrop
              ? "Active handle: Crop IN — use ←/→ to nudge"
              : "Active marker: Loop Start (S) — use ←/→ to nudge"
          );
          break;
        case "BracketRight":
          if (onSplitPage) {
            return;
          }
          e.preventDefault();
          setActiveMarker("end");
          setStatusMsg(
            showCrop
              ? "Active handle: Crop OUT — use ←/→ to nudge"
              : "Active marker: Loop End (E) — use ←/→ to nudge"
          );
          break;
        case "ArrowLeft":
        case "ArrowRight": {
          e.preventDefault();
          if (onSplitPage) {
            const step = e.code === "ArrowRight" ? 1 : -1;
            // From a whole file the arrows go on from its edge.
            const from = activeFile ? (step > 0 ? activeFile.last : activeFile.first) : splitActive;
            const next = Math.max(0, Math.min(pieceCount - 1, from + step));
            if (next !== splitActive || activeFile) {
              if (splitPlaying !== null) {
                playPiece(next);
              } else {
                selectPiece(next);
              }
            }
            break;
          }
          const delta = (e.code === "ArrowRight" ? 1 : -1) * stepSamples;
          const m = markersRef.current;
          if (showCrop) {
            const next =
              activeMarker === "start"
                ? updateCropPoints(m.cropIn + delta, m.cropOut)
                : updateCropPoints(m.cropIn, m.cropOut + delta);
            if (next) {
              [m.cropIn, m.cropOut] = next;
            }
          } else {
            const next =
              activeMarker === "start"
                ? updateLoopPoints(m.loopStart + delta, m.loopEnd, false, false)
                : updateLoopPoints(m.loopStart, m.loopEnd + delta, false, false);
            if (next) {
              [m.loopStart, m.loopEnd] = next;
            }
          }
          break;
        }
        case "KeyB":
          // The chain's switch, where it shows: the Edit tab with a module in the chain.
          if (page === "edit" && panelTab === "edit" && canBypassChain) {
            e.preventDefault();
            toggleChainBypass();
          }
          break;
        case "KeyD":
          if (deltaSupported) {
            e.preventDefault();
            toggleDelta();
          }
          break;
        case "KeyC":
          e.preventDefault();
          goToPage("edit");
          setPanelTab((t) => (t === "edit" ? "create" : "edit"));
          break;
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    active,
    processedChannels,
    sampleRate,
    togglePlay,
    restartLoop,
    runLoopSearch,
    auditionSeam,
    handleGenerateVariations,
    page,
    showCrop,
    onLoopPage,
    onSplitPage,
    pieceCount,
    splitActive,
    activeFile,
    selectPiece,
    togglePlaySelection,
    splitPlaying,
    playPiece,
    stopPiece,
    toggleJoin,
    goToPage,
    activeMarker,
    updateCropPoints,
    updateLoopPoints,
    canSaveToLibrary,
    openOutputDialog,
    saveDlg,
    outputBusy,
    panelTab,
    canBypassChain,
    toggleChainBypass,
    deltaSupported,
    toggleDelta,
  ]);

  const totalSamples = procLen;
  // What loops: an Internal loop is a fade shorter than its region (backend/fx/loop.py).
  const loopDurationS = Math.max(
    0,
    (loopView ? loopView.res.length : loopEnd - loopStart) / sampleRate
  );
  const totalDurationS = Math.max(0, totalSamples / sampleRate);

  const cropMarkers = useMemo(() => {
    if (!trimViewChannels) {
      return null;
    }
    return {
      start: cropStartSamples,
      end: cropEndSamples,
      fade: 0,
      fadeAtHead: false,
      startLabel: "IN",
      endLabel: "OUT",
      // Fade curves are drawn for a selected Fades module, on its own output.
      fadeInSamples: viewFades
        ? Math.round((Number(viewFades.params.fade_in_ms ?? 0) / 1000) * sampleRate)
        : 0,
      fadeOutSamples: viewFades
        ? Math.round((Number(viewFades.params.fade_out_ms ?? 0) / 1000) * sampleRate)
        : 0,
      curve: (viewFades?.params.curve as FadeCurve | undefined) ?? "cosine",
      silenceOutside: true,
      fadesApplied: true,
    };
  }, [
    viewFades,
    trimViewChannels,
    sampleRate,
    cropStartSamples,
    cropEndSamples,
  ]);

  const loopRegionMarkers = useMemo((): LoopMarkers | null => {
    if (!processedChannels || !onLoopPage) {
      return null;
    }
    const res = loopView?.res;
    // With the baked loop at hand its crossfade is drawn exactly, from its own frames.
    const played = res && loopBaked?.res === res ? res.channels : null;
    const exact =
      res && played
        ? played.map((ch) =>
            res.fadeAtHead ? ch.subarray(0, res.fade) : ch.subarray(ch.length - res.fade)
          )
        : null;
    const crossfade = res
      ? exact
        ? { ...res.crossfade, block: 1, mins: exact, maxs: exact }
        : res.crossfade
      : null;
    return {
      start: loopStart,
      end: loopEnd,
      fade: res?.fade ?? 0,
      fadeAtHead: res?.fadeAtHead ?? false,
      startLabel: "S",
      endLabel: "E",
      mode: res?.mode,
      crossfade,
    };
  }, [processedChannels, onLoopPage, loopStart, loopEnd, loopView, loopBaked]);

  /** Whether Pre-roll and Post-roll have room for the crossfade (unknown until the backend
   * answers: neither). */
  const placementRoom = loopView?.res.fits ?? { pre: false, post: false };
  const resolvedMode = loopView?.res.mode;
  const seamScore = loopView?.res.metrics.seamScore ?? null;
  /** How the level holds through the crossfade; null without one. */
  const seamLevel = loopView && loopView.res.fade > 0 ? loopView.res.metrics : null;

  const resolvedModeLabel =
    resolvedMode === "pre"
      ? "Pre-roll (before S)"
      : resolvedMode === "post"
      ? "Post-roll (after E)"
      : "Loop head (internal)";

  /** What the edit page changes, one line each, for the output dialog. */
  const editIncluded = useMemo(
    () =>
      summarizeChain(
        editedDoc,
        moduleDefs ?? [],
        doc.trim.startMs > 0 || doc.trim.endMs > 0
          ? `Trim ${(cropStartSamples / sampleRate).toFixed(2)}–${(
              cropEndSamples / sampleRate
            ).toFixed(2)} s`
          : null
      ),
    [editedDoc, moduleDefs, cropStartSamples, cropEndSamples, sampleRate]
  );

  const fromEdit = editIncluded.length > 0 ? "Edits from the edit page" : "The sound as loaded";
  const dialogIncluded =
    page === "edit"
      ? editIncluded.length > 0
        ? editIncluded
        : ["The sound as loaded, no edits"]
      : page === "loop"
      ? [
          fromEdit,
          loopSpec && fadeMs > 0
            ? `${Math.round(fadeMs)} ms crossfade baked in`
            : "No crossfade",
        ]
      : page === "split"
      ? [
          fromEdit,
          `${splitPieceCount} piece${splitPieceCount === 1 ? "" : "s"}${
            splitPieceCount > splitFileCount ? ` joined into ${splitFileCount}` : ""
          }, split at pauses of ${
            splitSpec?.min_pause_ms ?? ""
          } ms or more below ${splitSpec?.threshold_db ?? ""} dB`,
        ]
      : [
          fromEdit,
          `${selectedTakes.length} selected take${selectedTakes.length === 1 ? "" : "s"}`,
        ];

  const pageTitle = page === "loop" ? "Loop" : page === "split" ? "Split" : "Variations";
  const sheetSubtitle = `From ${sourceName}${
    editIncluded.length > 0 ? ", as edited" : ""
  } · ${totalDurationS.toFixed(2)} s`;

  /** Save and Download for a page; the edit page's stay as they were while a sheet covers it. */
  const renderOutputButtons = (forPage: StudioPage) => {
    const live = forPage === page;
    const ready =
      forPage === "variations" || forPage === "split"
        ? multiCount > 0
        : Boolean(processedChannels && (forPage !== "loop" || loopSpec));
    return (
      <>
        {canSaveToLibrary && (
          <button
            type="button"
            disabled={!ready || outputBusy || !saveHasEdits}
            onClick={() => openOutputDialog("save")}
            className={`ds-btn ds-btn-secondary${live && justSaved ? " sfx-just-saved" : ""}`}
            title={
              saveHasEdits
                ? "Save into a library folder and index it immediately (Ctrl+S)"
                : "Nothing to save yet: edit the sound first (Download still works)"
            }
          >
            {live && justSaved && !(savingToLibrary || savingBatch) ? (
              <>
                <Check size={14} />
                Saved to Library
              </>
            ) : (
              <>
                <Save size={14} />
                {live && (savingToLibrary || savingBatch) ? "Saving…" : "Save to Library"}
              </>
            )}
          </button>
        )}
        <button
          type="button"
          disabled={!ready || outputBusy}
          onClick={() => openOutputDialog("download")}
          className="ds-btn ds-btn-primary"
          title="Download this page's output, choosing name and format"
        >
          <Download size={14} />
          {forPage === "variations" || (forPage === "split" && !splitOneFile)
            ? `Download ${multiCount} file${multiCount === 1 ? "" : "s"}`
            : "Download"}
        </button>
      </>
    );
  };

  const editHeader = (
    <header className="sfx-editor-header" ref={editHeaderRef}>
      <div className="sfx-editor-toolbar">
        <div className="sfx-editor-toolbar-group sfx-editor-toolbar-main">
          <div className="sfx-editor-file-meta">
            <span className="sfx-editor-filename" title={libHit?.path || sourceName}>
              {sourceName}
            </span>
            <span className="sfx-editor-filespecs ds-tnum">
              {totalSamples > 0
                ? `${processedChannels?.length ?? 1}ch · ${(sampleRate / 1000).toFixed(
                    1
                  )} kHz · ${totalDurationS.toFixed(2)}s`
                : decodeError
                ? "Load failed"
                : "Loading…"}
            </span>
          </div>
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="ds-btn ds-btn-ghost"
            title="Open an audio file from your computer"
          >
            <Upload size={14} />
            Open file
          </button>
          <button
            type="button"
            disabled={!processedChannels}
            onClick={handleFindSimilarEdited}
            className="ds-btn ds-btn-ghost"
            title="Search the library for sounds like your edited audio"
          >
            <Sparkles size={14} />
            Find similar
          </button>
          {libHit && isLocal && (
            <button
              type="button"
              onClick={() => revealInExplorer(libHit.file_id).catch(() => {})}
              className="ds-btn ds-btn-ghost"
              title="Show the source file in Explorer"
            >
              <FolderOpen size={14} />
              Show in Explorer
            </button>
          )}
        </div>

        <div className="sfx-editor-toolbar-group">
          {renderOutputButtons("edit")}
        </div>
      </div>
    </header>
    );

  const sheetHeader = (
    <header className="sfx-editor-header">
      <div className="sfx-editor-toolbar">
        <div className="sfx-editor-toolbar-group sfx-sheet-head-left">
          <button
            type="button"
            onClick={() => goToPage("edit")}
            className="ds-btn ds-btn-secondary"
            aria-label="Back"
            title="Back; your settings here are kept (Esc)"
          >
            <ArrowLeft size={14} />
            Back
            <kbd className="sfx-kbd">Esc</kbd>
          </button>
          <div className="sfx-divider-v" />
          <div className="sfx-editor-file-meta sfx-sheet-meta">
            <span className="sfx-editor-filename">{pageTitle}</span>
            <span className="sfx-editor-filespecs sfx-sheet-subtitle ds-tnum" title={sheetSubtitle}>
              {sheetSubtitle}
            </span>
          </div>
        </div>
        <div className="sfx-editor-toolbar-group">
          {onLoopPage && (
            <>
              <button
                type="button"
                disabled={!processedChannels}
                onClick={() =>
                  void bakedLoopNow().then(
                    (baked) => replaceSourceWith(`${baseName}.loop`, baked?.channels ?? null, sampleRate),
                    (err: unknown) =>
                      reportError(`Loop failed: ${err instanceof Error ? err.message : String(err)}`)
                  )
                }
                className="ds-btn ds-btn-ghost"
                aria-label="Edit loop"
                title="The loop becomes the file you edit. Your current edits, loop settings and takes are cleared. You can undo for a few seconds."
              >
                <Sliders size={14} />
                Edit
              </button>
              <div className="sfx-divider-v" />
            </>
          )}
          {renderOutputButtons(page)}
        </div>
      </div>
    </header>
    );

  /** The waveform stage of the edit page or the Loop sheet; only the page in front is live. */
  const renderStage = (stagePage: "edit" | "loop" | "split") => {
    const live = stagePage === page;
    const crop = stagePage === "edit";
    const loopStage = stagePage === "loop";
    const splitStage = stagePage === "split";
    const activeRow = splitStage ? splitPlan.rows[splitActive] : undefined;
    const activePiece =
      activeRow && activeFile
        ? { ...splitPlan.segments[activeFile.idx], piece: activeFile.idx }
        : activeRow;
    const playLabel = `${selectionPlaying ? "Stop" : "Play"} ${activeFile ? "joined" : "piece"}`;
    return (
      <>
        {/* Main Waveform Stage */}
        <div className="sfx-editor-stage">
          {/* Header strip: marker readouts + zoom, off the canvas */}
          <div className="sfx-editor-stage-bar">
            {crop ? (
              <div className="sfx-editor-stage-hud-left">
                <TimeField
                  label="IN"
                  ariaLabel="Trim start"
                  tone="start"
                  seconds={cropStartSamples / sampleRate}
                  onCommit={(sec) =>
                    updateCropPoints(
                      Math.min(sec * sampleRate, cropEndSamples - 4),
                      cropEndSamples,
                      false
                    )
                  }
                />
                <TimeField
                  label="OUT"
                  ariaLabel="Trim end"
                  tone="end"
                  seconds={cropEndSamples / sampleRate}
                  onCommit={(sec) =>
                    updateCropPoints(
                      cropStartSamples,
                      Math.max(sec * sampleRate, cropStartSamples + 4),
                      false
                    )
                  }
                />
                {cropEndSamples - cropStartSamples < rawTotalSamples && (
                  <span className="sfx-hud-pill">
                    Length <b>{totalDurationS.toFixed(3)}s</b> of{" "}
                    <b>{(rawTotalSamples / sampleRate).toFixed(3)}s</b>
                  </span>
                )}
                <button
                  type="button"
                  disabled={!sourceChannels}
                  onClick={handleAutoTrimSilence}
                  className="sfx-hud-btn"
                  title="Trim leading and trailing silence below -50 dBFS"
                >
                  <Wand2 size={12} />
                  Trim silence
                </button>
                {matchTrim &&
                  (doc.trim.startMs !== matchTrim.startMs || doc.trim.endMs !== matchTrim.endMs) && (
                    <button
                      type="button"
                      onClick={trimToMatch}
                      className="sfx-hud-btn"
                      title="Trim to the part of the file the search matched"
                    >
                      Trim to match
                    </button>
                  )}
                {cropEndSamples - cropStartSamples < rawTotalSamples && (
                  <button
                    type="button"
                    onClick={() =>
                      dispatchChain({ kind: "trim", startMs: 0, endMs: 0 })
                    }
                    className="sfx-hud-btn"
                    title="Use the whole file again"
                  >
                    Full length
                  </button>
                )}
              </div>
            ) : splitStage ? (
              <div className="sfx-editor-stage-hud-left">
                <span className="sfx-hud-pill">
                  Pieces <b>{splitPlan.rows.length}</b>
                </span>
                {activePiece && (
                  <span className="sfx-hud-pill sfx-hud-pill-piece">
                    <span className="sfx-hud-pill-name" title={splitStems[activePiece.piece]}>
                      {splitStems[activePiece.piece]}
                    </span>{" "}
                    <b>{formatDuration(activePiece.start, sampleRate)}</b> ·{" "}
                    <b>{((activePiece.end - activePiece.start) / sampleRate).toFixed(2)} s</b>
                  </span>
                )}
              </div>
            ) : (
              loopStage && (
                <div className="sfx-editor-stage-hud-left">
                  <span className="sfx-hud-pill start">
                    <span className="dot" />S <b>{(loopStart / sampleRate).toFixed(3)}s</b>
                  </span>
                  <span className="sfx-hud-pill end">
                    <span className="dot" />E <b>{(loopEnd / sampleRate).toFixed(3)}s</b>
                  </span>
                  <span className="sfx-hud-pill">
                    Length <b>{loopDurationS.toFixed(3)}s</b>
                  </span>
                  {fadeMs > 0 && resolvedMode && (
                    <span className="sfx-hud-pill fade">
                      Crossfade <b>{Math.round(fadeMs)} ms</b> · {resolvedModeLabel}
                    </span>
                  )}
                </div>
              )
            )}

            <div className="sfx-editor-stage-hud-right">
              {crop && (
                <span className="sfx-hud-pill sfx-view-pill" role="group" aria-label="Waveform shows">
                  {viewedModule && (
                    <span
                      className={`sfx-view-module-name ${showFinal ? "" : "active"}`}
                      title={viewedModule.enabled ? undefined : "Bypassed: its output is its input"}
                    >
                      {viewedLabel}
                      {viewedModule.enabled ? "" : " (bypassed)"}
                    </span>
                  )}
                  <span className="ds-segmented">
                    <button
                      type="button"
                      disabled={!viewedModule}
                      aria-pressed={Boolean(viewedModule) && !showFinal && !deltaActive}
                      className={`ds-segmented-item ${
                        viewedModule && !showFinal && !deltaActive ? "active" : ""
                      }`}
                      title="The selected module's output, its input faintly behind it"
                      onClick={() => setViewPref("output")}
                    >
                      Output
                    </button>
                    <button
                      type="button"
                      disabled={!deltaSupported}
                      aria-pressed={deltaActive}
                      className={`ds-segmented-item ${deltaActive ? "active" : ""}`}
                      title={
                        deltaSupported
                          ? "Delta: hear and see only what this module changes (its input minus its output), at its raw level (D)"
                          : viewedModule
                          ? "This module has no delta"
                          : "Select a module to hear its delta"
                      }
                      onClick={() => setViewPref("delta")}
                    >
                      Delta
                    </button>
                  </span>
                  <span className="sfx-view-sep" aria-hidden="true" />
                  <span className="ds-segmented">
                    <button
                      type="button"
                      aria-pressed={!viewedModule || showFinal}
                      className={`ds-segmented-item ${!viewedModule || showFinal ? "active" : ""}`}
                      title="The final output, after every module"
                      onClick={() => viewedModule && setViewPref("final")}
                    >
                      Final output
                    </button>
                  </span>
                </span>
              )}
              <button
                type="button"
                onClick={() => waveRef.current?.zoomByFactor(0.6)}
                className="sfx-hud-btn"
                title="Zoom in (scroll up)"
              >
                <ZoomIn size={13} />
              </button>
              <button
                type="button"
                onClick={() => waveRef.current?.zoomByFactor(1.6)}
                className="sfx-hud-btn"
                title="Zoom out (scroll down)"
              >
                <ZoomOut size={13} />
              </button>
              {loopStage && (
                <>
                  <button
                    type="button"
                    onClick={() => waveRef.current?.zoomToLoop()}
                    className="sfx-hud-btn"
                    title="Zoom to active loop region"
                  >
                    Loop
                  </button>
                  <button
                    type="button"
                    onClick={() => waveRef.current?.zoomToSeam()}
                    className="sfx-hud-btn"
                    title="Zoom into the crossfade seam"
                  >
                    Seam
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={() => waveRef.current?.resetView()}
                className="sfx-hud-btn"
                title="Fit entire file in view (double-click the waveform)"
              >
                <Maximize2 size={12} />
                Fit
              </button>
            </div>
          </div>
          <div className="sfx-editor-stage-view" aria-busy={live && (rendering || paramsPending) ? true : undefined}>
            {live && rendering && !decoding ? (
              <div className="sfx-render-badge" role="status">
                <span className="ds-spinner" />
                Rendering…
              </div>
            ) : null}
            {decoding ? (
              <div className="sfx-editor-stage-overlay">
                <span className="ds-spinner" />
                <span>Decoding audio…</span>
              </div>
            ) : decodeError ? (
              <div className="sfx-editor-stage-overlay">
                <div className="ds-empty-title">Loading audio failed</div>
                <div className="ds-empty-desc">{decodeError}</div>
              </div>
            ) : null}

            <EditorWaveform
              ref={live ? waveRef : undefined}
              channels={crop ? deltaWave ?? viewChannels ?? trimViewChannels : processedChannels}
              ghost={crop ? viewGhost : null}
              clipLevel={crop ? viewClipLevel : null}
              reduction={crop ? viewReduction : null}
              match={crop ? matchBand : null}
              sampleRate={sampleRate}
              loop={crop ? cropMarkers : loopStage ? loopRegionMarkers : null}
              activeMarker={activeMarker}
              onLoopChange={(s, e) => {
                if (crop) {
                  updateCropPoints(s, e);
                } else {
                  updateLoopPoints(s, e, snapZero);
                }
              }}
              onSeek={splitStage ? seekOnSplit : seekToSample}
              onSelectMarker={setActiveMarker}
              split={splitStage ? splitOverlay : null}
              onCutClick={splitStage ? toggleCut : undefined}
              onCutMove={splitStage ? moveCut : undefined}
              onAddCut={splitStage ? addCut : undefined}
            />

            {searching && (
              <div
                className="sfx-editor-search-progress"
                role="progressbar"
                aria-label="Finding loops"
              >
                <div className="sfx-editor-search-progress-fill" />
              </div>
            )}
          </div>
        </div>

        {/* Studio Transport Deck */}
        <div className="sfx-editor-transport-bar">
          <div className="sfx-editor-transport-left">
            {splitStage && (
              <>
                <button
                  type="button"
                  disabled={!activePiece}
                  onClick={togglePlaySelection}
                  className="ds-btn ds-btn-secondary ds-btn-sm"
                  aria-label={playLabel}
                  title={
                    activeFile
                      ? "Play the selected joined pieces as one sound (P)"
                      : "Play the selected piece only (P)"
                  }
                >
                  {selectionPlaying ? <Square size={13} /> : <Play size={13} />}
                  {playLabel}
                  <kbd className="sfx-kbd">P</kbd>
                </button>
              </>
            )}
            {crop && live && deltaActive && (
              <span className="sfx-hud-pill sfx-delta-pill" role="status">
                <span className="dot" />
                Hearing delta: {viewedLabel}
                <button
                  type="button"
                  className="sfx-delta-pill-close"
                  aria-label="Stop hearing the delta"
                  title="Back to the result (D)"
                  onClick={() => setViewPref("output")}
                >
                  <X size={12} />
                </button>
              </span>
            )}
          </div>

          {/* Center Hero Transport Pill */}
          <div className="sfx-tp-pill">
            <button
              type="button"
              disabled={!processedChannels}
              onClick={restartLoop}
              className="sfx-tp-icon-btn"
              title="Restart from beginning / loop start (Home)"
              aria-label="Restart playback"
            >
              <SkipBack size={15} />
            </button>

            <button
              type="button"
              disabled={!processedChannels}
              onClick={togglePlay}
              className={`sfx-tp-play-btn ${isPlaying ? "playing" : ""}`}
              title="Play or pause the preview (Space)"
              aria-label="Play or pause preview"
            >
              {isPlaying ? <Pause size={18} /> : <Play size={18} />}
            </button>

            <button
              type="button"
              disabled={!processedChannels}
              onClick={stopPlayback}
              className="sfx-tp-icon-btn"
              title="Stop and rewind"
              aria-label="Stop and rewind"
            >
              <Square size={14} />
            </button>

            {loopStage && (
              <button
                type="button"
                disabled={!processedChannels}
                onClick={auditionSeam}
                className="sfx-tp-icon-btn"
                title="Test seam: play across the loop's join, from 1.2 s before the end (S)"
                aria-label="Test seam"
              >
                <FoldHorizontal size={15} />
              </button>
            )}

            {stagePage === "edit" && (
              <button
                type="button"
                aria-pressed={editLoop}
                aria-label="Loop"
                disabled={!processedChannels}
                onClick={() =>
                  setEditLoop((on) => !on)
                }
                className={`sfx-tp-icon-btn ${editLoop ? "active" : ""}`}
                title="Loop: repeat the whole edited sound while previewing"
              >
                <Repeat size={15} />
              </button>
            )}

            <div className="sfx-tp-time ds-tnum">
              <span ref={stagePage === "edit" ? editTimeRef : sheetTimeRef}>
                {timePosTextRef.current}
              </span>
              <span className="sep"> / </span>
              <span className="tot">
                {formatDuration(totalSamples, sampleRate)}
              </span>
            </div>
          </div>

          <div className="sfx-editor-transport-right">
            <div
              className="sfx-meter-slot"
              aria-hidden={!(live && (isPlaying || playingVarIdx !== null))}
            >
              {live && (isPlaying || playingVarIdx !== null) && (
                <SpectrumMeter
                  analyserNode={transportRef.current?.analyser ?? null}
                  isPlaying
                />
              )}
            </div>
            <div className="sfx-signal-meters ds-tnum">
              <span title="Peak amplitude of the output">
                Peak{" "}
                <strong
                  style={{
                    color:
                      signalStats.peakDbfs > -0.2
                        ? "var(--danger-400)"
                        : "var(--text-primary)",
                  }}
                >
                  {signalStats.peakDbfs > -119
                    ? `${signalStats.peakDbfs.toFixed(1)} dB`
                    : "—"}
                </strong>
              </span>
              <span className="rms" title="RMS level of the output">
                RMS{" "}
                <strong>
                  {signalStats.rmsDbfs > -119
                    ? `${signalStats.rmsDbfs.toFixed(1)} dB`
                    : "—"}
                </strong>
              </span>
              {loopStage && (
                <span title="Loop seam continuity score">
                  Seam{" "}
                  <strong
                    style={{
                      color: seamScore === null ? undefined : seamStatusColor(seamScore),
                    }}
                  >
                    {seamScore === null ? "—" : `${Math.round(seamScore * 100)}%`}
                  </strong>
                </span>
              )}
              {loopStage && seamLevel && (
                <span title="Largest level change through the crossfade">
                  Level{" "}
                  <strong style={{ color: seamStatusColor(seamLevel.levelContinuity) }}>
                    {signedDb(seamLevel.levelDevDb)}
                  </strong>
                </span>
              )}
            </div>
          </div>
        </div>
      </>
    );
  };

  const keyHints =
    page === "edit"
      ? [
          { keys: "Space", label: "Preview" },
          ...(showCrop
            ? [
                { keys: "[ ]", label: "Pick handle" },
                { keys: "← →", label: "Nudge (Shift: 10 ms)" },
              ]
            : []),
          ...(panelTab === "edit" && canBypassChain
            ? [{ keys: "B", label: editedDoc.bypassed ? "Chain on" : "Bypass chain" }]
            : []),
          { keys: "C", label: "Edit / Create" },
          { keys: "Ctrl+Z", label: "Undo" },
          { keys: "Ctrl+S", label: canSaveToLibrary ? "Save" : "Download" },
          { keys: "Alt+1", label: "Library" },
          { keys: "Scroll", label: "Zoom" },
        ]
      : page === "loop"
      ? [
          { keys: "Space", label: "Preview" },
          { keys: "F", label: "Find loops" },
          { keys: "S", label: "Test seam" },
          { keys: "[ ]", label: "Pick marker" },
          { keys: "← →", label: "Nudge (Shift: 10 ms)" },
          { keys: "Esc", label: "Back" },
          { keys: "Ctrl+S", label: canSaveToLibrary ? "Save" : "Download" },
          { keys: "Scroll", label: "Zoom" },
        ]
      : page === "split"
      ? [
          { keys: "Space", label: "Preview" },
          { keys: "← →", label: "Pick piece" },
          { keys: "P", label: "Play piece" },
          { keys: "J", label: "Join / unjoin" },
          { keys: "Esc", label: "Back" },
          { keys: "Ctrl+S", label: canSaveToLibrary ? "Save" : "Download" },
          { keys: "Scroll", label: "Zoom" },
        ]
      : [
          { keys: "Space", label: "Preview" },
          { keys: "G", label: "Generate" },
          { keys: "Esc", label: "Back" },
          { keys: "Ctrl+S", label: canSaveToLibrary ? "Save" : "Download" },
        ];

  /** The EQ card's header extra: the spectrum legend. */
  const eqCardHead = (m: ChainModule): React.ReactNode | null =>
    m.type === "eq" ? <EqCardHead isPlaying={isPlaying} /> : null;

  /** A module card the Studio builds itself, as it owns the sound and the playhead they show. */
  const moduleCardBody = (m: ChainModule): React.ReactNode | null => eqCardBody(m) ?? dynamicsCardBody(m);

  /** A dynamics module's card (or the Clipper's, which reads the same trace), with the sound
   * reaching it and the playhead for its live readouts. */
  const dynamicsCardBody = (m: ChainModule): React.ReactNode | null => {
    const def = moduleDefs?.find((d) => d.type === m.type);
    if (!(isDynamics(m.type) || m.type === "clipper" || m.type === "multiband_compressor") || !def) {
      return null;
    }
    const at = doc.modules.findIndex((x) => x.id === m.id);
    const flips = (mods: ChainModule[]) =>
      mods.filter((x) => x.enabled && x.type === "reverse").length % 2 === 1;
    // Its trace and real input when it is the viewed module (the backend measures the trace from
    // that render). Otherwise neither is known here, and the card says to select it.
    const viewed = moduleViewActive && moduleView?.id === m.id ? moduleView : null;
    const reversed = viewed ? flips(doc.modules.slice(at + 1)) : flips(doc.modules);
    // The playhead in the input's frames: the viewed input covers the region it was rendered
    // for, which lags the trim markers while a new trim renders.
    const position = viewed
      ? () => {
          const p = eqInputPosition(reversed, false);
          return p === null ? null : p - viewed.region[0];
        }
      : () => eqInputPosition(reversed, true);
    const live: DynamicsLive = {
      trace: viewed?.trace ?? null,
      input: viewed?.input ?? null,
      hint: selectedModule === m.id ? undefined : "Select this module to measure its input.",
      sampleRate,
      position,
      playing: isPlaying,
    };
    const props = {
      def,
      module: m,
      onChange: (params: Record<string, unknown>, key: string) =>
        dispatchChain({ kind: "params", id: m.id, params }, `params:${m.id}:${key}`),
      info: renderInfo[m.id],
      channels: processedChannels?.length ?? 1,
      inputSeconds: (cropEndSamples - cropStartSamples) / Math.max(1, sampleRate),
      live,
    };
    if (m.type === "gate") {
      return <GateCard {...props} />;
    }
    if (m.type === "limiter") {
      return <LimiterCard {...props} />;
    }
    if (m.type === "clipper") {
      return <ClipperCard {...props} />;
    }
    if (m.type === "multiband_compressor") {
      return <MultibandCard {...props} />;
    }
    return m.type === "de_esser" ? <DeEsserCard {...props} /> : <CompressorCard {...props} />;
  };

  /** Edits an EQ module's settings as an EqSpec (its switch is the spec's `on`). */
  const eqSetter =
    (id: string) =>
    (next: EqSpec | ((s: EqSpec) => EqSpec)): void => {
      const cur = docRef.current.modules.find((x) => x.id === id);
      if (!cur) {
        return;
      }
      const before = eqSpecFromParams(cur.params, cur.enabled);
      const after = typeof next === "function" ? next(before) : next;
      if (after.on !== before.on) {
        dispatchChain({ kind: "enable", id, enabled: after.on });
      }
      dispatchChain(
        { kind: "params", id, params: { ...cur.params, ...eqParamsFromSpec(after) } },
        `params:${id}:eq`
      );
    };

  const eqCardBody = (m: ChainModule): React.ReactNode | null => {
    if (m.type !== "eq") {
      return null;
    }
    const spec = eqSpecFromParams(m.params, m.enabled);
    const at = doc.modules.findIndex((x) => x.id === m.id);
    const flips = (mods: ChainModule[]) =>
      mods.filter((x) => x.enabled && x.type === "reverse").length % 2 === 1;
    // Its real input when selected (the module view); otherwise the trimmed source. Playback is
    // the chain's output, so the playhead maps back through the Reverse modules in between.
    const viewed = moduleViewActive && moduleView?.id === m.id ? moduleView : null;
    const reversed = viewed ? flips(doc.modules.slice(at + 1)) : flips(doc.modules);
    const setEq = eqSetter(m.id);
    return (
      <ToneEqPanels
        eq={spec}
        setEq={setEq}
        sampleRate={sampleRate}
        inputChannels={viewed ? viewed.input : sourceChannels}
        inputStart={viewed ? 0 : cropStartSamples}
        inputEnd={viewed ? viewed.input[0]?.length ?? 0 : cropEndSamples}
        isPlaying={isPlaying}
        getInputPosition={() => eqInputPosition(reversed, viewed !== null)}
      />
    );
  };

  return (
    <div
      className="sfx-editor-shell"
      data-page={page}
      onClick={(e) => {
        // A mouse-clicked button keeps no focus, so Space goes back to playing.
        // Not in a dialog: it restores focus to its opener and traps Tab.
        const btn = e.target instanceof Element ? e.target.closest("button") : null;
        if (e.detail > 0 && btn instanceof HTMLElement && !btn.closest("[role='dialog']")) {
          btn.blur();
        }
      }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        e.stopPropagation();
        const f = e.dataTransfer?.files?.[0];
        if (f) {
          onOpenFile(f);
        }
      }}
    >
      <div className="sfx-studio-layers">
        <div className="sfx-studio-base" ref={baseRef}>
          {editHeader}
          {renderStage("edit")}
          <div className="sfx-editor-module-row">
            <div className="ds-tabs sfx-panel-tabs" role="tablist" aria-label="Studio panel">
              <button
                type="button"
                role="tab"
                id="sfx-panel-tab-edit"
                aria-controls="sfx-panel-edit"
                aria-selected={panelTab === "edit"}
                aria-label="Edit"
                title="Edit the sound (C switches tabs)"
                onClick={() => setPanelTab("edit")}
                className={`ds-tab ${panelTab === "edit" ? "active" : ""}`}
              >
                Edit
                {chainActive && <span className="sfx-module-dot on" />}
              </button>
              <button
                type="button"
                role="tab"
                id="sfx-panel-tab-create"
                aria-controls="sfx-panel-create"
                aria-selected={panelTab === "create"}
                aria-label="Create"
                title="Make a loop, variations or pieces from the edited sound (C switches tabs)"
                onClick={() => setPanelTab("create")}
                className={`ds-tab ${panelTab === "create" ? "active" : ""}`}
              >
                Create
              </button>
            </div>
            {panelTab === "edit" && (
              <ChainFiles
                doc={editedDoc}
                isLocal={isLocal}
                onLoad={loadChain}
                onSaved={(name) => setStatusMsg(`Saved the chain "${name}"`)}
                onError={reportError}
              />
            )}
          </div>
          {panelTab === "edit" ? (
            <div
              className="sfx-editor-rack sfx-studio-panel sfx-chain-panel"
              role="tabpanel"
              id="sfx-panel-edit"
              aria-labelledby="sfx-panel-tab-edit"
            >
              <ChainPanel
                doc={editedDoc}
                onToggleBypass={toggleChainBypass}
                defs={moduleDefs}
                categories={moduleCategories}
                registryError={registryError}
                dispatch={dispatchChain}
                selected={selectedModule}
                onSelect={setSelectedModule}
                collapsed={collapsedModules}
                onToggleCollapsed={toggleCollapsed}
                customBody={moduleCardBody}
                customHead={eqCardHead}
                peakDbfs={signalStats.peakDbfs}
                info={renderInfo}
                inputSeconds={(cropEndSamples - cropStartSamples) / Math.max(1, sampleRate)}
                getMeters={() => transportRef.current?.meters ?? null}
                channels={processedChannels?.length ?? 1}
                sourceChannels={sourceChannels?.length ?? 0}
                monoModes={monoModes}
                outputInfo={outputInfo}
                playing={isPlaying || playingVarIdx !== null}
                outputScale={outputFaderScale}
              />
            </div>
          ) : (
            <div
              className="sfx-editor-rack sfx-studio-panel"
              role="tabpanel"
              id="sfx-panel-create"
              aria-labelledby="sfx-panel-tab-create"
            >
              <div className="sfx-create-grid">
                {(
                  [
                    {
                      page: "loop",
                      label: "Loop",
                      aria: "Create loop",
                      icon: <Repeat size={28} />,
                      desc: "A seamless loop: pick or find the loop points, then crossfade the seam.",
                    },
                    {
                      page: "variations",
                      label: "Variations",
                      aria: "Create variations",
                      icon: <Dices size={28} />,
                      desc: "Round-robin takes with small changes in pitch, timing and tone.",
                    },
                    {
                      page: "split",
                      label: "Split",
                      aria: "Split at pauses",
                      icon: <Scissors size={28} />,
                      desc: "Cut a long recording, such as a dialogue session, into pieces at its pauses.",
                    },
                  ] as const
                ).map((c) => (
                  <button
                    key={c.page}
                    type="button"
                    disabled={!processedChannels}
                    onClick={() => goToPage(c.page)}
                    className="sfx-create-card"
                    aria-label={c.aria}
                  >
                    <span className="sfx-create-card-icon">{c.icon}</span>
                    <span className="sfx-create-card-label">
                      {c.label}
                    </span>
                    <span className="sfx-create-card-desc">{c.desc}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {page !== "edit" && (
          <>
            {/* The edit page stays in view behind the sheet; a click on it goes back. */}
            <div className="sfx-studio-sheet-scrim" onClick={() => goToPage("edit")} />
            <section className="sfx-studio-sheet" aria-label={pageTitle}>
              {sheetHeader}
              {onLoopPage && renderStage("loop")}
              {onSplitPage && renderStage("split")}
              <div
                className={`sfx-editor-rack ${
                  page === "variations"
                    ? "sfx-variations-page"
                    : onSplitPage
                    ? "sfx-split-page"
                    : ""
                }`}
              >
                {onSplitPage && splitSpec && splitLimits && (
                  <SplitPanels
                    spec={splitSpec}
                    setSpec={(next) => setSplitSpec((s) => (s ? next(s) : s))}
                    limits={splitLimits}
                    onReset={() => setSplitSpec(splitDefaults(splitLimits))}
                    rows={splitPlan.rows}
                    files={splitPlan.segments}
                    included={splitIncluded}
                    onToggleIncluded={toggleIncluded}
                    stems={splitStems}
                    onRename={renamePiece}
                    cutsChanged={joinedCuts.size + movedCuts.size + manualCuts.length > 0}
                    addedCount={manualCuts.length}
                    onResetCuts={() => {
                      clearPiecePlayback();
                      setJoinedCuts(new Set());
                      setMovedCuts(new Set());
                      setManualCuts([]);
                    }}
                    onAddCut={() => addCut(cursorRef.current)}
                    sampleRate={sampleRate}
                    activePiece={splitActive}
                    playingPiece={playingPieceIdx}
                    playingFile={playingFileIdx}
                    activeFile={activeFile?.idx ?? null}
                    onSelect={selectPiece}
                    onSelectFile={selectFile}
                    onPlay={playPiece}
                    onPlayJoined={playJoined}
                    onStop={stopPiece}
                    onToggleJoin={toggleJoin}
                  />
                )}
                {onLoopPage && loopSpec && (
                  <LoopPanels
                    sampleRate={sampleRate}
                    totalDurationS={totalDurationS}
                    loopDurationS={loopDurationS}
                    fadeMs={fadeMs}
                    setFadeMs={setFadeMs}
                    bakeMode={loopSpec.placement}
                    setBakeMode={setBakeMode}
                    resolvedMode={resolvedMode}
                    fits={placementRoom}
                    snapZero={snapZero}
                    onToggleSnap={() => {
                      const next = !snapZero;
                      setSnapZero(next);
                      if (next) {
                        updateLoopPoints(loopStart, loopEnd, true);
                      } else {
                        // A snap still on its way no longer moves the points, nor a later one.
                        setLoopSet((p) =>
                          p.snap ? { ...p, start: loopStart, end: loopEnd, snap: false } : p
                        );
                      }
                    }}
                    onResetLoop={resetLoop}
                    candidates={candidates}
                    noLoopsReason={noLoopsReason}
                    candIndex={candIndex}
                    onApplyCandidate={(idx) => applyCandidate(idx)}
                    onClearCandidates={() => {
                      setCandidates([]);
                      setCandIndex(-1);
                      setStatusMsg("Cleared loop suggestions");
                    }}
                    searching={searching}
                    canSearch={Boolean(processedChannels)}
                    onFindLoops={runLoopSearch}
                    searchModePref={searchModePref}
                    setSearchModePref={setSearchModePref}
                    minLoopSec={minLoopSec}
                    setMinLoopSec={setMinLoopSec}
                    searchWindowMs={searchWindowMs}
                    setSearchWindowMs={setSearchWindowMs}
                    seam={loopView?.res.seam ?? null}
                    hasCrossfade={(loopView?.res.fade ?? 0) > 0}
                  />
                )}

                {page === "variations" && (
                  <>
                    <div className="sfx-var-top">
                      <section className="sfx-rack-card sfx-var-source">
                        <div className="sfx-rack-card-head">
                          <span className="ds-panel-title">
                            Source{editIncluded.length > 0 ? " · edited" : ""}
                          </span>
                          <span className="sfx-rack-hint ds-tnum">{totalDurationS.toFixed(2)} s</span>
                        </div>
                        <div className="sfx-var-source-wave">
                          <EditorWaveform
                            ref={waveRef}
                            channels={processedChannels}
                            sampleRate={sampleRate}
                            loop={null}
                            activeMarker={activeMarker}
                            onLoopChange={() => {}}
                            onSeek={seekToSample}
                          />
                        </div>
                        <div className="sfx-var-source-transport">
                          <button
                            type="button"
                            disabled={!processedChannels}
                            onClick={togglePlay}
                            className={`sfx-tp-play-btn ${isPlaying ? "playing" : ""}`}
                            title="Play or pause the source (Space)"
                            aria-label="Play or pause preview"
                          >
                            {isPlaying ? <Pause size={18} /> : <Play size={18} />}
                          </button>
                          <div className="sfx-tp-time ds-tnum">
                            <span ref={sheetTimeRef}>{timePosTextRef.current}</span>
                            <span className="sep"> / </span>
                            <span className="tot">{formatDuration(totalSamples, sampleRate)}</span>
                          </div>
                        </div>
                      </section>
                      {varSpec && varDefaults && (
                        <VariationControls
                          varSpec={varSpec}
                          defaults={varDefaults}
                          onChange={(patch) => setVarSpec((s) => (s ? { ...s, ...patch } : s))}
                          onReset={() =>
                            setVarSpec((s) => ({ ...varDefaults, count: s?.count ?? varDefaults.count }))
                          }
                        />
                      )}
                    </div>
                    <TakesPanel
                      variations={variations}
                      activeVarIdx={activeVarIdx}
                      playingVarIdx={playingVarIdx}
                      varPlayRatio={varPlayRatio}
                      takeCount={varSpec?.count ?? null}
                      setTakeCount={(n) => setVarSpec((s) => (s ? { ...s, count: n } : s))}
                      canGenerate={Boolean(processedChannels && varSpec)}
                      generating={generating}
                      stale={variations.length > 0 && takesBasis !== processedChannels}
                      onGenerate={handleGenerateVariations}
                      onAudition={auditionVariation}
                      onStop={stopVariationPlayback}
                      onReroll={handleRerollSingleVariation}
                      onToggleSelected={toggleTakeSelected}
                      onReplaceSource={(v) => replaceSourceWith(v.name, v.channels, v.sampleRate)}
                      gridRef={takesGridRef}
                    />
                  </>
                )}
              </div>
            </section>
          </>
        )}
      </div>

      {saveDlg && formats && (
        <OutputDialog
          mode={saveDlg}
          takeStems={multiOutputs ? multiOutputs.map((v) => v.name) : null}
          multiNoun={page === "split" ? "pieces" : "takes"}
          oneFile={page === "split" ? splitOneFile : null}
          setOneFile={setSplitOneFile}
          zip={zipMulti}
          setZip={setZipMulti}
          zipName={zipName}
          setZipName={setZipName}
          fileName={saveName}
          setFileName={setSaveName}
          included={dialogIncluded}
          formats={formats}
          outputSpec={exportSpec}
          storedAs={storedAs}
          soundRate={sampleRate}
          setOutputSpec={setExportSpec}
          folder={saveFolder}
          setFolder={setSaveFolder}
          folders={libraryFolders}
          roots={libraryRoots}
          overwrite={saveOverwrite}
          setOverwrite={setSaveOverwrite}
          busy={outputBusy}
          waiting={outputWaiting}
          showSpinner={showBusySpinner}
          errMsg={errMsg}
          onConfirm={() => void confirmSave()}
          onClose={() => setSaveDlg(null)}
          dialogRef={saveDlgRef}
          confirmRef={saveConfirmRef}
        />
      )}

      {/* Studio Footer Status Bar */}
      {errMsg && active && !saveDlg && (
        <ErrorToast message={errMsg} onDismiss={() => setErrMsg(null)} />
      )}

      <footer className="sfx-statusbar">
        <span className="ds-tnum">{statusMsg}</span>
        <KeyHints hints={keyHints} />
      </footer>

      <input
        ref={fileInputRef}
        type="file"
        accept="audio/*,.wav,.mp3,.ogg,.flac,.aac,.m4a,.aiff"
        hidden
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) {
            onOpenFile(f);
          }
        }}
      />
    </div>
  );
};
