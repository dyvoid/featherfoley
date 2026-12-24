// Shared e2e fixtures: a fully mocked /api/* backend plus helpers.
//
// Usage in a spec:
//   import { test, expect } from "./fixtures";
//   test("...", async ({ app, api }) => { ... });
//
// `api` is configured before navigation; use `test.use({ apiOptions: {...} })`
// or mutate `api` and reload for per-test behavior. `api.calls` records every
// request as "METHOD /path?query" for asserting side effects.
import { test as base, expect, type Locator, type Page, type Route } from "@playwright/test";
import type {
  FileDetail,
  IndexingProgress,
  LibraryStats,
  ModelStatus,
  SearchHit,
} from "../src/types";
import type { ChainFile } from "../src/editor/chain/model";
import { FxMock } from "./fxMock";
import type { FormatCatalog } from "../src/editor/audio/outputFormat";

/**
 * 16-bit PCM sine WAV, decodeable by the browser and the Studio; mono unless `channels` says
 * otherwise (every channel the same tone). With `pauses`, silent from 0 s to 0.5 s, then 1.5 s
 * of tone and 1 s of silence repeating: four pieces at 0.5, 3, 5.5 and 8 s in a 10 s file
 * (Split page).
 */
export function makeWav(
  seconds = 2,
  sampleRate = 44100,
  freqHz = 440,
  pauses = false,
  channels = 1
): Buffer {
  const n = Math.round(seconds * sampleRate);
  const block = 2 * channels;
  const b = Buffer.alloc(44 + n * block);
  b.write("RIFF", 0);
  b.writeUInt32LE(36 + n * block, 4);
  b.write("WAVEfmt ", 8);
  b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20); // PCM
  b.writeUInt16LE(channels, 22);
  b.writeUInt32LE(sampleRate, 24);
  b.writeUInt32LE(sampleRate * block, 28);
  b.writeUInt16LE(block, 32);
  b.writeUInt16LE(16, 34);
  b.write("data", 36);
  b.writeUInt32LE(n * block, 40);
  for (let i = 0; i < n; i++) {
    const t = i / sampleRate;
    const on = !pauses || (t >= 0.5 && (t - 0.5) % 2.5 < 1.5);
    const s = on ? Math.round(8000 * Math.sin((i * 2 * Math.PI * freqHz) / sampleRate)) : 0;
    for (let c = 0; c < channels; c++) {
      b.writeInt16LE(s, 44 + i * block + c * 2);
    }
  }
  return b;
}

export function makeHit(i: number, overrides: Partial<SearchHit> = {}): SearchHit {
  return {
    file_id: `f${i}`,
    path: `/lib/a/snd${i}.wav`,
    root: "/lib",
    filename: `snd${i}.wav`,
    folder: "/lib/a",
    format: "wav",
    duration_s: 2,
    sample_rate: 44100,
    channels: 1,
    lufs_integrated: -20,
    peak_dbfs: -3,
    loop_score: 0.5,
    tags: {},
    search_text: "",
    best_offset_s: 0.5,
    best_end_s: 1.5,
    has_match: true,
    match_level: 3,
    close_match: true,
    best_chunk_idx: 0,
    clap_score: 0.4,
    bm25_score: null,
    rrf_score: 0.01,
    favorite: false,
    user_tags: [],
    note: "",
    ...overrides,
  };
}

/**
 * A Windows library as real collections name it: a long root, folders nested
 * eight deep, names past 100 characters with no break opportunity, and
 * accented, CJK, Hebrew, emoji and URL-special characters (`#`, `%`, `&`, `?`).
 * Turn it on with `apiOptions: { realLibrary: true }`; hits, folders, filters
 * and the library's roots then all use these shapes.
 */
export const REAL_ROOT = "D:/Sound Effects Libraries (Commercial & Personal Recordings)";
const REAL_FOLDERS = [
  `${REAL_ROOT}/Boom Library/Cinematic Metal/Impacts & Hits/Heavy/Close Perspective/Layered Designs/Processed Variants/96k 24bit`,
  `${REAL_ROOT}/Field Recordings/Tōkyō 東京 2019/渋谷 Shibuya Crossing`,
  `${REAL_ROOT}/Foley/Footsteps/Gravel/Männer Schuhe ~ Stiefel`,
  `${REAL_ROOT}/Ambience/עיר ירושלים Jerusalem`,
  `${REAL_ROOT}/UI #2 (100% clean) & beeps`,
];
const REAL_NAMES = [
  "METAL_IMPACT_Heavy_Steel_Door_Slam_Reverberant_Warehouse_Close_Perspective_Layered_Designed_v03_FINAL_MASTER.wav",
  "Shibuya_Crossing_Rush_Hour_渋谷スクランブル交差点_Pedestrians_Traffic_Signals_Binaural.flac",
  "Footstep_Gravel_Boots_Männer_Schuhe_Langsam.wav",
  "ambience_jerusalem_old_city_עיר_העתיקה_morning.wav",
  "UI Beep #2 (100% clean) & click 🔔 ?.wav",
  "a.wav",
  "SuperLongNameWithoutAnyBreakOpportunityWhatsoeverBecauseSomeLibrariesUseCamelCaseForEverythingInsteadOfSpaces.wav",
];

/** The real-library shape of hit `i`: its path, folder and filename. */
export function realLibraryHit(i: number): Partial<SearchHit> {
  const filename = REAL_NAMES[i % REAL_NAMES.length];
  const folder = REAL_FOLDERS[i % REAL_FOLDERS.length];
  return {
    path: `${folder}/${filename}`,
    root: REAL_ROOT,
    filename,
    folder,
    format: filename.split(".").pop() ?? "wav",
  };
}

/** What `GET /api/output-formats` answers; mirrors the backend's `output_formats` command. */
const ALL_RATES = [8000, 16000, 22050, 24000, 32000, 44100, 48000, 88200, 96000, 192000];
const OUTPUT_FORMATS: FormatCatalog = {
  formats: [
    { format: "wav", label: "WAV", extension: ".wav", lossless: true, bit_depths: [16, 24, 32], bitrates_kbps: [], sample_rates: ALL_RATES },
    { format: "flac", label: "FLAC", extension: ".flac", lossless: true, bit_depths: [16, 24], bitrates_kbps: [], sample_rates: ALL_RATES },
    { format: "mp3", label: "MP3", extension: ".mp3", lossless: false, bit_depths: [], bitrates_kbps: [128, 192, 256, 320], sample_rates: ALL_RATES.slice(0, 7) },
    { format: "ogg", label: "OGG", extension: ".ogg", lossless: false, bit_depths: [], bitrates_kbps: [96, 128, 192, 256, 320], sample_rates: ALL_RATES },
    { format: "opus", label: "Opus", extension: ".opus", lossless: false, bit_depths: [], bitrates_kbps: [64, 96, 128, 192, 256], sample_rates: [8000, 16000, 24000, 48000] },
  ],
  default_bit_depth: 24,
  default_bitrate_kbps: 192,
};

const IDLE: IndexingProgress = {
  state: "idle",
  error: null,
  scanned_count: 0,
  skipped_unchanged: 0,
  to_index_count: 0,
  indexed_ok: 0,
  indexed_errors: 0,
  marked_missing: 0,
  total_chunks: 0,
  elapsed_seconds: 0,
  files_per_min: 0,
  audio_hours_per_hour: 0,
  gpu_memory_mb: 0,
  eta_seconds: 0,
};

export interface ApiOptions {
  /** Number of files the mocked library reports and pages through. */
  total: number;
  /** Simulate a running scan (e.g. to check controls disabled while indexing). */
  indexing: boolean;
  /** Files already scanned while `indexing` is true (progress = scanDone / 10). */
  scanDone: number;
  /** Report a failed scan with this message (state "error"); wins over `indexing`. */
  indexingError: string | null;
  /** Make /api/files/{id}/reveal fail with 500. */
  failReveal: boolean;
  /** Never answer /api/audio/* or a library source for the Studio (keeps it decoding). */
  hangAudio: boolean;
  /** Status returned by library/save; non-2xx returns {detail: saveErrorDetail}. */
  saveStatus: number;
  saveErrorDetail: string;
  /** Delay (ms) before library/save and /api/transcode answer, to keep a save "in flight". */
  saveDelayMs: number;
  /** How many of the first /api/output-formats requests fail (500). */
  formatsFailures: number;
  /** Length of the decodeable WAV served by /api/audio/*. */
  audioSeconds: number;
  /** Sample rate of the decodeable WAV (e.g. 8000 for a telephone-band file). */
  audioSampleRate: number;
  /** Serve a WAV with pauses (see makeWav) instead of a steady tone. */
  audioPauses: boolean;
  /** Channels of the mocked sound (each the same tone). */
  audioChannels: number;
  /** The tone's frequency (Hz). */
  audioFreqHz: number;
  /** Configured library folders ([] = first run, nothing set up). */
  roots: string[];
  /** Configured folders reported as not found on disk. */
  missingRoots: string[];
  /** The first N GET /api/library calls fail (backend still starting). */
  libraryFailures: number;
  /** Fields every search hit gets (e.g. a long file found by browsing: has_match false). */
  hit: Partial<SearchHit>;
  /** false = a LAN client: /api/library says is_local false and host-only routes answer 403. */
  isLocal: boolean;
  /** Delay (ms) before /api/search and /api/similar answer (a search waiting on the model). */
  searchDelayMs: number;
  /** What GET /api/model reports. */
  model: ModelStatus;
  /** The saved chains by name; "Broken" always fails to open. */
  chains: Record<string, ChainFile>;
  /** Name hits, folders and roots like a real library (see REAL_ROOT and realLibraryHit). */
  realLibrary: boolean;
}

export const READY_MODEL: ModelStatus = {
  state: "ready",
  device: "cpu",
  error: null,
};

export const DEFAULT_API_OPTIONS: ApiOptions = {
  total: 120,
  indexing: false,
  scanDone: 0,
  indexingError: null,
  failReveal: false,
  hangAudio: false,
  saveStatus: 200,
  saveErrorDetail: "Save failed",
  saveDelayMs: 0,
  formatsFailures: 0,
  audioSeconds: 10,
  audioSampleRate: 44100,
  audioPauses: false,
  audioChannels: 1,
  audioFreqHz: 440,
  roots: ["/lib"],
  missingRoots: [],
  libraryFailures: 0,
  hit: {},
  isLocal: true,
  searchDelayMs: 0,
  model: READY_MODEL,
  chains: {},
  realLibrary: false,
};

export class MockApi {
  readonly calls: string[] = [];
  readonly favorites = new Set<string>();
  readonly userTags = new Map<string, string[]>();
  readonly notes = new Map<string, string>();
  private formatsFailed = 0;
  readonly wav: Buffer;
  /** The Studio's effects backend (/api/fx/*). */
  readonly fx: FxMock;
  opts: ApiOptions;

  constructor(opts: Partial<ApiOptions> = {}) {
    this.opts = { ...DEFAULT_API_OPTIONS, ...opts };
    this.opts.model = { ...this.opts.model };
    this.opts.chains = { ...this.opts.chains };
    if (this.opts.realLibrary && opts.roots === undefined) this.opts.roots = [REAL_ROOT];
    this.wav = makeWav(
      this.opts.audioSeconds,
      this.opts.audioSampleRate,
      this.opts.audioFreqHz,
      this.opts.audioPauses,
      this.opts.audioChannels
    );
    this.fx = new FxMock(
      () => this.wav,
      () => this.opts.hangAudio
    );
  }

  /** Requests whose "METHOD /path" starts with the given prefix. */
  callsTo(prefix: string): string[] {
    return this.calls.filter((c) => c.startsWith(prefix));
  }

  private stats(): LibraryStats {
    const total = this.opts.total;
    return {
      total_files: total,
      ok_files: total,
      error_files: 0,
      missing_files: 0,
      total_chunks: total,
      total_duration_s: total * 2,
      total_duration_hours: (total * 2) / 3600,
      total_size_bytes: total * 200_000,
      embedding_model: "laion/larger_clap_general",
      embedding_dim: 512,
      roots: this.opts.roots,
      formats: { wav: total },
      favorites_count: this.favorites.size,
    };
  }

  private indexing(): IndexingProgress {
    if (this.opts.indexingError !== null) {
      return { ...IDLE, state: "error", error: this.opts.indexingError };
    }
    return this.opts.indexing
      ? { ...IDLE, state: "running", to_index_count: 10, indexed_ok: this.opts.scanDone }
      : IDLE;
  }

  private hit(i: number): SearchHit {
    const shape = this.opts.realLibrary ? realLibraryHit(i) : {};
    const h = makeHit(i, { ...shape, ...this.opts.hit });
    h.favorite = this.favorites.has(h.file_id);
    h.user_tags = this.userTags.get(h.file_id) ?? h.user_tags;
    h.note = this.notes.get(h.file_id) ?? h.note;
    return h;
  }

  async install(page: Page): Promise<void> {
    await page.route("**/api/**", (route) => this.handle(route));
  }

  private async handle(route: Route): Promise<void> {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    const m = req.method();
    this.calls.push(`${m} ${p}${url.search}`);
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    const library = () => ({
      roots: this.opts.roots,
      missing_roots: this.opts.missingRoots,
      stats: this.stats(),
      indexing: this.indexing(),
      is_local: this.opts.isLocal,
    });
    const hostOnly =
      !this.opts.isLocal &&
      (p === "/api/library/pick-folder" ||
        p === "/api/library/save" ||
        p.startsWith("/api/commands/") ||
        p.endsWith("/reveal") ||
        (p === "/api/chains" && m === "POST"));
    if (hostOnly) return json({ detail: "Only on the host machine" }, 403);
    if (await this.fx.handle(route, p, url)) return;
    if (p.startsWith("/api/chains") && !p.endsWith("/reveal")) {
      // backend/chain_routes.py; the checks are tested in tests/test_chain_files.py.
      const saved = this.opts.chains;
      if (m === "GET") return json({ chains: Object.keys(saved).sort() });
      const body = JSON.parse(req.postData() ?? "{}") as {
        name: string;
        chain: ChainFile;
        replace?: boolean;
      };
      if (p.endsWith("/open")) {
        return body.name === "Broken"
          ? json({ detail: "Not a chain file: it is not valid JSON (line 1)" }, 400)
          : json(saved[body.name]);
      }
      if (p.endsWith("/check")) return json(body.chain);
      if (p.endsWith("/file")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          headers: {
            "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(body.name)}.json`,
          },
          body: JSON.stringify(body.chain),
        });
      }
      const name = body.name.trim();
      if (name.includes("/")) return json({ detail: "A name cannot contain /" }, 400);
      const known = Object.keys(saved).find((n) => n.toLowerCase() === name.toLowerCase());
      if (known && !body.replace) return json({ detail: `A chain called '${known}' already exists.` }, 400);
      saved[known ?? name] = body.chain;
      return json({ name: known ?? name, replaced: known !== undefined });
    }

    if (p === "/api/model" && m === "GET") return json(this.opts.model);
    if ((p === "/api/search" || p.startsWith("/api/similar/")) && this.opts.searchDelayMs > 0) {
      await new Promise((r) => setTimeout(r, this.opts.searchDelayMs));
    }
    if (p === "/api/search") {
      const body = JSON.parse(req.postData() ?? "{}") as {
        offset?: number;
        k?: number;
        favorites_only?: boolean;
      };
      const offset = body.offset ?? 0;
      const k = body.k ?? 50;
      let ids = Array.from({ length: this.opts.total }, (_, i) => i);
      if (body.favorites_only) {
        ids = ids.filter((i) => this.favorites.has(`f${i}`));
      }
      const page = ids.slice(offset, offset + k).map((i) => this.hit(i));
      return json({ results: page, count: page.length, total: ids.length, offset });
    }
    if (p.startsWith("/api/similar/")) {
      const results = Array.from({ length: 10 }, (_, i) => this.hit(i + 1));
      return json({ results });
    }
    if (p === "/api/library" && m === "GET") {
      if (this.opts.libraryFailures > 0) {
        this.opts.libraryFailures -= 1;
        return json({ detail: "starting" }, 503);
      }
      return json(library());
    }
    if (p === "/api/library/pick-folder") return json({ path: "D:/Picked" });
    if (p === "/api/commands/roots_add" || p === "/api/commands/roots_remove") {
      return json({ roots: [], changed: true, removed_files: 0, indexing: {}, warnings: [] });
    }
    if (p === "/api/commands/rescan") return json({ roots: [], indexing: {}, files: {} });
    if (p === "/api/folders") {
      if (this.opts.realLibrary) {
        const counts = new Map<string, number>();
        for (let i = 0; i < this.opts.total; i++) {
          const f = realLibraryHit(i).folder as string;
          counts.set(f, (counts.get(f) ?? 0) + 1);
        }
        return json({ folders: [...counts].map(([path, count]) => ({ path, count })) });
      }
      return json({ folders: [{ path: "/lib/a", count: this.opts.total }] });
    }
    if (p === "/api/filters") {
      return json({
        formats: this.opts.realLibrary ? ["flac", "wav"] : ["wav"],
        roots: this.opts.realLibrary ? this.opts.roots : ["/lib"],
        sample_rates: [44100],
        channels: [1],
        min_duration_s: 0,
        max_duration_s: 10,
        min_lufs: -30,
        max_lufs: -5,
        user_tags: [],
      });
    }
    if (p.startsWith("/api/peaks/")) {
      return json({ peaks: Array.from({ length: 200 }, (_, i) => Math.abs(Math.sin(i / 5))) });
    }
    if (p.startsWith("/api/audio/")) {
      if (this.opts.hangAudio) return; // leave the request pending
      const range = req.headers()["range"];
      const w = this.wav;
      const mm = range ? /bytes=(\d+)-(\d*)/.exec(range) : null;
      if (mm) {
        const start = Number(mm[1]);
        const end = mm[2] ? Number(mm[2]) : w.length - 1;
        return route.fulfill({
          status: 206,
          headers: {
            "Content-Type": "audio/wav",
            "Accept-Ranges": "bytes",
            "Content-Range": `bytes ${start}-${end}/${w.length}`,
          },
          body: w.subarray(start, end + 1),
        });
      }
      return route.fulfill({
        status: 200,
        headers: { "Content-Type": "audio/wav", "Accept-Ranges": "bytes" },
        body: w,
      });
    }
    if (/^\/api\/commands\/(favorite|tag|note)$/.test(p)) {
      // The user-data commands for one sound, as the web app sends them.
      const body = JSON.parse(req.postData() ?? "{}") as {
        sounds?: string[];
        sound?: string;
        favorite?: boolean;
        add?: string[];
        remove?: string[];
        note?: string;
      };
      const id = body.sound ?? (body.sounds ?? [])[0];
      if (p.endsWith("/favorite")) {
        if (body.favorite !== false) this.favorites.add(id);
        else this.favorites.delete(id);
      } else if (p.endsWith("/tag")) {
        const drop = new Set((body.remove ?? []).map((t) => t.toLowerCase()));
        const tags = (this.userTags.get(id) ?? []).filter((t) => !drop.has(t.toLowerCase()));
        for (const t of body.add ?? []) {
          if (!tags.some((x) => x.toLowerCase() === t.toLowerCase())) tags.push(t);
        }
        this.userTags.set(id, tags);
      } else {
        this.notes.set(id, (body.note ?? "").trim());
      }
      const sound = {
        file_id: id,
        path: this.hit(Number(id.slice(1)) || 0).path,
        favorite: this.favorites.has(id),
        user_tags: this.userTags.get(id) ?? [],
        note: this.notes.get(id) ?? "",
      };
      return json({ count: 1, sounds: [sound] });
    }
    if (p.endsWith("/reveal")) {
      return this.opts.failReveal
        ? json({ detail: "The file could not be shown" }, 500)
        : json({ ok: true });
    }
    if (p === "/api/library/save") {
      if (this.opts.saveDelayMs > 0) {
        await new Promise((r) => setTimeout(r, this.opts.saveDelayMs));
      }
      if (this.opts.saveStatus >= 300) {
        return json({ detail: this.opts.saveErrorDetail }, this.opts.saveStatus);
      }
      const name = url.searchParams.get("name") ?? "saved";
      const ext = url.searchParams.get("format") ?? "wav";
      // The shape of backend/api.py `_store_in_library`: a stored file is not a search match.
      const hit = makeHit(999, {
        file_id: "f999",
        filename: `${name}.${ext}`,
        best_offset_s: 0,
        best_end_s: 2,
        clap_score: null,
        bm25_score: null,
        rrf_score: 1,
        has_match: false,
        match_level: null,
        close_match: null,
      });
      return json({ saved: true, hit });
    }
    if (p === "/api/output-formats") {
      if (this.formatsFailed < this.opts.formatsFailures) {
        this.formatsFailed += 1;
        return json({ detail: "Server unavailable" }, 500);
      }
      return json(OUTPUT_FORMATS);
    }
    if (p === "/api/transcode") {
      if (this.opts.saveDelayMs > 0) {
        await new Promise((r) => setTimeout(r, this.opts.saveDelayMs));
      }
      const fmt = url.searchParams.get("format") ?? "wav";
      const type = { wav: "audio/wav", flac: "audio/flac", mp3: "audio/mpeg" }[fmt] ?? "audio/ogg";
      return route.fulfill({ status: 200, headers: { "Content-Type": type }, body: fmt });
    }
    if (/^\/api\/files\/[^/]+\/stored-as$/.test(p)) {
      // A 16-bit, 44.1 kHz WAV, as the mock library's sounds are.
      const lossless = { bit_depth: 16, sample_rate: 44100 };
      return json({
        kind: "WAV",
        sample_rate: 44100,
        bit_depth: 16,
        float: false,
        outputs: {
          wav: lossless,
          flac: lossless,
          mp3: { bit_depth: null, sample_rate: 44100 },
          ogg: { bit_depth: null, sample_rate: 44100 },
          opus: { bit_depth: null, sample_rate: 48000 },
        },
      });
    }
    const fileMatch = /^\/api\/files\/([^/]+)$/.exec(p);
    if (fileMatch) {
      const id = decodeURIComponent(fileMatch[1]);
      const h = this.hit(Number(id.slice(1)) || 0);
      const detail: FileDetail = {
        file_id: h.file_id,
        path: h.path,
        root: h.root,
        filename: h.filename,
        format: h.format,
        duration_s: h.duration_s,
        sample_rate: h.sample_rate,
        channels: h.channels,
        lufs_integrated: h.lufs_integrated,
        peak_dbfs: h.peak_dbfs,
        loop_score: h.loop_score,
        tags: h.tags,
        search_text: h.search_text,
        favorite: h.favorite,
        user_tags: h.user_tags,
        note: h.note,
        size_bytes: 200_000,
        tags_summary: "",
        embedding_model: "laion/larger_clap_general",
        status: "ok",
        chunks: [{ chunk_idx: 0, start_s: 0, end_s: h.duration_s }],
      };
      return json(detail);
    }
    return json({});
  }
}

interface Fixtures {
  apiOptions: Partial<ApiOptions>;
  api: MockApi;
  /** The library page, loaded with results rendered. */
  app: Page;
  /** Uncaught page errors collected during the test; asserted empty on teardown. */
  pageErrors: string[];
}

export const test = base.extend<Fixtures>({
  apiOptions: [{}, { option: true }],
  pageErrors: async ({ page }, use) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await use(errors);
    expect(errors, "uncaught page errors").toEqual([]);
  },
  api: async ({ page, apiOptions }, use) => {
    const api = new MockApi(apiOptions);
    await api.install(page);
    await use(api);
  },
  app: async ({ page, api, pageErrors }, use) => {
    void api;
    void pageErrors;
    await page.goto("/");
    await page.locator(".sfx-row").first().waitFor();
    await use(page);
  },
});

export { expect };

/** Row locator by index in the results list. */
export const row = (page: Page, idx: number) => page.locator(".sfx-row").nth(idx);

/** Index of the currently selected row, or -1. */
export async function selectedIndex(page: Page): Promise<number> {
  return page.locator(".sfx-row").evaluateAll((rows) =>
    rows.findIndex((r) => r.classList.contains("selected"))
  );
}

/** Index of the row currently playing, or -1. */
export async function playingIndex(page: Page): Promise<number> {
  return page.locator(".sfx-row").evaluateAll((rows) =>
    rows.findIndex((r) => r.classList.contains("is-playing"))
  );
}

/** The Studio session in front (a replaced one may still be mounted, hidden, for Undo). */
export const studioShell = (page: Page) => page.locator(".sfx-editor-shell:visible");

/** The Studio page in front: the Loop/Variations sheet, or the edit page when no sheet covers it. */
export const studioFront = (page: Page) =>
  studioShell(page).locator(".sfx-studio-sheet, .sfx-studio-base:not([inert])");

/** The trim's IN field on the waveform (Keyboard Contract S21). */
export function trimStartField(page: Page): Locator {
  return studioShell(page).getByLabel("Trim start", { exact: true });
}

/** Move the trim's IN marker by typing a time into its field. */
export async function setTrimStart(page: Page, ms: number): Promise<void> {
  const field = trimStartField(page);
  await field.click();
  await field.fill(`${ms}ms`);
  await field.press("Enter");
  await expect(field).toHaveValue(`${(ms / 1000).toFixed(3)}s`);
  await expect(field).not.toBeFocused();
}

const PAGE_BUTTONS = {
  loop: "Create loop",
  variations: "Create variations",
  split: "Split at pauses",
} as const;

/** Close an open Loop / Variations / Split page with its Back button (no-op on the edit page). */
export async function backToEdit(page: Page): Promise<void> {
  if ((await studioShell(page).getAttribute("data-page")) !== "edit") {
    await studioShell(page).getByRole("button", { name: "Back", exact: true }).click();
    await expect(studioShell(page)).toHaveAttribute("data-page", "edit");
  }
}

/** Show the Edit or Create tab by clicking it (closing an open page first). */
export async function showTab(page: Page, name: "Edit" | "Create"): Promise<void> {
  await backToEdit(page);
  await studioShell(page).getByRole("tab", { name }).click();
}

/** Open the Loop, Variations or Split page with its Create button. */
export async function openPage(page: Page, which: keyof typeof PAGE_BUTTONS): Promise<void> {
  await showTab(page, "Create");
  await studioShell(page).getByRole("button", { name: PAGE_BUTTONS[which] }).click();
  await expect(studioShell(page)).toHaveAttribute("data-page", which);
}

/** Open the Create tab and click one of its page buttons ("Create loop", ...). */
export async function openFromCreate(page: Page, button: string): Promise<void> {
  await studioShell(page).getByRole("tab", { name: "Create" }).click();
  await studioShell(page).getByRole("button", { name: button }).click();
}

/** The module picker (Add module), shown in place of the chain's cards. */
export function modulePicker(page: Page): Locator {
  return studioShell(page).getByRole("region", { name: "Add module" });
}

/** Add a module to the Studio's chain by its name in the picker ("Clipper", "EQ", ...). */
export async function addModule(page: Page, label: string): Promise<void> {
  await studioShell(page).getByRole("button", { name: "Add module" }).click();
  await modulePicker(page).getByRole("option", { name: label, exact: true }).click();
  await expect(moduleCard(page, label)).toBeVisible();
}

/** Open the Studio and make an edit, so Save to Library (disabled on an untouched sound) is available. */
export async function openStudioEdited(page: Page): Promise<void> {
  await openStudio(page);
  await addModule(page, "Gain");
  // The edit triggers a backend render; a save started while it is pending races it.
  await renderSettled(page);
  await expect(page.getByRole("button", { name: "Save to Library" })).toBeEnabled();
}

/** A module's card in the chain row, by its label. */
export function moduleCard(page: Page, label: string): Locator {
  return studioShell(page).getByRole("region", { name: label, exact: true });
}

/** A module's row in the chain list, by its label. */
export function moduleRow(page: Page, label: string): Locator {
  return studioShell(page).locator(".sfx-chain-row").filter({
    has: page.getByRole("button", { name: label, exact: true }),
  });
}

/** Type a value into a knob of a module card via its readout. */
export async function setKnob(page: Page, card: string, knob: string, value: string): Promise<void> {
  await moduleCard(page, card).getByRole("button", { name: `${knob} value, type to set` }).click();
  const input = moduleCard(page, card).getByRole("textbox", { name: `${knob} value` });
  await input.fill(value);
  await input.press("Enter");
}

/** Wait until the Studio has no backend render pending (its stage is not aria-busy). */
export async function renderSettled(page: Page): Promise<void> {
  await expect(studioShell(page).locator(".sfx-editor-stage-view[aria-busy]")).toHaveCount(0);
}

/**
 * Open the Studio for the selected row (E) and wait until the audio has
 * decoded (Download enables once processed channels exist). Pass
 * `waitDecoded: false` when the audio fetch is deliberately hung.
 */
export async function openStudio(
  page: Page,
  { waitDecoded = true }: { waitDecoded?: boolean } = {}
): Promise<void> {
  await page.keyboard.press("e");
  await studioShell(page).waitFor();
  if (waitDecoded) {
    await expect(downloadButton(page)).toBeEnabled();
  }
}

/**
 * Fire a synthetic keydown at the active element and report whether any
 * handler called preventDefault (Playwright can't observe that directly).
 */
export interface KeyInit {
  key: string;
  code: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  repeat?: boolean;
}

export async function keydownPrevented(page: Page, init: KeyInit): Promise<boolean> {
  return page.evaluate((i) => {
    const target = document.activeElement ?? document.body;
    const ev = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...i });
    target.dispatchEvent(ev);
    return ev.defaultPrevented;
  }, init);
}

// ---------------------------------------------------------------------------
// Keyboard-contract helpers (see docs/testing/keyboard-contract.md)
// ---------------------------------------------------------------------------

/** The footer status bar (library and Studio both render one). */
export const statusbar = (page: Page) => page.locator(".sfx-statusbar:visible");

/** The inspector drawer of the library view. */
export const inspector = (page: Page) => page.locator(".sfx-inspector");

/** The Studio's hero play/pause button; `.playing` while audio runs. */
export const studioPlayButton = (page: Page) =>
  studioFront(page).locator(".sfx-tp-play-btn:visible");

/** The Studio transport's position readout, in seconds. */
export async function playheadSeconds(page: Page): Promise<number> {
  const text = (await studioFront(page).locator(".sfx-tp-time:visible span").first().textContent()) ?? "";
  const [m, s] = text.split(":");
  return Number(m) * 60 + Number(s);
}

/**
 * Wait until the Studio playhead has jumped back `times` times while playing: a loop came round
 * (a jump made by picking another region counts too). Proves looping without a fixed wait.
 */
export async function playheadWraps(page: Page, times = 1, timeout = 10_000): Promise<void> {
  let last = await playheadSeconds(page);
  let wraps = 0;
  await expect
    .poll(
      async () => {
        const now = await playheadSeconds(page);
        if (now < last) wraps++;
        last = now;
        return wraps;
      },
      { timeout, intervals: [50] }
    )
    .toBeGreaterThanOrEqual(times);
}

/** Wait until the Studio playhead has moved on by `seconds` from where it is now. */
export async function playheadAdvances(page: Page, seconds = 0.2): Promise<void> {
  const from = await playheadSeconds(page);
  await expect.poll(() => playheadSeconds(page), { intervals: [50] }).toBeGreaterThanOrEqual(from + seconds);
}

/** The Studio toolbar's Download button (opens the Download dialog). */
export const downloadButton = (page: Page) => page.getByRole("button", { name: "Download", exact: true });

/** The Studio's "Download" dialog (name and format). */
export const downloadDialog = (page: Page) => page.getByRole("dialog", { name: "Download", exact: true });

/** The app bar tabs. */
export const libraryTab = (page: Page) => page.getByRole("tab", { name: "Library" });
export const studioTab = (page: Page) => page.getByRole("tab", { name: /^Studio/ });

/** The Studio's "Save to library" dialog. */
export const saveDialog = (page: Page) => page.getByRole("dialog", { name: "Save to library" });

/** Open a folded row of the Save / Download dialog ("Format", "Files", "Included"); no-op if open. */
export async function openDialogRow(dialog: Locator, row: string): Promise<void> {
  const head = dialog.locator(".ds-disclosure-head").filter({
    has: dialog.page().locator(".ds-disclosure-label", { hasText: new RegExp(`^${row}$`) }),
  });
  if ((await head.getAttribute("aria-expanded")) !== "true") {
    await head.click();
  }
  await expect(head).toHaveAttribute("aria-expanded", "true");
}

/** The Library folders modal. */
export const foldersModal = (page: Page) => page.getByRole("dialog", { name: "Library folders" });

/** Save requests recorded so far (all Save to Library posts). */
export function saveCalls(api: MockApi): string[] {
  return api.calls.filter((c) => c.startsWith("POST /api/library/save"));
}

/**
 * Round-trip one request through the mock so every earlier request has been
 * recorded; makes "nothing was sent" assertions deterministic without sleeping.
 */
export async function flushApi(page: Page): Promise<void> {
  await page.evaluate(() => fetch("/api/folders").then((r) => r.json()));
}

/**
 * Press Tab (or Shift+Tab) until `target` has focus, using real keyboard
 * navigation. Throws if it is not reached within `max` presses.
 */
export async function tabTo(
  page: Page,
  target: Locator,
  { shift = false, max = 80 }: { shift?: boolean; max?: number } = {}
): Promise<void> {
  const handle = await target.elementHandle();
  if (!handle) throw new Error("tabTo: target not found");
  for (let i = 0; i < max; i++) {
    const hit = await handle.evaluate((el) => el === document.activeElement);
    if (hit) return;
    await page.keyboard.press(shift ? "Shift+Tab" : "Tab");
  }
  if (!(await handle.evaluate((el) => el === document.activeElement))) {
    throw new Error(`tabTo: did not reach target in ${max} Tab presses`);
  }
}

/**
 * Hold a key down for `repeats` keydowns (the 2nd and later have
 * `repeat: true`, like OS auto-repeat), then release it.
 */
export async function holdKey(page: Page, key: string, repeats: number): Promise<void> {
  for (let i = 0; i < repeats; i++) await page.keyboard.down(key);
  await page.keyboard.up(key);
}

/** Accessible name of the focused element ("" if none), for focus-order asserts. */
export async function focusedName(page: Page): Promise<string> {
  return page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el || el === document.body) return "";
    return (
      el.getAttribute("aria-label") ||
      (el instanceof HTMLInputElement && el.id) ||
      (el.textContent ?? "").trim() ||
      el.tagName.toLowerCase()
    );
  });
}
