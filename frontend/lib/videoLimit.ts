/**
 * The largest video PersonPress takes, for the text of public pages and for
 * the size of exported clips. Must equal the API's `VIDEO_UPLOAD_MAX_BYTES`,
 * and storage must allow it. Set `NEXT_PUBLIC_VIDEO_MAX_MB` when the site is
 * built; without it the limit is the API's default, 1 GB.
 *
 * An upload is checked against the limits the API sends, not against this.
 */
const DEFAULT_MB = 1000;

function maxMb(): number {
  const mb = Number(process.env.NEXT_PUBLIC_VIDEO_MAX_MB);
  return Number.isFinite(mb) && mb > 0 ? Math.min(mb, DEFAULT_MB) : DEFAULT_MB;
}

export const videoMaxBytes = (): number => maxMb() * 1_000_000;

export const videoMaxLabel = (): string => (maxMb() >= 1000 ? `${maxMb() / 1000} GB` : `${maxMb()} MB`);
