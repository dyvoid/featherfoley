/*
 * Studio effects render benchmark (ADR 0011, milestone FX1).
 *
 * Open the app in a browser (on the server machine, and on a LAN machine), open DevTools
 * (F12) > Console, paste this whole file and press Enter. It uploads synthetic audio,
 * renders a few chains through /api/fx/render as float32 and as scaled int16, and prints a
 * table. Nothing is saved; the test sources are deleted at the end. Takes a minute or two
 * (the 10-minute case moves about 230 MB per float32 render).
 */
(async () => {
  const SR = 48000;
  const LENGTHS_S = [5, 60, 600];
  const REPS = 3;

  const mod = (id, type, params = {}) => ({ id, type, version: 1, params });
  // `salt` changes a parameter so that module and everything after it render again.
  const eq = (salt = 0) =>
    mod("eq", "eq", {
      hp: { on: true, freq_hz: 80, slope: 48 },
      low: { gain_db: 3 },
      mid: { gain_db: -4 + salt * 0.01, q: 2 },
      high: { gain_db: 2 },
      lp: { on: true, freq_hz: 12000, slope: 48 },
    });
  const full = (eqSalt = 0, fadeSalt = 0) => [
    mod("dc", "dc_remove"),
    eq(eqSalt),
    mod("clip", "soft_clip", { reduction_db: 4 }),
    mod("gain", "gain", { gain_db: 1 }),
    mod("fades", "fades", { fade_in_ms: 10 + fadeSalt, fade_out_ms: 200 }),
  ];

  function signal(seconds) {
    const n = seconds * SR;
    const out = new Float32Array(2 * n);
    let s = 1;
    for (let i = 0; i < n; i++) {
      s = (s * 16807) % 2147483647;
      const noise = (s / 2147483647 - 0.5) * 0.3;
      const t = i / SR;
      out[i] = 0.4 * Math.sin(2 * Math.PI * 220 * t) + noise;
      out[n + i] = 0.3 * Math.sin(2 * Math.PI * 330 * t) - noise;
    }
    return out;
  }

  async function timed(fn) {
    const t0 = performance.now();
    const v = await fn();
    return [performance.now() - t0, v];
  }

  async function renderOnce(sourceId, modules, format) {
    const r = await fetch(`/api/fx/render?format=${format}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source_id: sourceId, chain: { modules } }),
    });
    if (!r.ok) throw new Error(`render ${r.status}: ${await r.text()}`);
    const buf = await r.arrayBuffer();
    let audio;
    if (format === "f32") {
      audio = new Float32Array(buf);
    } else {
      const ints = new Int16Array(buf);
      const k = Number(r.headers.get("X-Fx-Scale")) / 32767;
      audio = new Float32Array(ints.length);
      for (let i = 0; i < ints.length; i++) audio[i] = ints[i] * k;
    }
    return {
      serverMs: Number(r.headers.get("X-Fx-Render-Ms")),
      rendered: Number(r.headers.get("X-Fx-Rendered-Modules")),
      mb: buf.byteLength / 1e6,
      samples: audio.length,
    };
  }

  const median = (a) => [...a].sort((x, y) => x - y)[Math.floor(a.length / 2)];
  const rows = [];
  for (const seconds of LENGTHS_S) {
    let body = signal(seconds);
    const [uploadMs, reg] = await timed(async () => {
      const r = await fetch(`/api/fx/sources/upload?channels=2&sample_rate=${SR}`, {
        method: "POST",
        body: new Blob([body]), // a Blob streams; a 230 MB typed array body can crash the tab
      });
      if (!r.ok) throw new Error(`upload ${r.status}: ${await r.text()}`);
      return r.json();
    });
    rows.push({ length: `${seconds}s`, case: "upload source (f32)", format: "f32", roundTripMs: uploadMs.toFixed(0), serverMs: "", rendered: "", MB: (body.byteLength / 1e6).toFixed(1) });
    body = null; // let the browser free it before the renders

    let salt = 0; // every uncached render gets parameters no earlier request used
    const cases = [
      ["dry (no modules)", () => []],
      ["EQ 5 bands, rendered", () => [eq(++salt)]],
      ["full chain (5 modules), all rendered", () => full(++salt)],
      ["full chain, last module changed", () => full(0, ++salt)],
      ["full chain, all cached", () => full(0, 0)],
    ];
    for (const format of ["f32", "i16"]) {
      await renderOnce(reg.source_id, full(0, 0), format); // warm the cache
      for (const [name, chainFor] of cases) {
        const trips = [];
        const server = [];
        let last;
        for (let i = 0; i < REPS; i++) {
          const [ms, res] = await timed(() => renderOnce(reg.source_id, chainFor(), format));
          trips.push(ms);
          server.push(res.serverMs);
          last = res;
        }
        rows.push({ length: `${seconds}s`, case: name, format, roundTripMs: median(trips).toFixed(0), serverMs: median(server).toFixed(1), rendered: last.rendered, MB: last.mb.toFixed(1) });
      }
    }
    await fetch(`/api/fx/sources/${reg.source_id}`, { method: "DELETE" });
  }
  console.table(rows);
  console.log("Copy the table (right-click > Copy object on the array below) and send it back.");
  console.log(JSON.stringify(rows));
})();
