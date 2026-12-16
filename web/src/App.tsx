import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  AlertTriangle,
  Clock,
  Filter,
  FilterX,
  FolderOpen,
  Heart,
  History,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightOpen,
  Pause,
  Play,
  Repeat,
  Rows3,
  Search,
  Sliders,
  Sparkles,
  Upload,
  Volume2,
  X,
} from "lucide-react";
import {
  addLibraryRoot,
  fetchAvailableFilters,
  fetchFolders,
  fetchLibraryState,
  findSimilarById,
  findSimilarByUpload,
  pickNativeFolder,
  removeLibraryRoot,
  rescanLibrary,
  revealInExplorer,
  searchSounds,
  setFavorite,
} from "./api";
import { DetailPanel } from "./components/DetailPanel";
import { useHostAccess } from "./hostAccess";
import { DsSelect } from "./components/DsSelect";
import { FolderTree } from "./components/FolderTree";
import { folderPath, isInFolder } from "./folderPath";
import { LibraryModal } from "./components/LibraryModal";
import { useModelWait } from "./useModelWait";
import { EmptyState } from "./components/EmptyState";
import { ErrorToast } from "./components/ErrorToast";
import { SetupPanel } from "./components/SetupPanel";
import { MiniWaveform, invalidatePeaks } from "./components/MiniWaveform";
import { MatchStrength, hasNoCloseMatch } from "./components/MatchStrength";
import { SpectrumMeter } from "./components/SpectrumMeter";
import { KeyHints } from "./components/KeyHints";
import { StudioEmpty } from "./editor/StudioEmpty";
import {
  sourceFilename,
  StudioSource,
  StudioStatus,
} from "./editor/studioSource";
import { StudioView } from "./editor/StudioView";
import { LibraryDownloadDialog } from "./components/LibraryDownloadDialog";
import {
  AvailableFilters,
  DEFAULT_FILTERS,
  FilterState,
  FolderEntry,
  IndexingProgress,
  LibraryStats,
  SearchHit,
  SearchMode,
  SortMode,
} from "./types";

const LS_HISTORY_KEY = "featherfoley_query_history_v1";
const LS_FILTERS_KEY = "featherfoley_last_filters_v1";
const LS_DENSITY_KEY = "featherfoley_density_v1";

function extractQueryTokens(q: string): string[] {
  const tokens: string[] = [];
  const rx =
    /\b(?:dur:[<>]?=?\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?|loop:(?:true|false|\d+(?:\.\d+)?)|(?:fmt|format):[a-zA-Z0-9_.-]+|fav(?:orite)?s?:(?:true|1|yes)|tag:[a-zA-Z0-9_.-]+)\b|(?:^|\s)-[a-zA-Z0-9_]+\b/gi;
  let m: RegExpExecArray | null;
  while ((m = rx.exec(q)) !== null) {
    tokens.push(m[0].trim());
  }
  return tokens.slice(0, 4);
}

const PAGE_SIZE = 50;
/** Most rows a background refresh asks for in one request (the backend's MAX_K). */
const MAX_REFRESH_ROWS = 500;

/** How long "Studio now holds …" offers Undo after replacing unsaved Studio work. */
const UNDO_WINDOW_MS = 8000;

type AppTab = "library" | "studio";

interface StudioSession {
  id: number;
  source: StudioSource;
}

interface StudioSessions {
  current: StudioSession | null;
  /** The session the last replace pushed out, kept mounted while Undo is offered. */
  undo: StudioSession | null;
}

// "Loopable only" threshold; same value the backend uses for the `loop:true` query filter.
const LOOPABLE_MIN_SCORE = "0.6";

interface FilterCheckProps {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}

function FilterCheck({ label, checked, onChange }: FilterCheckProps) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      className="ds-check"
      style={{
        height: "var(--control-height-md)",
        background: "none",
        border: 0,
        padding: 0,
        font: "inherit",
      }}
      onClick={() => onChange(!checked)}
    >
      <div className={`ds-checkbox ${checked ? "on" : ""}`}>
        {checked && <div className="ds-checkbox-inner" />}
      </div>
      <span className="ds-check-label" style={{ fontSize: "var(--font-size-sm)" }}>
        {label}
      </span>
    </button>
  );
}

function formatQuietFolder(folder: string, root: string): string {
  const normFolder = folderPath(folder);
  const normRoot = folderPath(root);
  if (
    normRoot &&
    normFolder.toLowerCase().startsWith(normRoot.toLowerCase())
  ) {
    const rel = normFolder.slice(normRoot.length).replace(/^\/+/, "");
    if (rel) {
      return rel;
    }
  }
  const parts = normFolder.split("/").filter(Boolean);
  if (parts.length <= 2) {
    return normFolder;
  }
  return parts.slice(-2).join(" / ");
}

const BROWSER_NATIVE_EXTS = new Set([
  ".mp3",
  ".ogg",
  ".opus",
  ".m4a",
  ".aac",
  ".flac",
]);

// Mirrors _needs_transcode() and the MIME table in api_stream_audio so the
// drag payload advertises the filename/type /api/audio actually serves —
// transcoded sources leave the backend as WAV regardless of on-disk format.
function audioDragPayload(hit: SearchHit): { filename: string; mime: string } {
  const ext = (hit.path.match(/\.[^.\\/]+$/)?.[0] || "").toLowerCase();
  const fmt = (hit.format || "").toLowerCase();
  const ch = hit.channels || 1;
  let transcoded: boolean;
  if (ext === ".aif" || ext === ".aiff" || ext === ".wma") {
    transcoded = true;
  } else if (ext === ".wav") {
    transcoded =
      ch > 2 ||
      fmt.includes("pcm_s24") ||
      fmt.includes("pcm_s32") ||
      fmt.includes("pcm_f64") ||
      fmt.includes("adpcm") ||
      fmt.includes("unknown");
  } else if (BROWSER_NATIVE_EXTS.has(ext)) {
    transcoded = ch > 2;
  } else {
    transcoded = true;
  }
  if (transcoded) {
    return {
      filename: `${hit.filename.replace(/\.[^.]+$/, "")}.wav`,
      mime: "audio/wav",
    };
  }
  const mimeByExt: Record<string, string> = {
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/mp4",
  };
  return {
    filename: hit.filename,
    mime: mimeByExt[ext] || "application/octet-stream",
  };
}

const DRAG_FILE_MAX_SECONDS = 120;
const DRAG_FILE_CACHE_MAX_ENTRIES = 32;
const DRAG_FILE_CACHE_MAX_BYTES = 64 * 1024 * 1024;
const dragFileCache = new Map<string, File>();
const dragFileInflight = new Set<string>();

function audioUrlFor(hit: SearchHit): string {
  // Trailing filename segment is ignored by the backend but makes URL drops
  // carry a real name/extension to receivers that derive both from the URL.
  const { filename } = audioDragPayload(hit);
  return `${window.location.origin}/api/audio/${encodeURIComponent(
    hit.file_id
  )}/${encodeURIComponent(filename)}`;
}

// Page-to-page drops only deliver a real File when one is attached via
// items.add() during dragstart — DownloadURL and uri-list payloads never
// materialize as dataTransfer.files on the receiving page. Bytes therefore
// must be in hand before the drag begins: prefetched on row press, with the
// sync fetch below as last resort.
function prefetchDragFile(hit: SearchHit): void {
  if (
    hit.duration_s > DRAG_FILE_MAX_SECONDS ||
    dragFileCache.has(hit.file_id) ||
    dragFileInflight.has(hit.file_id)
  ) {
    return;
  }
  const { filename, mime } = audioDragPayload(hit);
  dragFileInflight.add(hit.file_id);
  void fetch(audioUrlFor(hit))
    .then((res) => (res.ok ? res.blob() : Promise.reject(res)))
    .then((blob) => {
      if (blob.size > DRAG_FILE_CACHE_MAX_BYTES) {
        return;
      }
      if (dragFileCache.size >= DRAG_FILE_CACHE_MAX_ENTRIES) {
        const oldest = dragFileCache.keys().next().value;
        if (oldest !== undefined) {
          dragFileCache.delete(oldest);
        }
      }
      dragFileCache.set(hit.file_id, new File([blob], filename, { type: mime }));
    })
    .catch(() => {})
    .finally(() => dragFileInflight.delete(hit.file_id));
}

// items.add() must run before dragstart returns, so when the prefetch hasn't
// landed yet a synchronous XHR is the only way to still get the bytes. Sync
// XHR forbids responseType on window globals; x-user-defined keeps raw bytes.
function fetchDragFileSync(hit: SearchHit): File | null {
  try {
    const xhr = new XMLHttpRequest();
    xhr.open("GET", audioUrlFor(hit), false);
    xhr.overrideMimeType("text/plain; charset=x-user-defined");
    xhr.send();
    if (xhr.status < 200 || xhr.status >= 300) {
      return null;
    }
    const text = xhr.responseText;
    const bytes = new Uint8Array(text.length);
    for (let i = 0; i < text.length; i++) {
      bytes[i] = text.charCodeAt(i) & 0xff;
    }
    const { filename, mime } = audioDragPayload(hit);
    return new File([bytes], filename, { type: mime });
  } catch {
    return null;
  }
}

function handleRowDragStart(e: React.DragEvent, hit: SearchHit) {
  const { filename, mime } = audioDragPayload(hit);
  const url = audioUrlFor(hit);
  const dt = e.dataTransfer;
  dt.effectAllowed = "copy";

  let fileAttached = false;
  if (hit.duration_s <= DRAG_FILE_MAX_SECONDS) {
    const file = dragFileCache.get(hit.file_id) ?? fetchDragFileSync(hit);
    if (file) {
      try {
        dt.items.add(file);
        fileAttached = true;
      } catch {
        // items.add(File) unsupported — URL payloads below still apply
      }
    }
  }
  if (!fileAttached) {
    // Chromium-only DownloadURL ("mime:name:url") exposes the drag as a real
    // file to desktop apps, streamed from the audio endpoint on drop.
    dt.setData(
      "DownloadURL",
      `${mime}:${filename.replace(/:/g, "_")}:${url}`
    );
  }
  dt.setData("text/uri-list", url);
  dt.setData("text/plain", url);
  dt.setData("application/x-featherfoley-file-id", hit.file_id);
  dt.setData("application/x-featherfoley-filename", filename);
}

interface RowActions {
  select: (idx: number) => void;
  play: (hit: SearchHit, seekS?: number) => void;
  openDetail: () => void;
  edit: (idx: number) => void;
  reveal: (e: React.MouseEvent, hit: SearchHit) => void;
  similar: (fileId: string, filename?: string) => void;
  favorite: (e: React.MouseEvent, hit: SearchHit) => void;
  dragEnd: () => void;
}

interface ResultRowProps {
  hit: SearchHit;
  idx: number;
  isSelected: boolean;
  isRowPlaying: boolean;
  rowTime: number | null;
  /** Show the match strength (only for text and similarity results). */
  showMatch: boolean;
  rowRefs: React.MutableRefObject<(HTMLDivElement | null)[]>;
  actions: RowActions;
}

// Memoized so the ~30fps playhead updates only re-render the playing row.
const ResultRow = React.memo(function ResultRow({
  hit,
  idx,
  isSelected,
  isRowPlaying,
  rowTime,
  showMatch,
  rowRefs,
  actions,
}: ResultRowProps) {
  const { isLocal } = useHostAccess();
  // Only the selected row's buttons are Tab stops (L10): the arrows move between rows, so Tab
  // passes the list in a handful of presses instead of five per loaded row.
  const rowTabIndex = isSelected ? undefined : -1;
  return (
    <div
      ref={(el) => {
        rowRefs.current[idx] = el;
      }}
      role="listitem"
      aria-current={isSelected || undefined}
      draggable
      onClickCapture={(e) => {
        // Mouse clicks must not leave focus on a row button (it would swallow
        // Space/Enter); keyboard activations have detail === 0 and keep focus.
        if (e.detail > 0 && e.target instanceof Element) {
          (e.target.closest("button") as HTMLElement | null)?.blur();
          // Focus left elsewhere (e.g. a DsSelect trigger, since the waveform's
          // mousedown preventDefault keeps it) would swallow Space too.
          const active = document.activeElement;
          if (
            active instanceof HTMLElement &&
            !active.contains(e.target)
          ) {
            active.blur();
          }
        }
      }}
      onPointerDown={() => prefetchDragFile(hit)}
      onDragStart={(e) => handleRowDragStart(e, hit)}
      onDragEnd={() => actions.dragEnd()}
      onClick={(e) => {
        if (e.detail > 1) {
          return;
        }
        actions.select(idx);
        actions.play(hit);
      }}
      onDoubleClick={() => {
        actions.select(idx);
        actions.openDetail();
      }}
      style={
        {
          "--row-idx": Math.min(idx % PAGE_SIZE, 12),
        } as React.CSSProperties
      }
      className={`sfx-row ${isSelected ? "selected" : ""} ${
        isRowPlaying ? "is-playing" : ""
      }`}
    >
      <button
        type="button"
        tabIndex={rowTabIndex}
        onClick={(e) => {
          e.stopPropagation();
          actions.select(idx);
          actions.play(hit);
        }}
        className={`sfx-play-btn ${
          isRowPlaying ? "playing" : ""
        }`}
        aria-label={isRowPlaying ? "Pause" : "Play"}
      >
        {isRowPlaying ? (
          <Pause size={14} />
        ) : (
          <Play size={14} />
        )}
      </button>

      <div className="sfx-row-info">
        <div className="sfx-row-title-line">
          <span
            className="sfx-row-filename"
            title={hit.filename}
          >
            {hit.filename}
          </span>
          {isLocal &&
            hit.user_tags.map((t) => (
              <span key={t} className="ds-badge ds-badge-accent">
                {t}
              </span>
            ))}
        </div>
        <div className="sfx-row-folder" title={hit.folder}>
          {formatQuietFolder(hit.folder, hit.root)}
        </div>
      </div>

      <div className="sfx-row-wave">
        <MiniWaveform
          fileId={hit.file_id}
          durationS={hit.duration_s}
          bestOffsetS={hit.best_offset_s}
          bestEndS={hit.best_end_s}
          hasMatch={hit.has_match}
          currentTimeS={rowTime}
          isPlaying={isRowPlaying}
          onSeek={(timeS) => {
            actions.select(idx);
            actions.play(hit, timeS);
          }}
        />
      </div>

      <div className="sfx-row-specs">
        <span className="sfx-row-dur">
          {hit.duration_s.toFixed(2)}s
        </span>
      </div>

      <div
        className="sfx-row-score"
        title={
          showMatch
            ? hit.match_level != null
              ? "How well this sound fits the search"
              : hit.bm25_score != null
              ? "Matched on the file or folder name"
              : undefined
            : undefined
        }
      >
        {showMatch &&
          (hit.match_level != null ? (
            <MatchStrength level={hit.match_level} />
          ) : (
            <span
              style={{
                fontSize: "var(--font-size-xs)",
                color: "var(--text-tertiary)",
              }}
            >
              {hit.bm25_score != null ? "name match" : "—"}
            </span>
          ))}
      </div>

      <div className="sfx-row-actions">
        <button
          type="button"
          tabIndex={rowTabIndex}
          onClick={(e) => {
            e.stopPropagation();
            actions.edit(idx);
          }}
          className="sfx-icon-btn"
          aria-label="Edit in Studio"
          title="Edit in Studio (E)"
        >
          <Sliders size={14} />
        </button>

        {isLocal && (
          <button
            type="button"
            tabIndex={rowTabIndex}
            onClick={(e) => actions.reveal(e, hit)}
            className="sfx-icon-btn sfx-reveal-btn"
            aria-label="Show in Explorer"
            title="Show in Explorer (R)"
          >
            <FolderOpen size={14} />
          </button>
        )}

        <button
          type="button"
          tabIndex={rowTabIndex}
          onClick={(e) => {
            e.stopPropagation();
            actions.similar(hit.file_id, hit.filename);
          }}
          className="sfx-icon-btn"
          aria-label="Find similar sounds"
          title="Find similar sounds"
        >
          <Sparkles size={14} />
        </button>

        {isLocal && (
          <button
            type="button"
            tabIndex={rowTabIndex}
            onClick={(e) => actions.favorite(e, hit)}
            className={`sfx-icon-btn ${
              hit.favorite ? "fav-active" : ""
            }`}
            aria-label={
              hit.favorite
                ? "Remove from favorites"
                : "Add to favorites"
            }
            title="Toggle favorite (F)"
          >
            <Heart
              size={14}
              fill={hit.favorite ? "currentColor" : "none"}
            />
          </button>
        )}
      </div>
    </div>
  );
});

export const App: React.FC = () => {
  const [query, setQuery] = useState<string>("");
  const [sort, setSort] = useState<SortMode>("relevance");
  const [filters, setFilters] = useState<FilterState>(() => {
    try {
      const saved = localStorage.getItem(LS_FILTERS_KEY);
      // `root` has no control any more; never restore a hidden filter.
      if (!saved) {
        return DEFAULT_FILTERS;
      }
      const restored = { ...DEFAULT_FILTERS, ...JSON.parse(saved), root: "" };
      // A damaged entry must not break rendering (`folders` is iterated).
      return Array.isArray(restored.folders)
        ? restored
        : { ...restored, folders: [] };
    } catch {
      return DEFAULT_FILTERS;
    }
  });
  const [showFilters, setShowFilters] = useState<boolean>(false);
  const [compactDensity, setCompactDensity] = useState<boolean>(() => {
    try {
      return localStorage.getItem(LS_DENSITY_KEY) === "compact";
    } catch {
      return false;
    }
  });
  const [history, setHistory] = useState<string[]>(() => {
    try {
      const saved = localStorage.getItem(LS_HISTORY_KEY);
      const parsed: unknown = saved ? JSON.parse(saved) : [];
      return Array.isArray(parsed)
        ? parsed.filter((item): item is string => typeof item === "string")
        : [];
    } catch {
      return [];
    }
  });
  const [showHistory, setShowHistory] = useState<boolean>(false);

  const { isLocal, setIsLocal } = useHostAccess();
  const [roots, setRoots] = useState<string[]>([]);
  const [missingRoots, setMissingRoots] = useState<string[]>([]);
  const [stats, setStats] = useState<LibraryStats | null>(null);
  /** Failed /api/library calls in a row (backend still starting, or down). */
  const [libraryFailures, setLibraryFailures] = useState<number>(0);
  const [indexing, setIndexing] = useState<IndexingProgress | null>(null);
  const [availFilters, setAvailFilters] = useState<AvailableFilters | null>(null);
  const [folderIndex, setFolderIndex] = useState<FolderEntry[]>([]);
  const [folderFilterText, setFolderFilterText] = useState<string>("");
  const [folderPaneOpen, setFolderPaneOpen] = useState<boolean>(true);
  const [folderPaneW, setFolderPaneW] = useState<number>(236);
  const [inspectorW, setInspectorW] = useState<number>(410);
  const paneDragRef = useRef<{
    side: "l" | "r";
    startX: number;
    startW: number;
  } | null>(null);
  const [libraryModalOpen, setLibraryModalOpen] = useState<boolean>(false);

  const [results, setResults] = useState<SearchHit[]>([]);
  const [totalResults, setTotalResults] = useState<number>(0);
  const [searchSeq, setSearchSeq] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [loadingMore, setLoadingMore] = useState<boolean>(false);
  const [isSimilarityView, setIsSimilarityView] = useState<boolean>(false);
  // The last search left no results because it failed: the error toast says so, and the
  // empty list must not blame the query.
  const [searchFailed, setSearchFailed] = useState<boolean>(false);
  // What the similarity view is "similar to" (shown as a chip in the search bar).
  const [similarLabel, setSimilarLabel] = useState<string>("");
  // The query behind the current results ("" = browsing); drives the match column.
  const [committedQuery, setCommittedQuery] = useState<string>("");
  const [statusLabel, setStatusLabel] = useState<string>("");
  /** The Library's last error, shown as a toast (ErrorToast) until dismissed or replaced. */
  const [libError, setLibError] = useState<string | null>(null);
  /** "What failed: why" when the error says why. */
  const reportLibError = useCallback((what: string, err?: unknown) => {
    const why = err instanceof Error ? err.message.trim() : "";
    setLibError(why && why !== what ? `${what}: ${why}` : what);
  }, []);

  const [selectedIndex, setSelectedIndex] = useState<number>(0);
  const selectedIndexRef = useRef(0);
  selectedIndexRef.current = selectedIndex;
  const [tab, setTab] = useState<AppTab>("library");
  const [studio, setStudio] = useState<StudioSessions>({ current: null, undo: null });
  const studioRef = useRef<StudioSessions>(studio);
  studioRef.current = studio;
  const [studioStatus, setStudioStatus] = useState<Record<number, StudioStatus>>({});
  const studioStatusRef = useRef(studioStatus);
  studioStatusRef.current = studioStatus;
  const nextSessionIdRef = useRef<number>(1);
  /** The sound whose Download dialog is open over the Library. */
  const [downloadHit, setDownloadHit] = useState<SearchHit | null>(null);
  /** "Studio now holds …" with Undo, while the replaced session is still kept. */
  const [studioToast, setStudioToast] = useState<string | null>(null);
  const undoTimerRef = useRef<number>(0);
  const libraryScrollRef = useRef<number>(0);
  const [dropZone, setDropZone] = useState<"similar" | "edit" | null>(null);
  // Below the 960px breakpoint the inspector is a blocking overlay, so it
  // starts collapsed there -- the edge tab (or Enter) opens it explicitly.
  const [detailOpen, setDetailOpen] = useState<boolean>(
    () => window.innerWidth >= 960
  );

  const [playingFileId, setPlayingFileId] = useState<string | null>(null);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [currentTimeS, setCurrentTimeS] = useState<number>(0);
  const [startAtBestOffset, setStartAtBestOffset] = useState<boolean>(true);
  const [loopEnabled, setLoopEnabled] = useState<boolean>(false);

  const [isDraggingFile, setIsDraggingFile] = useState<boolean>(false);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const searchBoxWrapRef = useRef<HTMLDivElement | null>(null);
  const historyButtonRef = useRef<HTMLButtonElement | null>(null);
  const matchFileInputRef = useRef<HTMLInputElement | null>(null);
  const resultsListRef = useRef<HTMLDivElement | null>(null);
  const loadMoreSentinelRef = useRef<HTMLDivElement | null>(null);
  const rowRefs = useRef<(HTMLDivElement | null)[]>([]);
  const prevOkFilesRef = useRef<number>(0);
  const searchReqRef = useRef<number>(0);
  const searchAbortRef = useRef<AbortController | null>(null);
  const playSeqRef = useRef<number>(0);
  const skipNextAutoRefreshRef = useRef<boolean>(false);
  const nextOffsetRef = useRef<number>(0);
  const favPendingRef = useRef<Set<string>>(new Set());
  const userSearchReqRef = useRef<number>(0);
  const paginationFailedRef = useRef<boolean>(false);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  const committedSearchRef = useRef<{
    q: string;
    f: FilterState;
    s: SortMode;
  } | null>(null);
  const resultsRef = useRef<SearchHit[]>([]);
  const lastTimeRef = useRef<number>(-1);
  const filterTimerRef = useRef<number | null>(null);
  // In the similarity view the search box is empty; searches triggered from
  // sort/filters/folders keep the query of the results the user came from.
  const baseQuery = isSimilarityView
    ? committedSearchRef.current?.q ?? ""
    : query;

  useEffect(() => {
    resultsRef.current = results;
  }, [results]);

  useEffect(() => {
    if (compactDensity) {
      document.documentElement.setAttribute("data-density", "compact");
    } else {
      document.documentElement.removeAttribute("data-density");
    }
    try {
      localStorage.setItem(LS_DENSITY_KEY, compactDensity ? "compact" : "spacious");
    } catch {
      // ignore
    }
  }, [compactDensity]);

  const recordHistory = useCallback((q: string) => {
    const clean = q.trim();
    if (!clean) {
      return;
    }
    setHistory((prev) => {
      const next = [clean, ...prev.filter((item) => item !== clean)].slice(0, 15);
      try {
        localStorage.setItem(LS_HISTORY_KEY, JSON.stringify(next));
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  const runSearch = useCallback(
    async (
      qOverride?: string,
      filtersOverride?: FilterState,
      sortOverride?: SortMode,
      preserveView: boolean = false
    ) => {
      let q = qOverride !== undefined ? qOverride : query;
      let f = filtersOverride !== undefined ? filtersOverride : filters;
      let s = sortOverride !== undefined ? sortOverride : sort;
      if (preserveView) {
        // A user search in flight always wins over a poll refresh.
        if (userSearchReqRef.current !== 0) {
          return;
        }
        const committed = committedSearchRef.current;
        if (!committed) {
          return;
        }
        // A refresh replaces the loaded rows with one request of at most MAX_REFRESH_ROWS;
        // past that it would cut the list the user has scrolled through, so it waits for
        // the next search instead.
        if (resultsRef.current.length > MAX_REFRESH_ROWS) {
          return;
        }
        ({ q, f, s } = committed);
      }

      if (!preserveView && filterTimerRef.current !== null) {
        // A search the user starts now reads the current filters; a debounced filter search
        // still waiting would run after it with the query and sort it captured.
        window.clearTimeout(filterTimerRef.current);
        filterTimerRef.current = null;
      }
      const effectiveMode: SearchMode = !q.trim() ? "keyword_only" : "hybrid";
      const reqId = ++searchReqRef.current;
      searchAbortRef.current?.abort();
      const controller = new AbortController();
      searchAbortRef.current = controller;
      if (!preserveView) {
        userSearchReqRef.current = reqId;
        setLoading(true);
        setIsSimilarityView(false);
        // Leaving the similarity view: put the box back to the query we return to.
        setQuery((prev) => (prev === "" ? q : prev));
        setStatusLabel("");
      }
      try {
        const limit = preserveView
          ? Math.min(Math.max(PAGE_SIZE, resultsRef.current.length), MAX_REFRESH_ROWS)
          : PAGE_SIZE;
        const page = await searchSounds(
          q,
          effectiveMode,
          f,
          limit,
          0,
          s,
          controller.signal
        );
        if (reqId !== searchReqRef.current) {
          return;
        }
        // The sound selected now, not when the refresh was asked for (the user may have moved
        // on meanwhile): newly indexed files can move it, so it is found again by id.
        const selectedId = preserveView
          ? resultsRef.current[selectedIndexRef.current]?.file_id
          : undefined;
        setResults(page.results);
        setSearchFailed(false);
        setTotalResults(page.total);
        nextOffsetRef.current = page.offset + page.count;
        if (preserveView) {
          const at =
            selectedId === undefined
              ? -1
              : page.results.findIndex((h) => h.file_id === selectedId);
          setSelectedIndex((prev) =>
            at >= 0 ? at : Math.min(prev, Math.max(0, page.results.length - 1))
          );
        } else {
          committedSearchRef.current = { q, f, s };
          setCommittedQuery(q.trim());
          paginationFailedRef.current = false;
          setSearchSeq((seq) => seq + 1);
          setSelectedIndex(0);
          resultsListRef.current?.scrollTo({ top: 0 });
          if (q.trim()) {
            recordHistory(q);
          }
        }
      } catch (err) {
        // Keep the last good page on failure; committed params still match it.
        if (
          reqId === searchReqRef.current &&
          !preserveView &&
          !controller.signal.aborted
        ) {
          setSearchFailed(true);
          reportLibError("Search failed", err);
        }
      } finally {
        // A non-preserve request owns `loading` while it is the newest user
        // search, even if a similarity query superseded it in the meantime.
        if (!preserveView && userSearchReqRef.current === reqId) {
          userSearchReqRef.current = 0;
          setLoading(false);
        }
      }
    },
    [query, filters, sort, recordHistory]
  );

  // A search or similarity request waiting for the search model to load (ADR 0024).
  const modelWaiting = useModelWait(loading);

  const loadMoreResults = useCallback(async () => {
    if (
      loading ||
      loadingMore ||
      isSimilarityView ||
      paginationFailedRef.current ||
      results.length === 0 ||
      results.length >= totalResults
    ) {
      return;
    }
    const committed = committedSearchRef.current;
    if (!committed) {
      return;
    }
    const effectiveMode: SearchMode = !committed.q.trim()
      ? "keyword_only"
      : "hybrid";
    const reqId = searchReqRef.current;
    const offset = nextOffsetRef.current || results.length;
    setLoadingMore(true);
    try {
      const page = await searchSounds(
        committed.q,
        effectiveMode,
        committed.f,
        PAGE_SIZE,
        offset,
        committed.s
      );
      if (reqId !== searchReqRef.current) {
        return;
      }
      // count===0 despite total>offset means dedupe/removed files starved the
      // page; clamp to loaded rows so the sentinel stops re-firing.
      setTotalResults(
        page.count > 0 ? page.total : Math.min(page.total, results.length)
      );
      nextOffsetRef.current =
        page.count > 0 ? offset + page.count : Math.max(offset, page.total);
      if (page.results.length > 0) {
        setResults((prev) => {
          const seen = new Set(prev.map((h) => h.file_id));
          const appended = page.results.filter((h) => !seen.has(h.file_id));
          return [...prev, ...appended];
        });
      }
    } catch {
      // Suppress retries until the next fresh search — the sentinel would
      // otherwise re-fire every round trip on a persistent failure.
      if (reqId === searchReqRef.current) {
        paginationFailedRef.current = true;
      }
    } finally {
      setLoadingMore(false);
    }
  }, [loading, loadingMore, isSimilarityView, results.length, totalResults]);

  // Transient messages auto-clear; the "Similar to …" label belongs to the view.
  useEffect(() => {
    if (!statusLabel || isSimilarityView || loading) {
      return;
    }
    const timer = window.setTimeout(() => setStatusLabel(""), 5000);
    return () => window.clearTimeout(timer);
  }, [statusLabel, isSimilarityView, loading]);

  useEffect(() => {
    rowRefs.current.length = results.length;
  }, [results.length]);

  useEffect(() => {
    const sentinel = loadMoreSentinelRef.current;
    const rootEl = resultsListRef.current;
    if (
      !sentinel ||
      !rootEl ||
      isSimilarityView ||
      results.length === 0 ||
      results.length >= totalResults ||
      typeof IntersectionObserver === "undefined"
    ) {
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            loadMoreResults();
            break;
          }
        }
      },
      { root: rootEl, rootMargin: "0px 0px 320px 0px" }
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [loadMoreResults, isSimilarityView, results.length, totalResults]);

  const refreshLibraryState = useCallback(async () => {
    try {
      const lib = await fetchLibraryState();
      setLibraryFailures(0);
      setIsLocal(lib.is_local !== false);
      setRoots(lib.roots);
      setMissingRoots(lib.missing_roots ?? []);
      setStats(lib.stats);
      setIndexing(lib.indexing);

      const prevOk = prevOkFilesRef.current;
      const nextOk = lib.stats.ok_files;
      prevOkFilesRef.current = nextOk;

      if (nextOk !== prevOk) {
        const fromSave = skipNextAutoRefreshRef.current;
        skipNextAutoRefreshRef.current = false;
        fetchAvailableFilters().then(setAvailFilters).catch(() => {});
        fetchFolders().then(setFolderIndex).catch(() => {});
        if (prevOk === 0 && nextOk > 0) {
          runSearch();
        } else if (!fromSave && !isSimilarityView && !loading) {
          // Newly indexed files (mid-run or on the final batch as state returns to idle):
          // refresh results without resetting scroll/selection or writing the query to history.
          runSearch(undefined, undefined, undefined, true);
        }
      } else {
        skipNextAutoRefreshRef.current = false;
      }
      if (nextOk === 0) {
        // Invalidate in-flight search/pagination so a late response can't
        // repopulate cleared results.
        searchReqRef.current += 1;
        setResults((prev) => (prev.length ? [] : prev));
        setTotalResults(0);
      }
    } catch {
      // Transient poll errors are ignored; before the first answer they
      // keep the startup retry going.
      setLibraryFailures((n) => n + 1);
    }
  }, [runSearch, isSimilarityView, loading, setIsLocal]);

  useEffect(() => {
    refreshLibraryState();
    fetchAvailableFilters().then(setAvailFilters).catch(() => {});
    fetchFolders().then(setFolderIndex).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    refreshRef.current = refreshLibraryState;
  });

  // Until the backend has answered once (it may still be starting), keep asking;
  // otherwise the page would wait on a spinner forever.
  const awaitingBackend = stats === null;
  useEffect(() => {
    if (!awaitingBackend) {
      return;
    }
    const timer = window.setInterval(() => {
      void refreshRef.current();
      fetchAvailableFilters().then(setAvailFilters).catch(() => {});
      fetchFolders().then(setFolderIndex).catch(() => {});
    }, 1000);
    return () => window.clearInterval(timer);
  }, [awaitingBackend]);

  useEffect(() => {
    // Keyed only on indexing state so typing in the search box doesn't
    // keep re-arming the poll timer.
    if (indexing?.state !== "running") {
      return;
    }
    const timer = window.setInterval(() => {
      void refreshRef.current();
    }, 1200);
    return () => window.clearInterval(timer);
  }, [indexing?.state]);

  useEffect(() => {
    try {
      localStorage.setItem(LS_FILTERS_KEY, JSON.stringify(filters));
    } catch {
      // ignore
    }
  }, [filters]);

  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.loop = loopEnabled;
    }
  }, [loopEnabled]);

  // Playhead tracking while audio is actively playing; throttled to ~30fps so
  // the whole results list isn't reconciled every single frame.
  useEffect(() => {
    if (!isPlaying) {
      return;
    }
    let rafId = 0;
    let last = 0;
    const tick = (ts: number) => {
      if (audioRef.current && !audioRef.current.paused && ts - last > 33) {
        last = ts;
        const t = audioRef.current.currentTime;
        if (Math.abs(t - lastTimeRef.current) > 0.001) {
          lastTimeRef.current = t;
          setCurrentTimeS(t);
        }
      }
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [isPlaying]);

  const playHit = useCallback(
    (hit: SearchHit, explicitSeekS?: number) => {
      const audio = audioRef.current;
      if (!audio) {
        return;
      }

      const targetUrl = `/api/audio/${encodeURIComponent(hit.file_id)}`;
      const startOffset =
        explicitSeekS !== undefined
          ? explicitSeekS
          : startAtBestOffset
          ? hit.best_offset_s
          : 0;

      if (playingFileId === hit.file_id) {
        if (explicitSeekS === undefined) {
          if (!audio.paused) {
            playSeqRef.current += 1;
            audio.pause();
            setIsPlaying(false);
          } else {
            const seq = ++playSeqRef.current;
            audio
              .play()
              .then(() => {
                if (playSeqRef.current === seq) {
                  setIsPlaying(true);
                }
              })
              .catch(() => {
                if (playSeqRef.current === seq) {
                  setIsPlaying(false);
                }
              });
          }
          return;
        }
        // Scrub seek on the already-loaded file: move the playhead only,
        // never reassign src (would tear down and reload the stream).
        audio.currentTime = Math.max(0, startOffset);
        if (audio.paused) {
          const seq = ++playSeqRef.current;
          audio
            .play()
            .then(() => {
              if (playSeqRef.current === seq) {
                setIsPlaying(true);
              }
            })
            .catch(() => {
              if (playSeqRef.current === seq) {
                setIsPlaying(false);
              }
            });
        }
        return;
      }

      const seq = ++playSeqRef.current;
      setPlayingFileId(hit.file_id);
      audio.src = targetUrl;
      audio.loop = loopEnabled;
      audio.currentTime = Math.max(0, startOffset);
      audio
        .play()
        .then(() => {
          if (playSeqRef.current === seq) {
            setIsPlaying(true);
          }
        })
        .catch(() => {
          if (playSeqRef.current === seq) {
            setIsPlaying(false);
          }
        });
    },
    [playingFileId, startAtBestOffset, loopEnabled]
  );

  const tabRef = useRef<AppTab>(tab);
  tabRef.current = tab;

  /** Switch tabs. Playback stops: only the tab in front may play. */
  const switchTab = useCallback((next: AppTab) => {
    if (tabRef.current === next) {
      return;
    }
    if (tabRef.current === "library") {
      libraryScrollRef.current = resultsListRef.current?.scrollTop ?? 0;
      if (audioRef.current && !audioRef.current.paused) {
        audioRef.current.pause();
        setIsPlaying(false);
      }
    }
    tabRef.current = next;
    setTab(next);
  }, []);

  // A hidden list can lose its scroll offset; put it back when the Library returns.
  useLayoutEffect(() => {
    if (tab === "library" && resultsListRef.current) {
      resultsListRef.current.scrollTop = libraryScrollRef.current;
    }
  }, [tab]);

  /** Show the Undo toast and drop the held session when it runs out. */
  const offerUndo = useCallback((message: string) => {
    window.clearTimeout(undoTimerRef.current);
    setStudioToast(message);
    undoTimerRef.current = window.setTimeout(() => {
      setStudio((s) => (s.undo ? { ...s, undo: null } : s));
      setStudioToast(null);
    }, UNDO_WINDOW_MS);
  }, []);

  /**
   * Load a source into the Studio and switch to it. Unsaved work there is
   * replaced at once; a toast offers Undo for a few seconds.
   */
  const openInStudio = useCallback(
    (source: StudioSource, how: "open" | "replace" = "open") => {
      const { current } = studioRef.current;
      if (
        source.kind === "library" &&
        current?.source.kind === "library" &&
        current.source.hit.file_id === source.hit.file_id
      ) {
        switchTab("studio");
        return;
      }
      const prevStatus = current ? studioStatusRef.current[current.id] : undefined;
      const keepForUndo = current !== null && prevStatus?.dirty === true;
      const session: StudioSession = { id: nextSessionIdRef.current++, source };
      const name = sourceFilename(source);
      if (keepForUndo && prevStatus) {
        setStudio({ current: session, undo: current });
        offerUndo(
          how === "replace"
            ? `Studio now holds ${name}. ${prevStatus.name} and its edits were replaced.`
            : `Studio now holds ${name}.`
        );
      } else if (studioRef.current.undo) {
        // Replacing clean work while Undo is offered: Undo still brings back
        // the work that was replaced before, with a fresh window.
        setStudio((s) => ({ ...s, current: session }));
        offerUndo(`Studio now holds ${name}.`);
      } else {
        window.clearTimeout(undoTimerRef.current);
        setStudio({ current: session, undo: null });
        setStudioToast(null);
      }
      switchTab("studio");
    },
    [switchTab, offerUndo]
  );

  /** Undo swaps back: work done meanwhile in the newer file is held in turn, not dropped. */
  const undoStudioReplace = useCallback(() => {
    const { current, undo } = studioRef.current;
    if (!undo) {
      return;
    }
    const currentStatus = current ? studioStatusRef.current[current.id] : undefined;
    const backName = studioStatusRef.current[undo.id]?.name ?? sourceFilename(undo.source);
    if (current && currentStatus?.dirty) {
      setStudio({ current: undo, undo: current });
      offerUndo(`Studio holds ${backName} again.`);
    } else {
      window.clearTimeout(undoTimerRef.current);
      setStudio({ current: undo, undo: null });
      setStudioToast(null);
    }
    switchTab("studio");
  }, [switchTab, offerUndo]);

  useEffect(() => () => window.clearTimeout(undoTimerRef.current), []);

  const reportStudioStatus = useCallback((id: number, status: StudioStatus) => {
    setStudioStatus((prev) => {
      const old = prev[id];
      if (old &&
        old.name === status.name &&
        old.dirty === status.dirty &&
        old.playing === status.playing) {
        return prev;
      }
      return { ...prev, [id]: status };
    });
  }, []);

  // Forget the status of sessions that are gone.
  useEffect(() => {
    const live = new Set([studio.current?.id, studio.undo?.id]);
    setStudioStatus((prev) => {
      const ids = Object.keys(prev).map(Number);
      if (ids.every((id) => live.has(id))) {
        return prev;
      }
      const next: Record<number, StudioStatus> = {};
      for (const id of ids) {
        if (live.has(id)) {
          next[id] = prev[id];
        }
      }
      return next;
    });
  }, [studio]);

  // Closing the page with Studio work still held asks first (Undo is short-lived).
  useEffect(() => {
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      const { current, undo } = studioRef.current;
      const held =
        undo !== null ||
        (current !== null && studioStatusRef.current[current.id]?.dirty === true);
      if (held) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, []);

  // Alt+1 / Alt+2 switch tabs from anywhere, unless a dialog is in front.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) {
        return;
      }
      const next: AppTab | null =
        e.code === "Digit1" ? "library" : e.code === "Digit2" ? "studio" : null;
      if (!next) {
        return;
      }
      e.preventDefault();
      if (
        e.repeat ||
        document.querySelector(".sfx-tabpanel:not([hidden]) [aria-modal='true']")
      ) {
        return;
      }
      switchTab(next);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [switchTab]);

  // The empty Studio has no save target; Ctrl/Cmd+S still must not open Save Page.
  useEffect(() => {
    if (tab !== "studio" || studio.current) {
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "s") {
        e.preventDefault();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tab, studio]);

  /** "Edit in Studio" for a result row. */
  const editInStudio = useCallback(
    (idx: number) => {
      setSelectedIndex(idx);
      const hit = resultsRef.current[idx];
      if (hit) {
        openInStudio({ kind: "library", hit });
      }
    },
    [openInStudio]
  );

  // Close the recent-searches menu when clicking or focusing outside the search box.
  useEffect(() => {
    if (!showHistory) {
      return;
    }
    const closeIfOutside = (target: EventTarget | null) => {
      if (
        searchBoxWrapRef.current &&
        target instanceof Node &&
        !searchBoxWrapRef.current.contains(target)
      ) {
        setShowHistory(false);
      }
    };
    const onMouseDown = (e: MouseEvent) => closeIfOutside(e.target);
    const onFocusIn = (e: FocusEvent) => closeIfOutside(e.target);
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("focusin", onFocusIn);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("focusin", onFocusIn);
    };
  }, [showHistory]);

  // Keyboard navigation
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (tab !== "library") {
        return;
      }
      if (libraryModalOpen) {
        if (e.key === "Escape") {
          setLibraryModalOpen(false);
        }
        return;
      }
      if (downloadHit) {
        // The Download dialog owns the keyboard (it handles Tab and Escape itself).
        return;
      }

      const targetEl = e.target as HTMLElement | null;
      const tag = targetEl?.tagName?.toLowerCase();
      if (
        tag === "input" ||
        tag === "textarea" ||
        tag === "select" ||
        targetEl?.isContentEditable
      ) {
        if (e.key === "Escape") {
          targetEl?.blur();
        }
        return;
      }
      // Space/Enter on a focused control must activate it natively, not the app.
      // (Row buttons blur after a mouse click, so lingering focus never lands here.)
      const onControl = !!targetEl?.closest?.(
        "button, a, summary, [role='button'], [role='option'], [role='menuitem'], [role='switch'], [role='checkbox']"
      );
      if (onControl && (e.key === " " || e.key === "Enter")) {
        return;
      }

      if (e.key === "Escape") {
        // Not inside an input (handled above); an open dropdown or history menu owns Escape.
        if (showHistory) {
          // Focus on a menu item would be lost with the menu: back to the menu's button.
          if (targetEl?.closest(".sfx-history-menu")) {
            historyButtonRef.current?.focus();
          }
          setShowHistory(false);
        } else if (!document.querySelector(".ds-select-pop")) {
          setDetailOpen(false);
        }
        return;
      }

      // Browser chords stay the browser's (Keyboard Contract global principle).
      if (e.ctrlKey || e.metaKey || e.altKey) {
        return;
      }

      // An open DsSelect owns the arrow keys.
      if (
        (e.key === "ArrowDown" || e.key === "ArrowUp") &&
        document.querySelector(".ds-select-pop")
      ) {
        return;
      }

      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (results.length === 0) {
          return;
        }
        const next = Math.min(results.length - 1, Math.max(0, selectedIndex + 1));
        setSelectedIndex(next);
        rowRefs.current[next]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (results.length === 0) {
          return;
        }
        const next = Math.max(0, selectedIndex - 1);
        setSelectedIndex(next);
        rowRefs.current[next]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === " ") {
        e.preventDefault();
        if (e.repeat) {
          return;
        }
        const currentHit = results[selectedIndex];
        if (currentHit) {
          playHit(currentHit);
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (e.repeat) {
          return;
        }
        if (results[selectedIndex]) {
          setDetailOpen((prev) => !prev);
        }
      } else if ((e.key === "e" || e.key === "E") && !e.repeat) {
        e.preventDefault();
        if (results[selectedIndex]) {
          editInStudio(selectedIndex);
        }
      } else if ((e.key === "r" || e.key === "R") && !e.repeat) {
        e.preventDefault();
        const currentHit = results[selectedIndex];
        if (currentHit && isLocal) {
          revealInExplorer(currentHit.file_id).catch(() =>
            reportLibError("Show in Explorer failed")
          );
        }
      } else if ((e.key === "f" || e.key === "F") && !e.repeat) {
        e.preventDefault();
        const currentHit = results[selectedIndex];
        if (currentHit && isLocal) {
          void toggleFavoriteFile(currentHit);
        }
      } else if (e.key === "/") {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    results,
    selectedIndex,
    playHit,
    libraryModalOpen,
    downloadHit,
    showHistory,
    tab,
    editInStudio,
    isLocal,
  ]);

  const handleAddRoot = async (path: string) => {
    await addLibraryRoot(path);
    await refreshLibraryState();
  };

  const handleBrowseAndAddRoot = async () => {
    const picked = await pickNativeFolder();
    if (picked) {
      await handleAddRoot(picked);
    }
  };

  const handleRemoveRoot = async (path: string) => {
    try {
      await removeLibraryRoot(path);
    } catch (err) {
      reportLibError("Remove folder failed", err);
      return;
    }
    // The folder is gone; a failed read of the new state is left to the regular refresh.
    const res = await fetchLibraryState().catch(() => null);
    if (res) {
      setRoots(res.roots);
      setMissingRoots(res.missing_roots ?? []);
      setStats(res.stats);
      setIndexing(res.indexing);
      prevOkFilesRef.current = res.stats.ok_files;
    } else {
      void refreshLibraryState();
    }
    const libraryEmpty = res?.stats.ok_files === 0;

    const underRemoved = (p: string) => isInFolder(p, path);

    const prunedFolders = filters.folders.filter((fd) => !underRemoved(fd));
    const nextFilters =
      prunedFolders.length !== filters.folders.length
        ? { ...filters, folders: prunedFolders }
        : filters;
    if (nextFilters !== filters) {
      setFilters(nextFilters);
    }

    const playing = resultsRef.current.find((r) => r.file_id === playingFileId);
    if (libraryEmpty || (playing && underRemoved(playing.path))) {
      playSeqRef.current += 1;
      if (audioRef.current && !audioRef.current.paused) {
        audioRef.current.pause();
      }
      setIsPlaying(false);
      setPlayingFileId(null);
    }

    fetchAvailableFilters().then(setAvailFilters).catch(() => {});
    fetchFolders().then(setFolderIndex).catch(() => {});

    if (libraryEmpty) {
      searchReqRef.current += 1;
      searchAbortRef.current?.abort();
      setResults([]);
      setTotalResults(0);
      setIsSimilarityView(false);
    } else {
      // Re-run the committed search with removed-root folders pruned.
      const committed = committedSearchRef.current;
      const committedFilters = committed
        ? {
            ...committed.f,
            folders: committed.f.folders.filter((fd) => !underRemoved(fd)),
          }
        : nextFilters;
      runSearch(committed?.q, committedFilters, committed?.s);
    }
  };

  const handleRescan = async (reindex: boolean) => {
    try {
      await rescanLibrary(reindex);
      void refreshLibraryState();
    } catch (err) {
      reportLibError("Scan failed", err);
    }
  };

  const showSimilarResults = (label: string) => {
    setIsSimilarityView(true);
    setSimilarLabel(label);
    // The box shows only the chip; the previous query is restored on exit.
    setQuery("");
    setSearchSeq((s) => s + 1);
    setSelectedIndex(0);
    resultsListRef.current?.scrollTo({ top: 0 });
    setStatusLabel("");
  };

  const exitSimilarity = () => {
    const committed = committedSearchRef.current;
    setStatusLabel("");
    void runSearch(committed?.q ?? "", committed?.f, committed?.s);
  };

  const handleFindSimilarFile = async (fileId: string, filename?: string) => {
    const reqId = ++searchReqRef.current;
    userSearchReqRef.current = reqId;
    searchAbortRef.current?.abort();
    const controller = new AbortController();
    searchAbortRef.current = controller;
    setLoading(true);
    try {
      const hits = await findSimilarById(fileId, 40, controller.signal);
      if (reqId !== searchReqRef.current) {
        return;
      }
      setResults(hits);
      setSearchFailed(false);
      setTotalResults(hits.length);
      showSimilarResults(`Similar to ${filename ?? fileId.slice(0, 8)}`);
    } catch (err) {
      if (reqId === searchReqRef.current && !controller.signal.aborted) {
        setSearchFailed(true);
        reportLibError("Similarity search failed", err);
      }
    } finally {
      if (userSearchReqRef.current === reqId) {
        userSearchReqRef.current = 0;
        setLoading(false);
      }
    }
  };

  const handleDropFile = async (file: File) => {
    const reqId = ++searchReqRef.current;
    userSearchReqRef.current = reqId;
    searchAbortRef.current?.abort();
    const controller = new AbortController();
    searchAbortRef.current = controller;
    setLoading(true);
    setStatusLabel(`Finding sounds similar to '${file.name}'`);
    try {
      const hits = await findSimilarByUpload(file, 40, controller.signal);
      if (reqId !== searchReqRef.current) {
        return;
      }
      setResults(hits);
      setSearchFailed(false);
      setTotalResults(hits.length);
      showSimilarResults(`Similar to ${file.name}`);
    } catch (err) {
      if (reqId === searchReqRef.current && !controller.signal.aborted) {
        setSearchFailed(true);
        reportLibError("Upload failed", err);
      }
    } finally {
      if (userSearchReqRef.current === reqId) {
        userSearchReqRef.current = 0;
        setLoading(false);
      }
    }
  };

  const handleRevealRow = async (e: React.MouseEvent, hit: SearchHit) => {
    e.stopPropagation();
    try {
      await revealInExplorer(hit.file_id);
    } catch {
      reportLibError(`Show in Explorer failed: ${hit.filename}`);
    }
  };

  const toggleFolderFilter = useCallback(
    (path: string) => {
      const normPath = folderPath(path);
      const sel = new Set(filters.folders);
      if (sel.has(normPath)) {
        sel.delete(normPath);
      } else {
        sel.add(normPath);
        const lowerPrefix = normPath.toLowerCase() + "/";
        for (const p of [...sel]) {
          if (p !== normPath && p.toLowerCase().startsWith(lowerPrefix)) {
            sel.delete(p);
          }
        }
      }
      const next = { ...filters, folders: [...sel].sort() };
      setFilters(next);
      runSearch(baseQuery, next, sort);
    },
    [filters, baseQuery, sort, runSearch]
  );

  const clearFolderFilters = useCallback(() => {
    const next = { ...filters, folders: [] };
    setFilters(next);
    runSearch(baseQuery, next, sort);
  }, [filters, baseQuery, sort, runSearch]);

  // Filters apply as soon as they change; typed numbers wait for a pause.
  const changeFilters = (patch: Partial<FilterState>, debounced = false) => {
    const next = { ...filters, ...patch };
    setFilters(next);
    if (filterTimerRef.current !== null) {
      window.clearTimeout(filterTimerRef.current);
      filterTimerRef.current = null;
    }
    if (debounced) {
      filterTimerRef.current = window.setTimeout(() => {
        filterTimerRef.current = null;
        void runSearch(baseQuery, next, sort);
      }, 400);
    } else {
      void runSearch(baseQuery, next, sort);
    }
  };

  useEffect(
    () => () => {
      if (filterTimerRef.current !== null) {
        window.clearTimeout(filterTimerRef.current);
      }
    },
    []
  );

  const handlePaneDragDown =
    (side: "l" | "r") => (e: React.PointerEvent<HTMLDivElement>) => {
      e.preventDefault();
      e.currentTarget.setPointerCapture(e.pointerId);
      e.currentTarget.classList.add("dragging");
      document.body.classList.add("sfx-resizing-x");
      paneDragRef.current = {
        side,
        startX: e.clientX,
        startW: side === "l" ? folderPaneW : inspectorW,
      };
    };

  const handlePaneDragMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = paneDragRef.current;
    if (!d) {
      return;
    }
    const dx = e.clientX - d.startX;
    if (d.side === "l") {
      setFolderPaneW(Math.min(480, Math.max(220, d.startW + dx)));
    } else {
      setInspectorW(Math.min(720, Math.max(300, d.startW - dx)));
    }
  };

  const handlePaneDragUp = (e: React.PointerEvent<HTMLDivElement>) => {
    paneDragRef.current = null;
    e.currentTarget.classList.remove("dragging");
    document.body.classList.remove("sfx-resizing-x");
  };

  useEffect(() => {
    return () => {
      document.body.classList.remove("sfx-resizing-x");
      searchAbortRef.current?.abort();
    };
  }, []);

  const toggleFavoriteFile = async (hit: SearchHit) => {
    if (favPendingRef.current.has(hit.file_id)) {
      return;
    }
    favPendingRef.current.add(hit.file_id);
    try {
      const updated = await setFavorite(hit.file_id, !hit.favorite);
      handleUserUpdated(
        hit.file_id,
        updated.favorite,
        updated.user_tags,
        updated.note
      );
    } catch (err) {
      reportLibError("Favorite update failed", err);
    } finally {
      favPendingRef.current.delete(hit.file_id);
    }
  };

  const handleToggleFavoriteRow = async (
    e: React.MouseEvent,
    hit: SearchHit
  ) => {
    e.stopPropagation();
    await toggleFavoriteFile(hit);
  };

  // Stable action bundle for memoized rows; always delegates to the latest
  // handlers so rows don't re-render when those closures change.
  const rowHandlersRef = useRef<RowActions | null>(null);
  rowHandlersRef.current = {
    select: setSelectedIndex,
    play: playHit,
    openDetail: () => setDetailOpen(true),
    edit: editInStudio,
    reveal: handleRevealRow,
    similar: handleFindSimilarFile,
    favorite: handleToggleFavoriteRow,
    dragEnd: () => {
      setIsDraggingFile(false);
      setDropZone(null);
    },
  };
  const rowActions = useMemo<RowActions>(
    () => ({
      select: (i) => rowHandlersRef.current?.select(i),
      play: (h, t) => rowHandlersRef.current?.play(h, t),
      openDetail: () => rowHandlersRef.current?.openDetail(),
      edit: (i) => rowHandlersRef.current?.edit(i),
      reveal: (e, h) => rowHandlersRef.current?.reveal(e, h),
      similar: (id, n) => rowHandlersRef.current?.similar(id, n),
      favorite: (e, h) => rowHandlersRef.current?.favorite(e, h),
      dragEnd: () => rowHandlersRef.current?.dragEnd(),
    }),
    []
  );

  const handleUserUpdated = (
    fileId: string,
    favorite: boolean,
    userTags: string[],
    note: string
  ) => {
    const before = resultsRef.current.find((h) => h.file_id === fileId);
    setResults((prev) =>
      prev.map((h) =>
        h.file_id === fileId
          ? { ...h, favorite, user_tags: userTags, note }
          : h
      )
    );
    // Only the tag list can change here, and listing the filters reads the whole library:
    // ask again only when the tags changed.
    const tagKey = (tags: string[]) =>
      tags.map((t) => t.toLowerCase()).sort().join("\n");
    if (!before || tagKey(before.user_tags ?? []) !== tagKey(userTags)) {
      fetchAvailableFilters().then(setAvailFilters).catch(() => {});
    }
  };

  const handleSavedToLibrary = useCallback(
    (newHit: SearchHit) => {
      const known = resultsRef.current.some((h) => h.file_id === newHit.file_id);
      if (known) {
        invalidatePeaks(newHit.file_id);
        dragFileCache.delete(newHit.file_id);
      }
      setResults((prev) => {
        const existingIdx = prev.findIndex((h) => h.file_id === newHit.file_id);
        if (existingIdx >= 0) {
          const next = [...prev];
          next[existingIdx] = newHit;
          return next;
        }
        return [newHit, ...prev];
      });
      if (!known) {
        setTotalResults((prev) => prev + 1);
        // The Library keeps its own selection: it moves down with the row.
        if (resultsRef.current.length > 0) {
          setSelectedIndex((i) => i + 1);
        }
      }
      skipNextAutoRefreshRef.current = true;
      void refreshRef.current();
    },
    []
  );

  const hasIndexedFiles = (stats?.ok_files || 0) > 0;
  const isIndexing = indexing?.state === "running";
  const doneFiles = (indexing?.indexed_ok || 0) + (indexing?.indexed_errors || 0);
  const totalToIndex = indexing?.to_index_count || 0;
  const progressPct =
    totalToIndex > 0
      ? Math.min(100, Math.round((doneFiles / totalToIndex) * 100))
      : 0;
  const selectedHit = results[selectedIndex] || null;
  const currentStatus = studio.current ? studioStatus[studio.current.id] : undefined;
  // One stream plays at a time: the library's player or the Studio session in front.
  const soundPlaying = isPlaying || Boolean(currentStatus?.playing);
  const playingHit = results.find((r) => r.file_id === playingFileId) || null;
  const activeFilterCount = [
    filters.minDuration,
    filters.maxDuration,
    filters.minLufs,
    filters.maxLufs,
    filters.format,
    filters.minLoopScore,
    isLocal ? filters.userTag : "",
    isLocal && filters.favoritesOnly ? "fav" : "",
    filters.folders.length ? "folders" : "",
  ].filter(Boolean).length;

  return (
    <div
      className="sfx-shell"
      onDragOver={(e) => {
        const types = Array.from(e.dataTransfer?.types ?? []);
        const isAudioDrag =
          types.includes("Files") ||
          types.includes("application/x-featherfoley-file-id");
        if (!isAudioDrag) {
          return;
        }
        e.preventDefault();
        if (hasIndexedFiles && tabRef.current === "library") {
          setIsDraggingFile(true);
        }
      }}
      onDragLeave={(e) => {
        if (e.currentTarget.contains(e.relatedTarget as Node)) {
          return;
        }
        setIsDraggingFile(false);
        setDropZone(null);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setIsDraggingFile(false);
        setDropZone(null);
        if (!hasIndexedFiles || tabRef.current !== "library") {
          return;
        }
        const selfFileId = e.dataTransfer.getData(
          "application/x-featherfoley-file-id"
        );
        if (selfFileId) {
          void handleFindSimilarFile(
            selfFileId,
            resultsRef.current.find((h) => h.file_id === selfFileId)?.filename
          );
          return;
        }
        const f = e.dataTransfer.files?.[0];
        if (f) {
          handleDropFile(f);
          return;
        }
        const uri =
          e.dataTransfer.getData("text/uri-list") ||
          e.dataTransfer.getData("text/plain");
        try {
          const u = new URL(uri);
          if (
            u.origin === window.location.origin &&
            u.pathname.startsWith("/api/audio/")
          ) {
            void fetch(u)
              .then((res) => (res.ok ? res.blob() : Promise.reject(res)))
              .then((blob) =>
                handleDropFile(
                  new File([blob], "dropped-audio", {
                    type: blob.type || "application/octet-stream",
                  })
                )
              )
              .catch(() => reportLibError("Drop failed", new Error("The audio could not be loaded")));
          }
        } catch {
          // not a URL payload — nothing to do
        }
      }}
    >
      {/* Shared HTML5 audio element */}
      <audio
        ref={audioRef}
        onTimeUpdate={(e) => {
          const t = e.currentTarget.currentTime;
          lastTimeRef.current = t;
          setCurrentTimeS(t);
        }}
        onEnded={() => setIsPlaying(false)}
        onPause={() => setIsPlaying(false)}
        onPlay={() => setIsPlaying(true)}
        onError={() => {
          setIsPlaying(false);
          setPlayingFileId(null);
          reportLibError("Audio playback failed");
        }}
      />

      <nav className="sfx-appbar" aria-label="Sections">
        <div className="sfx-brand">
          {/* Lights in the live-signal colour while any sound plays, like a signal LED. */}
          <div className={`sfx-brand-mark${soundPlaying ? " is-live" : ""}`}>
            <Volume2 size={15} />
          </div>
          <span className="sfx-brand-title">FeatherFoley</span>
          {hasIndexedFiles && stats && (
            <span className="sfx-brand-count ds-tnum">
              {`${stats.ok_files.toLocaleString()} sounds`}
            </span>
          )}
        </div>
        <div className="ds-tabs sfx-apptabs" role="tablist" aria-label="Sections">
          <button
            type="button"
            role="tab"
            id="sfx-tab-library"
            aria-selected={tab === "library"}
            aria-controls="sfx-panel-library"
            className={`ds-tab ${tab === "library" ? "active" : ""}`}
            title="Library (Alt+1)"
            onClick={(e) => {
              if (e.detail > 0) {
                e.currentTarget.blur();
              }
              switchTab("library");
            }}
          >
            Library
          </button>
          <button
            type="button"
            role="tab"
            id="sfx-tab-studio"
            aria-selected={tab === "studio"}
            aria-controls="sfx-panel-studio"
            className={`ds-tab ${tab === "studio" ? "active" : ""}`}
            title="Studio (Alt+2)"
            onClick={(e) => {
              if (e.detail > 0) {
                e.currentTarget.blur();
              }
              switchTab("studio");
            }}
          >
            Studio
            {currentStatus && (
              <span className="sfx-apptab-file" title={currentStatus.name}>
                {currentStatus.name}
              </span>
            )}
            {currentStatus?.dirty && (
              <span className="sfx-apptab-dot" aria-label="has edits" />
            )}
          </button>
        </div>
      </nav>

      <div
        className="sfx-tabpanel"
        role="tabpanel"
        id="sfx-panel-library"
        aria-labelledby="sfx-tab-library"
        hidden={tab !== "library"}
      >

      {/* Drop targets while a file is dragged over the library. A drop
          outside "Edit in Studio" falls through to the shell: find similar. */}
      {isDraggingFile && (
        <div className="ds-scrim sfx-drop-scrim">
          <div className="sfx-drop-zones">
            <div
              className={`sfx-drop-zone ${dropZone === "similar" ? "over" : ""}`}
              onDragOver={() => setDropZone("similar")}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node)) {
                  setDropZone((prev) => (prev === "similar" ? null : prev));
                }
              }}
            >
              <Sparkles size={22} />
              <div className="sfx-drop-zone-title">Find similar sounds</div>
            </div>
            <div
              className={`sfx-drop-zone ${dropZone === "edit" ? "over" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDropZone("edit");
              }}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node)) {
                  setDropZone((prev) => (prev === "edit" ? null : prev));
                }
              }}
              onDrop={(e) => {
                e.preventDefault();
                e.stopPropagation();
                setIsDraggingFile(false);
                setDropZone(null);
                const selfId = e.dataTransfer.getData(
                  "application/x-featherfoley-file-id"
                );
                if (selfId) {
                  const idx = resultsRef.current.findIndex(
                    (h) => h.file_id === selfId
                  );
                  if (idx >= 0) {
                    editInStudio(idx);
                  }
                  return;
                }
                const f = e.dataTransfer.files?.[0];
                if (f) {
                  openInStudio({ kind: "file", file: f });
                }
              }}
            >
              <Sliders size={22} />
              <div className="sfx-drop-zone-title">Edit in Studio</div>
            </div>
          </div>
        </div>
      )}

      {downloadHit && (
        <LibraryDownloadDialog
          hit={downloadHit}
          onClose={() => setDownloadHit(null)}
          onError={(msg) => reportLibError(msg)}
        />
      )}

      {/* Library Folder Management Modal */}
      <LibraryModal
        open={libraryModalOpen}
        roots={roots}
        stats={stats}
        indexing={indexing}
        onClose={() => setLibraryModalOpen(false)}
        onAddRoot={handleAddRoot}
        onBrowseRoot={handleBrowseAndAddRoot}
        onRemoveRoot={handleRemoveRoot}
        onRescan={handleRescan}
      />

          {/* Top bar: brand, playback options, folders. Search row only once there is something to search. */}
          {/* Nothing to search yet (first run, startup): the setup is the whole tab, as the
              Studio's empty state is; the folder actions live in it. */}
          {hasIndexedFiles && (
          <header className="sfx-toolbar">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setShowHistory(false);
                  if (isSimilarityView && !query.trim()) {
                    exitSimilarity();
                    return;
                  }
                  runSearch();
                }}
                className="sfx-command-row"
              >
                <div ref={searchBoxWrapRef} className="sfx-search-box-wrap">
                  <div className="sfx-search-hero-box">
                    <Search size={17} className="sfx-search-hero-icon" />
                    {isSimilarityView && similarLabel && (
                      <span className="sfx-similar-chip">
                        <span className="sfx-similar-chip-label" title={similarLabel}>
                          {similarLabel}
                        </span>
                        <button
                          type="button"
                          className="sfx-similar-chip-x"
                          aria-label="Exit similarity view"
                          title="Back to the previous results"
                          onClick={exitSimilarity}
                        >
                          <X size={13} />
                        </button>
                      </span>
                    )}
                    <input
                      ref={searchInputRef}
                      type="text"
                      aria-label="Search sounds"
                      value={query}
                      onFocus={() => {
                        setShowHistory(true);
                      }}
                      onChange={(e) => setQuery(e.target.value)}
                      placeholder={isSimilarityView && similarLabel ? "" : "Search sounds"}
                      className="sfx-search-hero-input"
                    />
                    {extractQueryTokens(query).map((tok, idx) => (
                      <span
                        key={`${tok}-${idx}`}
                        className="ds-badge ds-badge-accent ds-tnum"
                        style={{ flexShrink: 0 }}
                        title="Active inline query filter"
                      >
                        {tok}
                      </span>
                    ))}
                    {query && (
                      <button
                        type="button"
                        className="sfx-icon-btn"
                        aria-label="Clear search"
                        title="Clear search"
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => {
                          setQuery("");
                          searchInputRef.current?.focus();
                        }}
                      >
                        <X size={14} />
                      </button>
                    )}
                    {!query && (
                      <kbd
                        className="sfx-kbd"
                        title="Press / anywhere to focus search"
                        style={{ flexShrink: 0 }}
                      >
                        /
                      </kbd>
                    )}
                    {history.length > 0 && (
                      <button
                        type="button"
                        onClick={() => {
                          setShowHistory((prev) => !prev);
                        }}
                        ref={historyButtonRef}
                        className="sfx-icon-btn"
                        aria-label="Recent searches"
                        title="Recent searches"
                      >
                        <History size={14} />
                      </button>
                    )}
                  </div>

                  {showHistory && history.length > 0 && (
                    <div
                      className="ds-menu sfx-history-menu"
                      style={{
                        position: "absolute",
                        left: 0,
                        right: 0,
                        top: "calc(100% + 6px)",
                        zIndex: 50,
                      }}
                    >
                      <div className="ds-menu-header">Recent searches</div>
                      {history.map((hItem) => (
                        <button
                          key={hItem}
                          type="button"
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => {
                            setQuery(hItem);
                            setShowHistory(false);
                            runSearch(hItem);
                          }}
                          className="ds-menu-item"
                        >
                          <Clock size={13} />
                          <span className="l">{hItem}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="sfx-command-actions">
                  <DsSelect
                    value={sort}
                    width={154}
                    height="var(--control-height-lg)"
                    ariaLabel="Sort order"
                    options={[
                      { value: "relevance", label: "Sort: Relevance" },
                      { value: "name_asc", label: "Name (A–Z)" },
                      { value: "name_desc", label: "Name (Z–A)" },
                      { value: "duration_asc", label: "Shortest first" },
                      { value: "duration_desc", label: "Longest first" },
                      { value: "lufs_desc", label: "Loudest first" },
                      { value: "lufs_asc", label: "Quietest first" },
                    ]}
                    onChange={(val) => {
                      const nextSort = val as SortMode;
                      setSort(nextSort);
                      runSearch(baseQuery, filters, nextSort);
                    }}
                  />

                  {/* Not disabled while searching: Enter in the box must still start a new
                      search (a disabled default button blocks implicit submission), and a new
                      search supersedes the one in flight. */}
                  <button
                    type="submit"
                    aria-busy={loading}
                    className="ds-btn ds-btn-primary sfx-btn-lg"
                  >
                    <Search size={15} />
                    {loading ? "Searching" : "Search"}
                  </button>

                  <button
                    type="button"
                    onClick={() => setShowFilters((prev) => !prev)}
                    className={`ds-btn sfx-btn-lg ${
                      showFilters || activeFilterCount > 0
                        ? "ds-btn-secondary"
                        : "ds-btn-ghost"
                    }`}
                  >
                    <Filter size={14} />
                    Filters
                    {activeFilterCount > 0 && (
                      <span className="ds-badge ds-badge-accent ds-tnum">
                        {activeFilterCount}
                      </span>
                    )}
                  </button>

                  <button
                    type="button"
                    className="ds-btn ds-btn-secondary sfx-btn-lg"
                    title="Upload or drop a reference audio file to find similar sounds"
                    onClick={() => matchFileInputRef.current?.click()}
                  >
                    <Upload size={14} />
                    Match audio
                  </button>
                  <input
                    ref={matchFileInputRef}
                    type="file"
                    accept="audio/*"
                    style={{ display: "none" }}
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      e.target.value = "";
                      if (f) {
                        handleDropFile(f);
                      }
                    }}
                  />
                  {isLocal && (
                    <>
                      <div className="sfx-divider-v" />
                      <button
                        type="button"
                        onClick={() => setLibraryModalOpen(true)}
                        className="ds-btn ds-btn-secondary sfx-btn-lg"
                        title="Manage your library folders"
                      >
                        <FolderOpen size={14} />
                        {roots.length > 0 ? `Folders (${roots.length})` : "Folders"}
                      </button>

                    </>
                  )}
                </div>
              </form>

            {/* Collapsible filter drawer: changes apply immediately */}
            {showFilters && (
              <div className="sfx-filter-drawer">
                <div className="sfx-filter-grid">
                  <div className="ds-input-field">
                    <label className="ds-microlabel">Duration (s)</label>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <div className="ds-input-box" style={{ width: 76 }}>
                        <input
                          type="number"
                          step="0.5"
                          aria-label="Minimum duration"
                          placeholder="Min"
                          value={filters.minDuration}
                          onChange={(e) =>
                            changeFilters({ minDuration: e.target.value }, true)
                          }
                          className="ds-input ds-tnum"
                        />
                      </div>
                      <span style={{ color: "var(--text-tertiary)" }}>–</span>
                      <div className="ds-input-box" style={{ width: 76 }}>
                        <input
                          type="number"
                          step="0.5"
                          aria-label="Maximum duration"
                          placeholder="Max"
                          value={filters.maxDuration}
                          onChange={(e) =>
                            changeFilters({ maxDuration: e.target.value }, true)
                          }
                          className="ds-input ds-tnum"
                        />
                      </div>
                    </div>
                  </div>

                  <div className="ds-input-field">
                    <label className="ds-microlabel">Loudness (LUFS)</label>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <div className="ds-input-box" style={{ width: 76 }}>
                        <input
                          type="number"
                          step="1"
                          aria-label="Minimum loudness"
                          placeholder="Min"
                          value={filters.minLufs}
                          onChange={(e) =>
                            changeFilters({ minLufs: e.target.value }, true)
                          }
                          className="ds-input ds-tnum"
                        />
                      </div>
                      <span style={{ color: "var(--text-tertiary)" }}>–</span>
                      <div className="ds-input-box" style={{ width: 76 }}>
                        <input
                          type="number"
                          step="1"
                          aria-label="Maximum loudness"
                          placeholder="Max"
                          value={filters.maxLufs}
                          onChange={(e) =>
                            changeFilters({ maxLufs: e.target.value }, true)
                          }
                          className="ds-input ds-tnum"
                        />
                      </div>
                    </div>
                  </div>

                  <div className="ds-input-field">
                    <label className="ds-microlabel">Format</label>
                    <DsSelect
                      value={filters.format}
                      width={128}
                      ariaLabel="Audio format"
                      options={[
                        { value: "", label: "All formats" },
                        ...(
                          availFilters?.formats || ["wav", "flac", "mp3", "ogg", "aiff"]
                        ).map((fmt) => ({
                          value: fmt,
                          label: fmt.toUpperCase(),
                        })),
                      ]}
                      onChange={(val) => changeFilters({ format: val })}
                    />
                  </div>

                  {isLocal && (
                    <>
                      <div className="ds-input-field">
                        <label className="ds-microlabel">Tag</label>
                        <DsSelect
                          value={filters.userTag}
                          width={130}
                          ariaLabel="Tag"
                          options={[
                            { value: "", label: "Any tag" },
                            ...(availFilters?.user_tags || []).map((t) => ({
                              value: t,
                              label: `#${t}`,
                            })),
                          ]}
                          onChange={(val) => changeFilters({ userTag: val })}
                        />
                      </div>

                      <FilterCheck
                        label="Favorites only"
                        checked={filters.favoritesOnly}
                        onChange={(on) => changeFilters({ favoritesOnly: on })}
                      />
                    </>
                  )}
                  <FilterCheck
                    label="Loopable only"
                    checked={filters.minLoopScore !== ""}
                    onChange={(on) =>
                      changeFilters({ minLoopScore: on ? LOOPABLE_MIN_SCORE : "" })
                    }
                  />
                </div>

                {activeFilterCount > 0 && (
                  <div className="sfx-filter-actions">
                    <button
                      type="button"
                      onClick={() => changeFilters({ ...DEFAULT_FILTERS })}
                      className="ds-btn ds-btn-ghost ds-btn-sm"
                    >
                      Clear filters
                    </button>
                  </div>
                )}
              </div>
            )}
          </header>
          )}

          {/* Background scan progress (once the library has sounds; the first scan is shown by the setup screen) */}
          {isIndexing && indexing && hasIndexedFiles && (
            <div className="sfx-index-banner">
              <span className="ds-spinner" style={{ width: 14, height: 14 }} />
              <div style={{ flex: 1 }}>
                <div className="ds-progress-row">
                  <div className="ds-progress-label">
                    <span style={{ color: "var(--text-primary)" }}>
                      Scanning your folders:{" "}
                      <strong className="ds-tnum">
                        {doneFiles} / {totalToIndex || "…"}
                      </strong>{" "}
                      files
                    </span>
                    <span className="ds-progress-pct ds-tnum">
                      {indexing.files_per_min > 0
                        ? `${indexing.files_per_min.toFixed(0)} files/min · ETA ${indexing.eta_seconds.toFixed(
                            0
                          )}s · `
                        : ""}
                      {progressPct}%
                    </span>
                  </div>
                  <div className="ds-progress-track">
                    <div
                      className="ds-progress-fill"
                      style={{ width: `${Math.max(3, progressPct)}%` }}
                    />
                  </div>
                </div>
              </div>
            </div>
          )}

      {/* A failed scan with sounds already indexed (first run shows it in SetupPanel) */}
      {hasIndexedFiles && indexing?.state === "error" && indexing.error && (
        <div className="sfx-warning-banner" role="alert">
          <AlertTriangle size={14} style={{ flexShrink: 0 }} />
          <span style={{ flex: 1 }} title={indexing.error}>
            Scanning stopped: {indexing.error.split(/\r?\n/)[0]}
          </span>
          {isLocal && (
            <button
              type="button"
              onClick={() => void handleRescan(false)}
              className="ds-btn ds-btn-secondary ds-btn-sm"
            >
              Try again
            </button>
          )}
        </div>
      )}

      {/* Missing Library Roots Warning */}
      {missingRoots.length > 0 && (
        <div className="sfx-warning-banner">
          <AlertTriangle size={14} style={{ flexShrink: 0 }} />
          <span style={{ flex: 1 }}>
            {missingRoots.length === 1
              ? "Library folder not found on disk: "
              : "Library folders not found on disk: "}
            {missingRoots.map((r, i) => (
              <React.Fragment key={r}>
                {i > 0 && " · "}
                <span className="sfx-path">{r}</span>
              </React.Fragment>
            ))}
            .
            {hasIndexedFiles &&
              " Files may have moved, so results can be out of date."}
          </span>
          {isLocal && (
            <>
              <button
                type="button"
                onClick={() => void handleRescan(false)}
                className="ds-btn ds-btn-secondary ds-btn-sm"
              >
                Scan for changes
              </button>
              <button
                type="button"
                onClick={() => setLibraryModalOpen(true)}
                className="ds-btn ds-btn-secondary ds-btn-sm"
              >
                Manage folders
              </button>
            </>
          )}
        </div>
      )}

      {/* Main Workspace */}
      <div
        className="sfx-workspace"
        style={{ "--sfx-inspector-w": `${inspectorW}px` } as React.CSSProperties}
      >
        {hasIndexedFiles && folderPaneOpen && (
          <aside className="sfx-folder-pane" style={{ width: folderPaneW }}>
            <div className="sfx-folder-head">
              <span className="ds-panel-title">Folders</span>
              <div className="sfx-folder-head-actions">
                {filters.folders.length > 0 && (
                  <button
                    type="button"
                    className="ds-btn ds-btn-ghost ds-btn-sm"
                    onClick={clearFolderFilters}
                    title="Clear folder selection"
                  >
                    Clear ({filters.folders.length})
                  </button>
                )}
                <button
                  type="button"
                  className="sfx-panel-btn"
                  onClick={() => setFolderPaneOpen(false)}
                  aria-label="Collapse folder panel"
                  title="Collapse folder panel"
                >
                  <PanelLeftClose size={16} />
                </button>
              </div>
            </div>
            <div className="sfx-folder-search ds-input-box">
              <input
                type="text"
                className="ds-input"
                value={folderFilterText}
                onChange={(e) => setFolderFilterText(e.target.value)}
                aria-label="Filter folders"
                placeholder="Filter folders…"
                spellCheck={false}
              />
            </div>
            <div className="sfx-ft-scroll ds-scroll">
              <FolderTree
                folders={folderIndex}
                roots={roots}
                selected={filters.folders}
                filterText={folderFilterText}
                onToggle={toggleFolderFilter}
              />
            </div>
            {isLocal && (
              <div className="sfx-folder-foot">
                <button
                  type="button"
                  onClick={() => setLibraryModalOpen(true)}
                  className="ds-btn ds-btn-ghost ds-btn-sm"
                  title="Add, remove or rescan your library folders"
                >
                  <FolderOpen size={14} />
                  Manage folders
                </button>
              </div>
            )}
          </aside>
        )}
        {hasIndexedFiles && folderPaneOpen && (
          <div
            className="sfx-pane-divider"
            role="separator"
            aria-orientation="vertical"
            onPointerDown={handlePaneDragDown("l")}
            onPointerMove={handlePaneDragMove}
            onPointerUp={handlePaneDragUp}
            onPointerCancel={handlePaneDragUp}
          />
        )}
        {hasIndexedFiles && !folderPaneOpen && (
          <button
            type="button"
            className="sfx-pane-tab"
            onClick={() => setFolderPaneOpen(true)}
            aria-label="Expand folder panel"
            title="Expand folder panel"
          >
            <PanelLeftOpen size={16} />
            <span className="sfx-pane-tab-label">Folders</span>
          </button>
        )}
        <main className={`sfx-main${hasIndexedFiles ? "" : " sfx-main-setup"}`}>
          {hasIndexedFiles && (
            <div className="sfx-results-bar">
              <div className="sfx-transport-strip" aria-label="Playback options">
                {/* Playback options only while there is something to play (UX Rule 1). */}
                {results.length > 0 && (
                  <>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={startAtBestOffset}
                    className="ds-switch-item"
                    style={{
                      background: "none",
                      border: 0,
                      padding: 0,
                      font: "inherit",
                    }}
                    onClick={() => setStartAtBestOffset((prev) => !prev)}
                    title="Start playback where the sound best matches your search"
                  >
                    <div className={`ds-switch-track ${startAtBestOffset ? "on" : ""}`}>
                      <div className="ds-switch-thumb" />
                    </div>
                    <span
                      className="ds-switch-label"
                      style={{
                        fontSize: "var(--font-size-xs)",
                        color: "var(--text-secondary)",
                      }}
                    >
                      Play from best match
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setLoopEnabled((prev) => !prev)}
                    className={`ds-btn ds-btn-sm ${
                      loopEnabled ? "ds-btn-primary" : "ds-btn-ghost"
                    }`}
                    aria-pressed={loopEnabled}
                    title="Repeat playback"
                  >
                    <Repeat size={13} />
                    Repeat
                  </button>
                  </>
                )}

                  {isPlaying && (
                    <>
                      {playingHit && (
                        <span className="sfx-readout-val warm">
                          {`${currentTimeS.toFixed(2)} / ${playingHit.duration_s.toFixed(2)} s`}
                        </span>
                      )}
                      <SpectrumMeter
                        audioElement={audioRef.current}
                        isPlaying={isPlaying}
                      />
                    </>
                  )}
                </div>
                  <button
                    type="button"
                    onClick={() => setCompactDensity((prev) => !prev)}
                    className="sfx-icon-btn"
                    style={{
                      color: compactDensity ? "var(--primary-400)" : undefined,
                    }}
                    aria-pressed={compactDensity}
                    aria-label={
                      compactDensity
                        ? "Switch to spacious density"
                        : "Switch to compact density"
                    }
                    title={
                      compactDensity
                        ? "Switch to spacious density"
                        : "Switch to compact density"
                    }
                  >
                    <Rows3 size={15} />
                  </button>
            </div>
          )}
          {modelWaiting && hasIndexedFiles && (
            <div className="sfx-index-banner" role="status">
              <span className="ds-spinner" style={{ width: 14, height: 14 }} />
              <span className="sfx-banner-text">
                Loading the search model. Your search runs as soon as it's ready.
              </span>
            </div>
          )}

          {/* Content: Onboarding Empty State vs Results List */}
          <div
            ref={resultsListRef}
            className={`sfx-results-list ds-scroll${modelWaiting ? " is-waiting" : ""}`}
          >
            {!hasIndexedFiles ? (
              stats === null ? (
                <EmptyState
                  icon={<span className="ds-spinner" />}
                  title={libraryFailures >= 5 ? "Waiting for the search service" : "Starting up"}
                  frameProps={{ role: "status", "aria-busy": true }}
                >
                  {libraryFailures >= 5 && (
                    <p className="ds-empty-desc">
                      The search service isn't answering yet. If this stays, check that FeatherFoley is running.
                    </p>
                  )}
                </EmptyState>
              ) : (
                <SetupPanel
                  roots={roots}
                  indexing={indexing}
                  onBrowse={handleBrowseAndAddRoot}
                  onAddPath={handleAddRoot}
                  onRetry={() => void handleRescan(false)}
                  onManageFolders={() => setLibraryModalOpen(true)}
                />
              )
            ) : results.length === 0 && !loading ? (
              searchFailed ? null : (
              <div className="ds-empty sfx-no-results" role="status">
                <div className="ds-empty-title">
                  {committedQuery && !isSimilarityView ? (
                    <>
                      Nothing in the library matches{" "}
                      <span className="sfx-no-results-query" title={committedQuery}>
                        “{committedQuery}”
                      </span>
                    </>
                  ) : (
                    "No matching sounds"
                  )}
                </div>
                <div className="ds-empty-desc">
                  {activeFilterCount > 0
                    ? `${activeFilterCount} filter${
                        activeFilterCount === 1 ? " is" : "s are"
                      } narrowing the search.`
                    : committedQuery && !isSimilarityView
                      ? "Try fewer words, or describe what you hear."
                      : "Adjust your query or clear active filters."}
                </div>
                {activeFilterCount > 0 && (
                  <div className="sfx-empty-actions">
                    <button
                      type="button"
                      className="ds-btn ds-btn-secondary"
                      onClick={() => changeFilters({ ...DEFAULT_FILTERS })}
                    >
                      <FilterX size={14} />
                      Clear filters
                    </button>
                  </div>
                )}
              </div>
              )
            ) : (
              <>
                {(isSimilarityView || committedQuery !== "") && hasNoCloseMatch(results) && (
                  <div className="sfx-match-notice" role="status">
                    No close matches, showing the nearest sounds
                  </div>
                )}
                <div
                  role="list"
                  aria-label="Search results"
                  style={{ display: "contents" }}
                >
                  {results.map((hit, idx) => (
                    <ResultRow
                      key={`${hit.file_id}-${searchSeq}`}
                      hit={hit}
                      idx={idx}
                      isSelected={idx === selectedIndex}
                      isRowPlaying={playingFileId === hit.file_id && isPlaying}
                      rowTime={playingFileId === hit.file_id ? currentTimeS : null}
                      showMatch={isSimilarityView || committedQuery !== ""}
                      rowRefs={rowRefs}
                      actions={rowActions}
                    />
                  ))}
                </div>

                {!isSimilarityView && results.length < totalResults && (
                  <div
                    ref={loadMoreSentinelRef}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      gap: "var(--space-2)",
                      padding: "var(--space-4)",
                      fontFamily: "var(--font-mono)",
                      fontSize: "var(--font-size-xs)",
                      color: "var(--text-tertiary)",
                    }}
                  >
                    {paginationFailedRef.current ? (
                      <span>
                        Showing {results.length.toLocaleString()} of{" "}
                        {totalResults.toLocaleString()} (loading more failed; run the
                        search again to resume)
                      </span>
                    ) : (
                      <>
                        <span
                          className="ds-spinner"
                          style={{ width: 14, height: 14 }}
                        />
                        <span>
                          Loading more sounds ({results.length.toLocaleString()}{" "}
                          / {totalResults.toLocaleString()})...
                        </span>
                      </>
                    )}
                  </div>
                )}
              </>
            )}
          </div>

        </main>

        {detailOpen && selectedHit && (
          <div
            className="sfx-pane-divider"
            role="separator"
            aria-orientation="vertical"
            onPointerDown={handlePaneDragDown("r")}
            onPointerMove={handlePaneDragMove}
            onPointerUp={handlePaneDragUp}
            onPointerCancel={handlePaneDragUp}
          />
        )}
        {hasIndexedFiles && selectedHit && !detailOpen && (
          <button
            type="button"
            className="sfx-pane-tab sfx-pane-tab-right"
            onClick={() => setDetailOpen(true)}
            aria-label="Expand inspector"
            title="Expand inspector"
          >
            <PanelRightOpen size={16} />
            <span className="sfx-pane-tab-label">Inspector</span>
          </button>
        )}

        {/* Right Inspector Drawer */}
        {detailOpen && selectedHit && (
          <>
            <div
              className="sfx-inspector-backdrop"
              onClick={() => setDetailOpen(false)}
              aria-hidden="true"
            />
            <DetailPanel
              hit={selectedHit}
              isPlaying={playingFileId === selectedHit.file_id && isPlaying}
              currentTimeS={
                playingFileId === selectedHit.file_id ? currentTimeS : null
              }
              onTogglePlay={() => playHit(selectedHit)}
              onSeek={(timeS) => playHit(selectedHit, timeS)}
              onClose={() => setDetailOpen(false)}
              onOpenEditor={() => editInStudio(selectedIndex)}
              onDownload={() => setDownloadHit(selectedHit)}
              onFindSimilarFile={handleFindSimilarFile}
              onToggleFavorite={() => void toggleFavoriteFile(selectedHit)}
              onUserUpdated={handleUserUpdated}
              onReportError={reportLibError}
            />
          </>
        )}
      </div>

      {/* Bottom footer status bar: only when it has something true to say */}
      {(hasIndexedFiles || statusLabel) && (
        <footer className="sfx-statusbar">
          <span className="ds-tnum">
            {statusLabel ||
              `Showing ${results.length.toLocaleString()} of ${(
                totalResults || results.length
              ).toLocaleString()} sounds`}
          </span>
          {hasIndexedFiles && (
            <KeyHints
              hints={
                results.length === 0
                  ? [{ keys: "/", label: "Search" }]
                  : [
                      { keys: "↑ ↓", label: "Navigate" },
                      { keys: "Space", label: "Play" },
                      { keys: "E", label: "Edit in Studio" },
                      ...(isLocal
                        ? [
                            { keys: "R", label: "Show in Explorer" },
                            { keys: "F", label: "Favorite" },
                          ]
                        : []),
                      { keys: "Enter", label: "Inspector" },
                      { keys: "/", label: "Search" },
                      { keys: "Drag", label: "Export to DAW" },
                    ]
              }
            />
          )}
        </footer>
      )}
      </div>

      <div
        className="sfx-tabpanel"
        role="tabpanel"
        id="sfx-panel-studio"
        aria-labelledby="sfx-tab-studio"
        hidden={tab !== "studio"}
      >
        {!studio.current && (
          <StudioEmpty
            onOpenFile={(file) => openInStudio({ kind: "file", file })}
            onPickFromLibrary={() => switchTab("library")}
          />
        )}
        {[studio.undo, studio.current].map(
          (session) =>
            session && (
              <div
                key={session.id}
                className="sfx-studio-slot"
                hidden={session !== studio.current}
              >
                <StudioView
                  source={session.source}
                  active={tab === "studio" && session === studio.current}
                  libraryFolders={folderIndex}
                  libraryRoots={roots}
                  onOpenFile={(file) => openInStudio({ kind: "file", file })}
                  onReplaceSource={(derived) => openInStudio(derived, "replace")}
                  onFindSimilarFromAudio={(file) => {
                    switchTab("library");
                    void handleDropFile(file);
                  }}
                  onSavedToLibrary={handleSavedToLibrary}
                  onStatus={(status) => reportStudioStatus(session.id, status)}
                />
              </div>
            )
        )}
      </div>

      {libError && tab === "library" && (
        <ErrorToast message={libError} onDismiss={() => setLibError(null)} />
      )}

      {studioToast && (
        <div className="sfx-toast-host">
          <div className="ds-toast sfx-undo-toast" role="status">
            <span>{studioToast}</span>
            <button
              type="button"
              className="ds-btn ds-btn-ghost ds-btn-sm"
              onClick={(e) => {
                // The toast can stay (Undo swaps), so a clicked Undo keeps no focus.
                if (e.detail > 0) {
                  e.currentTarget.blur();
                }
                undoStudioReplace();
              }}
            >
              Undo
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
