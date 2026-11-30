/**
 * Minimal ZIP writer (stored, no compression) for downloading several Studio
 * outputs as one file. Audio barely deflates, so storing costs little and
 * needs no dependency. No ZIP64: the archive and every entry stay under 4 GiB.
 */

export interface ZipEntry {
  name: string;
  data: Blob;
}

const MAX_ZIP_BYTES = 0xffffffff;

let crcTable: Uint32Array | null = null;

function table(): Uint32Array {
  if (crcTable) {
    return crcTable;
  }
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    t[n] = c >>> 0;
  }
  crcTable = t;
  return t;
}

export function crc32(bytes: Uint8Array): number {
  const t = table();
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) {
    c = t[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function dosDateTime(d: Date): { time: number; date: number } {
  const year = Math.max(1980, d.getFullYear());
  return {
    time: (d.getHours() << 11) | (d.getMinutes() << 5) | Math.floor(d.getSeconds() / 2),
    date: ((year - 1980) << 9) | ((d.getMonth() + 1) << 5) | d.getDate(),
  };
}

/** Entry names must be unique; a repeated name gets " (2)", " (3)", ... before its extension. */
export function uniqueNames(names: readonly string[]): string[] {
  const seen = new Set<string>();
  return names.map((name) => {
    let candidate = name;
    let n = 2;
    while (seen.has(candidate.toLowerCase())) {
      const dot = name.lastIndexOf(".");
      candidate =
        dot > 0 ? `${name.slice(0, dot)} (${n})${name.slice(dot)}` : `${name} (${n})`;
      n++;
    }
    seen.add(candidate.toLowerCase());
    return candidate;
  });
}

export async function buildZip(entries: readonly ZipEntry[], now = new Date()): Promise<Blob> {
  const { time, date } = dosDateTime(now);
  const enc = new TextEncoder();
  const parts: BlobPart[] = [];
  const central: Uint8Array[] = [];
  let offset = 0;
  const names = uniqueNames(entries.map((e) => e.name));

  for (let i = 0; i < entries.length; i++) {
    const nameBytes = enc.encode(names[i]);
    const data = new Uint8Array(await entries[i].data.arrayBuffer());
    const crc = crc32(data);
    const size = data.length;
    if (offset + 30 + nameBytes.length + size > MAX_ZIP_BYTES) {
      throw new RangeError("The zip would be over 4 GB; download fewer files at once");
    }

    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true); // version needed
    local.setUint16(6, 0x0800, true); // UTF-8 names
    local.setUint16(8, 0, true); // stored
    local.setUint16(10, time, true);
    local.setUint16(12, date, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, size, true);
    local.setUint32(22, size, true);
    local.setUint16(26, nameBytes.length, true);
    local.setUint16(28, 0, true);
    parts.push(local.buffer, nameBytes, data);

    const cd = new DataView(new ArrayBuffer(46));
    cd.setUint32(0, 0x02014b50, true);
    cd.setUint16(4, 20, true); // version made by
    cd.setUint16(6, 20, true);
    cd.setUint16(8, 0x0800, true);
    cd.setUint16(10, 0, true);
    cd.setUint16(12, time, true);
    cd.setUint16(14, date, true);
    cd.setUint32(16, crc, true);
    cd.setUint32(20, size, true);
    cd.setUint32(24, size, true);
    cd.setUint16(28, nameBytes.length, true);
    // extra, comment, disk, internal attrs, external attrs: 0
    cd.setUint32(42, offset, true);
    const rec = new Uint8Array(46 + nameBytes.length);
    rec.set(new Uint8Array(cd.buffer), 0);
    rec.set(nameBytes, 46);
    central.push(rec);

    offset += 30 + nameBytes.length + size;
  }

  const cdSize = central.reduce((n, r) => n + r.length, 0);
  if (offset + cdSize + 22 > MAX_ZIP_BYTES || entries.length > 0xffff) {
    throw new RangeError("The zip would be over 4 GB; download fewer files at once");
  }
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true);
  end.setUint16(10, entries.length, true);
  end.setUint32(12, cdSize, true);
  end.setUint32(16, offset, true);
  parts.push(...central, end.buffer);
  return new Blob(parts, { type: "application/zip" });
}
