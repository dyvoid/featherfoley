/** Folder paths as the library UI compares them: forward slashes, no trailing slash. */
export const folderPath = (p: string): string => p.replace(/\\/g, "/").replace(/\/+$/, "");

/** The case-insensitive key of a folder path (Windows paths compare without case). */
export const folderKey = (p: string): string => folderPath(p).toLowerCase();

/** `path` is `folder` itself or lies anywhere under it. */
export function isInFolder(path: string, folder: string): boolean {
  const p = folderKey(path);
  const f = folderKey(folder);
  return p === f || p.startsWith(`${f}/`);
}
