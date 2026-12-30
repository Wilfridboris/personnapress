/** Copy and constants for connecting a YouTube channel (UX file ux-youtube-shorts-2026-12-30, sections A3 to A6). */

/**
 * Google is still reviewing the app, so its warning page can show and the card
 * explains it. Set to false once Google has approved PersonPress.
 */
export const YOUTUBE_REVIEW_PENDING = true;

export const YOUTUBE_TERMS_URL = "https://www.youtube.com/t/terms";
export const YOUTUBE_AUDIENCE_HELP_URL = "https://support.google.com/youtube/answer/9528076";
/** Where a person removes an app from their Google account. */
export const GOOGLE_PERMISSIONS_URL = "https://security.google.com/settings/security/permissions";

export const YOUTUBE_NOT_AVAILABLE = "Connecting YouTube is not available yet.";
export const YOUTUBE_FAILED = "YouTube connection failed. Try again.";
export const YOUTUBE_CANCELLED = "YouTube was not connected, because the request was cancelled at Google.";
export const YOUTUBE_NO_CODE = "Google did not finish the sign-in. Try connecting again.";
export const YOUTUBE_CONNECTED = "YouTube connected.";
export const YOUTUBE_CANNOT_UPLOAD =
  "YouTube is connected, but PersonPress cannot upload yet. Reconnect and tick both boxes.";
export const YOUTUBE_CANNOT_UPLOAD_CHANGED = `${YOUTUBE_CANNOT_UPLOAD} This is a different channel from the one connected before.`;
export const YOUTUBE_TICK_BOTH =
  "Google shows two boxes to tick. Tick both, so PersonPress can upload your Shorts and show which channel is connected.";
export const YOUTUBE_NOT_CONFIRMED =
  "YouTube is disconnected here, but Google did not confirm. Remove PersonPress in your Google account too.";

/**
 * What the Connections page still has to do after the return from Google:
 * "1" asks whether the channel is made for kids, "changed" asks it about
 * another channel than before, "no_upload" says that the upload box was not
 * ticked, "no_upload_changed" also that it is another channel.
 */
export const YOUTUBE_SETUP_PARAM = "youtube_setup";
const YOUTUBE_SETUPS = ["1", "changed", "no_upload", "no_upload_changed"] as const;
export type YouTubeSetup = (typeof YOUTUBE_SETUPS)[number];
export type YouTubeQuestion = Extract<YouTubeSetup, "1" | "changed">;

export function parseYouTubeSetup(raw: string | null): YouTubeSetup | null {
  return YOUTUBE_SETUPS.find((setup) => setup === raw) ?? null;
}
