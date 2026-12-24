import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";

function readApiOrigin(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL;
  // The AI agents page tells people to put this address in another app's
  // settings, so a production build must never fall back to localhost.
  if (!configured && process.env.NODE_ENV === "production" && aiAgentsEnabled()) {
    throw new Error("NEXT_PUBLIC_API_URL is required when NEXT_PUBLIC_AI_AGENTS_ENABLED is true.");
  }
  return (configured || "http://localhost:8000").replace(/\/+$/, "");
}

/** Where the backend answers, without a trailing slash. */
export const API_ORIGIN = readApiOrigin();
