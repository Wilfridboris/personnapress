/**
 * "Post my media" step 2 choices kept in sessionStorage per Client (batch 10,
 * s30), so a trip to Connections and the OAuth round trip find the same ticks,
 * formats and note. Only what the person changed is kept: a platform they never
 * touched follows the plan's default, so a newly connected platform shows
 * ticked when the media fits it.
 *
 * The choices belong to one batch of files: they are saved with the set of
 * ready tokens and read back only for that same set, so adding or removing a
 * file, or a new batch, starts from the plan's defaults again.
 */

export const NOTE_MAX_LENGTH = 2000;

export interface MediaChoices {
  /** Platforms the person ticked (true) or unticked (false). */
  picked: Record<string, boolean>;
  /** The format the person chose per platform. */
  formats: Record<string, string>;
  /** "Anything to say about it?" */
  note: string;
}

interface StoredChoices extends MediaChoices {
  v: 2;
  /** `batchKey` of the files these choices were made for. */
  batch: string;
}

/** The batch the choices belong to: the ready tokens as a set (order ignored). */
export function batchKey(tokens: readonly string[]): string {
  return [...new Set(tokens)].sort().join("\n");
}

export const EMPTY_CHOICES: MediaChoices = { picked: {}, formats: {}, note: "" };

export const choicesStorageKey = (clientId: string) => `personnapress:media-choices:${clientId}`;

function storage(): Storage | null {
  try {
    return typeof window !== "undefined" ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

function record<T>(raw: unknown, keep: (v: unknown) => v is T): Record<string, T> {
  const out: Record<string, T> = {};
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out;
  for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
    if (k && keep(v)) out[k] = v;
  }
  return out;
}

const isBool = (v: unknown): v is boolean => typeof v === "boolean";
const isText = (v: unknown): v is string => typeof v === "string" && v.length > 0;

/**
 * The saved choices for a Client and this batch, or empty ones when nothing
 * usable is stored. Choices saved for another batch are cleared.
 */
export function readMediaChoices(clientId: string, batch: string): MediaChoices {
  const store = storage();
  if (!store) return { ...EMPTY_CHOICES };
  let parsed: unknown;
  try {
    parsed = JSON.parse(store.getItem(choicesStorageKey(clientId)) ?? "null");
  } catch {
    return { ...EMPTY_CHOICES };
  }
  if (!parsed || typeof parsed !== "object") return { ...EMPTY_CHOICES };
  const r = parsed as Record<string, unknown>;
  if (r.v !== 2 || r.batch !== batch) {
    clearMediaChoices(clientId);
    return { ...EMPTY_CHOICES };
  }
  return {
    picked: record(r.picked, isBool),
    formats: record(r.formats, isText),
    note: typeof r.note === "string" ? r.note.slice(0, NOTE_MAX_LENGTH) : "",
  };
}

export function writeMediaChoices(clientId: string, batch: string, choices: MediaChoices): void {
  const store = storage();
  if (!store) return;
  try {
    const value: StoredChoices = { v: 2, batch, ...choices };
    store.setItem(choicesStorageKey(clientId), JSON.stringify(value));
  } catch {
    // Storage full or blocked: the choices just do not survive a reload.
  }
}

export function clearMediaChoices(clientId: string): void {
  try {
    storage()?.removeItem(choicesStorageKey(clientId));
  } catch {
    // Nothing to do.
  }
}
