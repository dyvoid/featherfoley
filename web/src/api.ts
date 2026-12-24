import {
  AvailableFilters,
  FileDetail,
  FilterState,
  FolderEntry,
  LibraryStateResponse,
  ModelStatus,
  SearchHit,
  SearchMode,
  SearchPageResponse,
  SortMode,
} from "./types";
import { OutputMarker, uploadForm } from "./editor/audio/outputFormat";

/** The server's own reason for a failed request (a route's `detail`, or a command's
 * `error.message`), else the status text. */
export async function failureReason(res: Response): Promise<string> {
  const body = await res.json().catch(() => null);
  const detail =
    body && typeof body.detail === "string"
      ? body.detail
      : body && typeof body.error?.message === "string"
      ? body.error.message
      : "";
  return detail || res.statusText || `HTTP ${res.status}`;
}

/** Run a shared command on the server (host machine only): the same commands, checks and
 * errors as the CLI and MCP, so library changes behave the same from every client. */
async function runCommand<T>(name: string, params: Record<string, unknown>): Promise<T> {
  const res = await fetch(`/api/commands/${name}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  return (await res.json()) as T;
}

export async function searchSounds(
  query: string,
  mode: SearchMode,
  filters: FilterState,
  k: number = 50,
  offset: number = 0,
  sort: SortMode = "relevance",
  signal?: AbortSignal
): Promise<SearchPageResponse> {
  const body = {
    query,
    k,
    offset,
    mode,
    sort,
    min_duration: filters.minDuration ? parseFloat(filters.minDuration) : null,
    max_duration: filters.maxDuration ? parseFloat(filters.maxDuration) : null,
    min_lufs: filters.minLufs ? parseFloat(filters.minLufs) : null,
    max_lufs: filters.maxLufs ? parseFloat(filters.maxLufs) : null,
    format: filters.format || null,
    root: filters.root || null,
    folders: filters.folders.length ? filters.folders : null,
    favorites_only: filters.favoritesOnly,
    user_tag: filters.userTag || null,
    min_loop_score: filters.minLoopScore ? parseFloat(filters.minLoopScore) : null,
  };

  const res = await fetch("/api/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  const data = await res.json();
  const results = (data.results as SearchHit[]) || [];
  return {
    results,
    count: typeof data.count === "number" ? data.count : results.length,
    total: typeof data.total === "number" ? data.total : results.length,
    offset: typeof data.offset === "number" ? data.offset : offset,
  };
}

export async function findSimilarById(
  fileId: string,
  k: number = 30,
  signal?: AbortSignal
): Promise<SearchHit[]> {
  const params = new URLSearchParams({ k: String(k) });
  const res = await fetch(`/api/similar/${encodeURIComponent(fileId)}?${params}`, {
    signal,
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  const data = await res.json();
  return data.results as SearchHit[];
}

export async function findSimilarByUpload(
  file: File,
  k: number = 30,
  signal?: AbortSignal
): Promise<SearchHit[]> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`/api/similar/upload?k=${k}`, {
    method: "POST",
    body: form,
    signal,
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  const data = await res.json();
  return data.results as SearchHit[];
}

export async function fetchFileDetail(
  fileId: string,
  signal?: AbortSignal
): Promise<FileDetail> {
  const res = await fetch(`/api/files/${encodeURIComponent(fileId)}`, { signal });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  return (await res.json()) as FileDetail;
}

export async function fetchPeaks(
  fileId: string,
  signal?: AbortSignal
): Promise<number[]> {
  const res = await fetch(`/api/peaks/${encodeURIComponent(fileId)}`, { signal });
  if (!res.ok) {
    return [];
  }
  const data = await res.json();
  return (data.peaks as number[]) || [];
}

/** A sound's favorite, tags and note after a change. */
export interface UserData {
  file_id: string;
  favorite: boolean;
  user_tags: string[];
  note: string;
}

async function changeUserData(name: string, params: Record<string, unknown>): Promise<UserData> {
  const res = await runCommand<{ sounds: UserData[] }>(name, params);
  return res.sounds[0];
}

export function setFavorite(fileId: string, favorite: boolean): Promise<UserData> {
  return changeUserData("favorite", { sounds: [fileId], favorite });
}

/** Add a user tag; one the sound has in any letter case is not added twice. */
export function addUserTag(fileId: string, tag: string): Promise<UserData> {
  return changeUserData("tag", { sounds: [fileId], add: [tag] });
}

/** Remove a user tag, matched in any letter case. */
export function removeUserTag(fileId: string, tag: string): Promise<UserData> {
  return changeUserData("tag", { sounds: [fileId], remove: [tag] });
}

/** Set the note; empty clears it. */
export function setNote(fileId: string, note: string): Promise<UserData> {
  return changeUserData("note", { sound: fileId, note });
}

export async function revealInExplorer(fileId: string): Promise<void> {
  const res = await fetch(`/api/files/${encodeURIComponent(fileId)}/reveal`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
}

export async function fetchFolders(): Promise<FolderEntry[]> {
  const res = await fetch("/api/folders");
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  const data = await res.json();
  return (data.folders as FolderEntry[]) || [];
}

export async function fetchAvailableFilters(): Promise<AvailableFilters> {
  const res = await fetch("/api/filters");
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  return (await res.json()) as AvailableFilters;
}

export async function fetchLibraryState(): Promise<LibraryStateResponse> {
  const res = await fetch("/api/library");
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  return (await res.json()) as LibraryStateResponse;
}

/** Add a library folder and start indexing it; the library state is fetched afterwards. */
export async function addLibraryRoot(path: string): Promise<void> {
  await runCommand("roots_add", { path });
}

/** Remove a library folder and drop its sounds from the index. */
export async function removeLibraryRoot(path: string): Promise<void> {
  await runCommand("roots_remove", { path });
}

/** Start a background index run of every library folder. */
export async function rescanLibrary(reindex: boolean = false): Promise<void> {
  await runCommand("rescan", { reindex });
}

export async function fetchModelStatus(signal?: AbortSignal): Promise<ModelStatus> {
  const res = await fetch("/api/model", { signal });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  return (await res.json()) as ModelStatus;
}

export async function pickNativeFolder(): Promise<string | null> {
  const res = await fetch("/api/library/pick-folder", {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  const data = await res.json();
  return (data.path as string) || null;
}

/** Save Studio output into a library folder and index it; returns the new hit. */
export async function saveToLibraryFolder(
  wavBuffer: ArrayBuffer,
  options: {
    folder: string;
    /** Filename stem; a known audio extension is stripped by the backend. */
    name: string;
    overwrite: boolean;
    /** Output format query params (format, bit_depth / bitrate); default 24-bit WAV. */
    encode: Record<string, string>;
    /** Source query params (`sourceParams`): the library file whose favorite, tags, note and
     * metadata the new file inherits, where the output starts in it, and whether it is a
     * loop (tagged "loop"). */
    source: Record<string, string>;
    /** Cue points to write (WAV only). */
    markers?: OutputMarker[];
  }
): Promise<SearchHit> {
  const params = new URLSearchParams({ ...options.encode, ...options.source });
  params.set("folder", options.folder);
  params.set("name", options.name);
  params.set("overwrite", String(options.overwrite));

  const form = uploadForm(wavBuffer, `${options.name}.wav`, options.markers);
  const res = await fetch(`/api/library/save?${params}`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  const data = await res.json();
  const raw = data.hit as Partial<SearchHit>;
  return {
    ...(raw as SearchHit),
    has_match: raw.has_match ?? false,
    match_level: raw.match_level ?? null,
    close_match: raw.close_match ?? null,
  };
}
