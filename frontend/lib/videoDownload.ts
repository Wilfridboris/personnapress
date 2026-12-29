/** Saving a stored video to the computer. */

/** A safe download file name from a title. */
export function downloadName(title: string | null | undefined): string {
  const base = (title ?? "").replace(/[\\/:*?"<>|\u0000-\u001f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 80);
  return `${base || "clip"}.mp4`;
}

/** Supabase serves a public object as an attachment with this query parameter. */
export function publicDownloadUrl(url: string, name: string): string {
  try {
    const u = new URL(url);
    u.searchParams.set("download", name);
    return u.toString();
  } catch {
    return url;
  }
}

/** Where the browser saves a Campaign video from, under the name it was uploaded with. */
export function videoDownloadUrl(video: { url: string | null; filename: string | null }): string | null {
  if (!video.url) return null;
  const name = video.filename?.trim() || "video";
  // MP4 or MOV: the stored file knows, when the name does not say it.
  const ending = /\.[a-z0-9]{2,4}$/i;
  return publicDownloadUrl(video.url, ending.test(name) ? name : `${name}${video.url.split("?")[0].match(ending)?.[0] ?? ".mp4"}`);
}
