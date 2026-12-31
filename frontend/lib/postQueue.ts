/** How long one save of a post may take. After that it fails, and the next one runs. */
export const SAVE_TIME_LIMIT_MS = 30_000;

/** The last save of each post that is waiting or on its way. */
const tails = new Map<string, Promise<unknown>>();

/** `signal` is aborted when the time is up: a save looks at it before it uses a late answer. */
async function inTime<T>(save: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const tooLate = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error("The save took too long."));
      controller.abort();
    }, SAVE_TIME_LIMIT_MS);
  });
  try {
    return await Promise.race([save(controller.signal), tooLate]);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Runs the saves of one post one after another, in the order they were asked
 * for. Each save of a YouTube Short answers with the whole post: two at once
 * could answer in the wrong order and show an earlier version. A save that
 * fails, or never answers, does not stop the next one.
 */
export function inPostQueue<T>(
  campaignId: string,
  platform: string,
  save: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const key = `${campaignId}:${platform}`;
  const run = (tails.get(key) ?? Promise.resolve()).then(() => inTime(save));
  const tail = run.then(
    () => undefined,
    () => undefined,
  );
  tails.set(key, tail);
  void tail.then(() => {
    if (tails.get(key) === tail) tails.delete(key);
  });
  return run;
}
