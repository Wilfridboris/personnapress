import { NextResponse, type NextRequest } from "next/server";
import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { askBackend, isSecret, readCookie, setRequestCookie, switchedOffPage } from "@/lib/oauthRequest";

/**
 * Where an app's sign-in link leads. The request becomes this browser's, its
 * secret moves from the address into a cookie, and the consent page follows
 * without anything in its address.
 */
export async function GET(request: NextRequest) {
  if (!aiAgentsEnabled()) return switchedOffPage();
  const ticket = request.nextUrl.searchParams.get("request");
  const cookie = readCookie(request);

  let value = "invalid";
  if (isSecret(ticket)) {
    const reply = await askBackend(request, "POST", "claim", { ticket, key: "key" in cookie ? cookie.key : undefined });
    if (reply?.status === 200 && isSecret(reply.data.key)) value = reply.data.key;
    else if (reply?.status === 410) value = "expired";
    else if (reply?.status !== 404) value = "unavailable";
  }

  // A fixed path, so no header can lead the browser to another site.
  const response = new NextResponse(null, {
    status: 303,
    headers: { Location: "/oauth/consent", "Cache-Control": "no-store" },
  });
  setRequestCookie(response, value);
  return response;
}
