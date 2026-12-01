/**
 * Content fingerprint of a local recording (Epic 31, Story 31.2).
 *
 * Scheme "v1": SHA-256 over the file size (8 bytes, little endian) followed
 * by up to 16 sampled byte ranges of 64 KiB, evenly spaced from the first byte
 * to the last (the first and last ranges are always included). Files up to
 * 1 MiB are hashed whole. The result is `v1:<byte size>:<64 hex chars>`.
 *
 * Cost: at most 1 MiB is read whatever the file size, so a multi-gigabyte
 * recording is fingerprinted in milliseconds.
 *
 * Trade-off: two different files of the same size that are identical in
 * every sampled range collide. Re-encodes, trims, and different recordings
 * change the header, the end (MP4 index or WebM cues), and the sampled
 * ranges, so a collision needs a deliberate edit of unsampled bytes only;
 * the result is reopening the wrong recording's metadata, which the size and
 * duration shown to the user make visible. A full-file hash would remove the
 * risk but read gigabytes on every open.
 */

export const FINGERPRINT_VERSION = "v1";
export const FINGERPRINT_SAMPLE_BYTES = 64 * 1024;
export const FINGERPRINT_SAMPLES = 16;
export const FINGERPRINT_WHOLE_FILE_BYTES = 1024 * 1024;

const PATTERN = /^v1:[0-9]{1,20}:[0-9a-f]{64}$/;

export type Digest = (data: ArrayBuffer) => Promise<ArrayBuffer>;

const sha256: Digest = (data) => globalThis.crypto.subtle.digest("SHA-256", data);

/** Byte ranges `[start, end)` read for a file of `size` bytes. */
export function fingerprintRanges(size: number): Array<[number, number]> {
  if (size <= 0) return [];
  if (size <= FINGERPRINT_WHOLE_FILE_BYTES) return [[0, size]];
  const ranges: Array<[number, number]> = [];
  const lastStart = size - FINGERPRINT_SAMPLE_BYTES;
  for (let i = 0; i < FINGERPRINT_SAMPLES; i += 1) {
    const start = Math.floor((lastStart * i) / (FINGERPRINT_SAMPLES - 1));
    ranges.push([start, start + FINGERPRINT_SAMPLE_BYTES]);
  }
  return ranges;
}

async function readRange(file: Blob, start: number, end: number): Promise<Uint8Array> {
  return new Uint8Array(await file.slice(start, end).arrayBuffer());
}

/** Compute the "v1" fingerprint of a local file. */
export async function computeFileFingerprint(
  file: Blob,
  digest: Digest = sha256,
  read: (file: Blob, start: number, end: number) => Promise<Uint8Array> = readRange,
): Promise<string> {
  const ranges = fingerprintRanges(file.size);
  const total = 8 + ranges.reduce((sum, [s, e]) => sum + (e - s), 0);
  const data = new Uint8Array(total);
  new DataView(data.buffer).setBigUint64(0, BigInt(file.size), true);
  let offset = 8;
  for (const [start, end] of ranges) {
    const bytes = await read(file, start, end);
    data.set(bytes.subarray(0, end - start), offset);
    offset += end - start;
  }
  const hash = new Uint8Array(await digest(data.buffer));
  const hex = Array.from(hash, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${FINGERPRINT_VERSION}:${file.size}:${hex}`;
}

export function isFingerprint(value: string): boolean {
  return PATTERN.test(value);
}
