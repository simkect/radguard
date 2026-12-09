// Minimal ZIP central-directory reader used for the client-side ingestion gate.
// It never writes anything and never trusts local header values: only the
// central directory is read, mirroring the fields the server gate checks.

export interface ZipEntryInfo {
  name: string;
  compressed: number;
  uncompressed: number;
  ratio: number;
}

export interface ZipInspection {
  ok: boolean;
  error: string | null;
  entries: ZipEntryInfo[];
  entryCount: number;
  totalUncompressed: number;
  worstRatio: number;
  forbidden: string[];
  missingParts: string[];
  zip64: boolean;
}

export const INGEST_LIMITS = {
  maxBytes: 5 * 1024 * 1024,
  maxUncompressed: 50 * 1024 * 1024,
  maxRatio: 100,
  maxEntries: 500,
  requiredParts: ["word/document.xml", "word/styles.xml"],
  forbiddenParts: ["vbaProject.bin", "vbaData.xml", "embeddings/", "activeX/"],
} as const;

const EOCD_SIGNATURE = 0x06054b50;
const CENTRAL_SIGNATURE = 0x02014b50;

export function inspectZip(buffer: ArrayBuffer): ZipInspection {
  const empty = (error: string): ZipInspection => ({
    ok: false,
    error,
    entries: [],
    entryCount: 0,
    totalUncompressed: 0,
    worstRatio: 0,
    forbidden: [],
    missingParts: [...INGEST_LIMITS.requiredParts],
    zip64: false,
  });

  if (buffer.byteLength < 22) return empty("file is too small to be an OOXML/ZIP container");
  const view = new DataView(buffer);
  const length = buffer.byteLength;

  let eocd = -1;
  const stop = Math.max(0, length - 22 - 65535);
  for (let offset = length - 22; offset >= stop; offset -= 1) {
    if (view.getUint32(offset, true) === EOCD_SIGNATURE) {
      eocd = offset;
      break;
    }
  }
  if (eocd === -1) return empty("ZIP end-of-central-directory record not found");

  const entryCount = view.getUint16(eocd + 10, true);
  const centralOffset = view.getUint32(eocd + 16, true);
  if (entryCount === 0xffff || centralOffset === 0xffffffff) {
    const inspection = empty("ZIP64 container: client pre-check not supported");
    inspection.zip64 = true;
    return inspection;
  }
  if (centralOffset >= length) return empty("ZIP central directory offset is outside the file");

  const decoder = new TextDecoder("utf-8");
  const entries: ZipEntryInfo[] = [];
  let cursor = centralOffset;
  for (let index = 0; index < entryCount; index += 1) {
    if (cursor + 46 > length) return empty("truncated ZIP central directory");
    if (view.getUint32(cursor, true) !== CENTRAL_SIGNATURE) {
      return empty("invalid ZIP central directory entry signature");
    }
    const compressed = view.getUint32(cursor + 20, true);
    const uncompressed = view.getUint32(cursor + 24, true);
    const nameLength = view.getUint16(cursor + 28, true);
    const extraLength = view.getUint16(cursor + 30, true);
    const commentLength = view.getUint16(cursor + 32, true);
    const nameStart = cursor + 46;
    if (nameStart + nameLength > length) return empty("truncated ZIP entry name");
    const name = decoder.decode(new Uint8Array(buffer, nameStart, nameLength));
    const ratio = uncompressed / Math.max(compressed, 1);
    entries.push({ name, compressed, uncompressed, ratio });
    cursor = nameStart + nameLength + extraLength + commentLength;
  }

  const names = new Set(entries.map((entry) => entry.name));
  const forbidden = entries
    .map((entry) => entry.name)
    .filter((name) =>
      INGEST_LIMITS.forbiddenParts.some((part) => name.toLowerCase().includes(part.toLowerCase())),
    );
  const missingParts = INGEST_LIMITS.requiredParts.filter((part) => !names.has(part));
  const totalUncompressed = entries.reduce((sum, entry) => sum + entry.uncompressed, 0);
  const worstRatio = entries.reduce((worst, entry) => Math.max(worst, entry.ratio), 0);
  const tooMany = entries.length > INGEST_LIMITS.maxEntries;
  const tooLarge = totalUncompressed > INGEST_LIMITS.maxUncompressed;
  const ratioBad = worstRatio > INGEST_LIMITS.maxRatio;

  return {
    ok: !tooMany && !tooLarge && !ratioBad && forbidden.length === 0 && missingParts.length === 0,
    error: null,
    entries,
    entryCount: entries.length,
    totalUncompressed,
    worstRatio,
    forbidden,
    missingParts,
    zip64: false,
  };
}
