import { type NextRequest, NextResponse } from "next/server";
import { CLIENT_ID_RE } from "@/lib/oauthState";
import { parseInstallationId } from "@/lib/githubSignIn";
import { githubNoticeRedirect, startGitHub } from "@/lib/githubStart";

/** Starts connecting GitHub, from a click on one of our own pages. */
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const clientId = searchParams.get("client_id");
  if (!clientId || !CLIENT_ID_RE.test(clientId)) {
    return NextResponse.json({ error: "Missing client_id" }, { status: 400 });
  }
  // A link on another site, in an email or in a chat must not change a connection.
  // Browsers that do not send the header pass: the account choice still protects them.
  const site = request.headers.get("sec-fetch-site");
  if (site && site !== "same-origin") {
    return githubNoticeRedirect(clientId, "other_site");
  }
  const choose = searchParams.get("choose") === "1";
  return startGitHub(request, clientId, {
    choose,
    install: searchParams.get("install") === "1",
    // It proves nothing: with a choice it can only be the first one in the list.
    installationId: choose ? parseInstallationId(searchParams.get("installation")) : undefined,
  });
}
