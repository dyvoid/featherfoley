export type SearchMode = "hybrid" | "audio_only" | "keyword_only";

export type SortMode =
  | "relevance"
  | "name_asc"
  | "name_desc"
  | "duration_asc"
  | "duration_desc"
  | "lufs_desc"
  | "lufs_asc";

export interface SearchPageResponse {
  results: SearchHit[];
  count: number;
  total: number;
  offset: number;
}

export interface LibraryFile {
  file_id: string;
  path: string;
  root: string;
  filename: string;
  folder: string;
  format: string;
  duration_s: number;
  sample_rate: number;
  channels: number;
  lufs_integrated: number | null;
  peak_dbfs: number;
  loop_score: number | null;
  tags: Record<string, string>;
  search_text: string;
  favorite: boolean;
  user_tags: string[];
  note: string;
}

export interface SearchHit extends LibraryFile {
  best_offset_s: number;
  best_end_s: number;
  best_chunk_idx: number;
  clap_score: number | null;
  bm25_score: number | null;
  rrf_score: number;
  /** The best window matched audio; false when it is only the default first window. */
  has_match: boolean;
  /** Match strength 0 (very weak) to 4 (strong); null for keyword and browse hits. */
  match_level: number | null;
  /** The match reaches two bars; null together with match_level. */
  close_match: boolean | null;
}

/** Everything stored about one sound: the `detail` command's result. */
export interface FileDetail extends Omit<LibraryFile, "folder"> {
  size_bytes: number;
  tags_summary: string;
  embedding_model: string;
  status: string;
  chunks: { chunk_idx: number; start_s: number; end_s: number }[];
}

export interface FilterState {
  minDuration: string;
  maxDuration: string;
  minLufs: string;
  maxLufs: string;
  format: string;
  root: string;
  favoritesOnly: boolean;
  userTag: string;
  minLoopScore: string;
  folders: string[];
}

export interface FolderEntry {
  path: string;
  count: number;
}

export interface AvailableFilters {
  formats: string[];
  roots: string[];
  sample_rates: number[];
  channels: number[];
  min_duration_s: number;
  max_duration_s: number;
  min_lufs: number;
  max_lufs: number;
  user_tags: string[];
}

export interface IndexingProgress {
  state: "idle" | "running" | "error";
  error: string | null;
  scanned_count: number;
  skipped_unchanged: number;
  to_index_count: number;
  indexed_ok: number;
  indexed_errors: number;
  marked_missing: number;
  total_chunks: number;
  elapsed_seconds: number;
  files_per_min: number;
  audio_hours_per_hour: number;
  gpu_memory_mb: number;
  eta_seconds: number;
}

export interface LibraryStats {
  total_files: number;
  ok_files: number;
  error_files: number;
  missing_files: number;
  total_chunks: number;
  total_duration_s: number;
  total_duration_hours: number;
  total_size_bytes: number;
  embedding_model: string | null;
  embedding_dim: number | null;
  roots: string[];
  formats: Record<string, number>;
  favorites_count: number;
}

export interface LibraryStateResponse {
  roots: string[];
  missing_roots: string[];
  stats: LibraryStats;
  indexing: IndexingProgress;
  /** False for LAN clients; folder setup and Reveal are host-machine-only. */
  is_local?: boolean;
}

export const DEFAULT_FILTERS: FilterState = {
  minDuration: "",
  maxDuration: "",
  minLufs: "",
  maxLufs: "",
  format: "",
  root: "",
  favoritesOnly: false,
  userTag: "",
  minLoopScore: "",
  folders: [],
};

/** Whether the search model is in memory (GET /api/model). */
export type ModelState = "unloaded" | "loading" | "ready" | "unloading" | "failed";

export interface ModelStatus {
  state: ModelState;
  /** "cpu" or a GPU ("cuda"), while loaded. */
  device: string | null;
  /** Why the last load failed (state "failed"). */
  error: string | null;
}
