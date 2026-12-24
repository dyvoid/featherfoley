/** Client for saved effects chains, /api/chains (ADR 0043). The backend checks every chain. */
import { failureReason } from "../../api";
import type { ChainFile } from "./model";

async function send(path: string, body?: unknown): Promise<Response> {
  const res = await fetch(`/api/chains${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  return res;
}

/** The saved chains' names, read from the folder now. */
export async function chainNames(): Promise<string[]> {
  const res = await fetch("/api/chains");
  if (!res.ok) {
    throw new Error(await failureReason(res));
  }
  return ((await res.json()) as { chains: string[] }).chains;
}

export async function openChain(name: string): Promise<ChainFile> {
  return (await (await send("/open", { name })).json()) as ChainFile;
}

/** Save under `name` on the host; returns the name it has there. */
export async function saveChain(name: string, chain: ChainFile, replace: boolean): Promise<string> {
  return ((await (await send("", { name, chain, replace })).json()) as { name: string }).name;
}

/** Open the chains folder in Explorer, on the host. */
export async function revealChains(): Promise<void> {
  await send("/reveal");
}

/** The chain as a file to keep on this machine, with the file name the backend gives it. */
export async function chainDownload(
  name: string,
  chain: ChainFile
): Promise<{ blob: Blob; fileName: string }> {
  const res = await send("/file", { name, chain });
  const encoded = /filename\*=UTF-8''([^;]+)/.exec(res.headers.get("Content-Disposition") ?? "");
  return {
    blob: await res.blob(),
    fileName: encoded ? decodeURIComponent(encoded[1]) : "chain.json",
  };
}

/** Far above any real chain, as on the backend: a wrong pick is refused, not read. */
const MAX_FILE_BYTES = 2_000_000;

/** A chain file picked on this machine. */
export async function readChainFile(file: File): Promise<ChainFile> {
  let chain: unknown = null;
  if (file.size <= MAX_FILE_BYTES) {
    try {
      chain = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
    } catch {
      // Not JSON: said below, as for JSON that is no object.
    }
  }
  if (!chain || typeof chain !== "object" || Array.isArray(chain)) {
    throw new Error(`${file.name} is not a chain file`);
  }
  return (await (await send("/check", { chain })).json()) as ChainFile;
}
