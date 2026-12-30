import { OTHER_YOUTUBE_MAY_RECONNECT } from "@/lib/connectionCard";

/**
 * Copy for deleting a Client (kit 4.4 ConfirmDialog): what goes with it, with
 * real counts, and the toast that names the Client now active.
 */

export interface DeleteClientCounts {
  campaigns: number;
  hasBrandVoice: boolean;
  samples: number;
  /** Connected platforms; null when the count could not be loaded. */
  connections: number | null;
  /** Its YouTube access ends while another Client has YouTube too (`endsAccessBesideOtherClient`). */
  otherYouTubeMayReconnect?: boolean;
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** One line per thing removed; lines with nothing to remove are left out. */
export function deleteClientConsequences({
  campaigns,
  hasBrandVoice,
  samples,
  connections,
  otherYouTubeMayReconnect = false,
}: DeleteClientCounts): string[] {
  const lines: string[] = [];
  if (campaigns > 0) {
    lines.push(campaigns === 1 ? "1 Campaign and its posts" : `${campaigns} Campaigns and their posts`);
  }
  if (hasBrandVoice) {
    lines.push(samples > 0 ? `The brand voice and its ${plural(samples, "sample", "samples")}` : "The brand voice");
  } else if (samples > 0) {
    lines.push(plural(samples, "writing sample", "writing samples"));
  }
  if (connections === null) {
    lines.push("Its connections and their tokens");
  } else if (connections > 0) {
    lines.push(connections === 1 ? "1 connection and its token" : `${connections} connections and their tokens`);
  }
  lines.push("Uploaded files and images");
  if (otherYouTubeMayReconnect) lines.push(OTHER_YOUTUBE_MAY_RECONNECT);
  return lines;
}

/**
 * After a delete: names the Client now active, or asks for a new one when none
 * is left. A Client that was not the active one changes nothing else.
 */
export function deletedClientToast(deletedName: string, wasActive: boolean, nextName: string | null): string {
  if (!wasActive) return `Deleted ${deletedName}.`;
  return nextName
    ? `Deleted ${deletedName}. ${nextName} is now your active Client.`
    : `Deleted ${deletedName}. Add a Client to keep going.`;
}
