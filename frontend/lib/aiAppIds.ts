/** The ids of `lib/aiApps.ts`, in a file of their own: `proxy.ts` needs them without the copy. */
export const AI_APP_IDS = ["claude", "chatgpt", "claude-code", "cursor", "other"] as const;
export type AiAppId = (typeof AI_APP_IDS)[number];
