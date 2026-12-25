import type { NextRequest } from "next/server";
import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { answer, askBackend, keepReturn, notFound, readCookie } from "@/lib/oauthRequest";

/** What this browser was asked, for the consent page. */
export async function GET(request: NextRequest) {
  if (!aiAgentsEnabled()) return notFound();
  const cookie = readCookie(request);
  if ("state" in cookie) return keepReturn(request, answer({ state: cookie.state }), cookie);
  const reply = await askBackend(request, "GET", "request", { key: cookie.key, session: true });
  if (reply?.status !== 200) return answer({ error: { code: "NO_ANSWER", message: "Try again." } }, 502);
  return keepReturn(request, answer(reply.data), reply.data);
}
