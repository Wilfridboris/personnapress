import { type NextRequest, NextResponse } from "next/server";
import { GITHUB_CODE_COOKIE, GITHUB_FAILED, isGitHubFlow, parseGitHubCodeCookie } from "@/lib/githubSignIn";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://localhost:8000";

function refusal(status: number, code: string, message: string): NextResponse {
  return NextResponse.json({ error: { code, message } }, { status });
}

/** The page asks how the sign-in it just came back from ended. */
export async function POST(request: NextRequest) {
  const body = (await request.json().catch(() => null)) as { client_id?: unknown; flow?: unknown } | null;
  const name = isGitHubFlow(body?.flow) ? `${GITHUB_CODE_COOKIE}${body.flow}` : null;
  const cookie = name ? parseGitHubCodeCookie(request.cookies.get(name)?.value) : null;
  if (!name || !cookie || body?.client_id !== cookie.clientId) {
    // The cookie stays: it belongs to the page of another Client.
    return refusal(409, "GITHUB_SIGN_IN_LOST", "This GitHub sign-in is no longer valid. Try again from the GitHub Pages card.");
  }

  /** The code works once, so its cookie goes whatever the outcome is. */
  const spent = (response: NextResponse) => {
    response.cookies.set(name, "", { path: "/api/auth/github", maxAge: 0 });
    return response;
  };

  try {
    const session = request.cookies.get("session")?.value;
    const res = await fetch(`${BACKEND_URL}/api/v1/clients/${cookie.clientId}/connections/github/callback`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(session ? { Cookie: `session=${session}` } : {}) },
      body: JSON.stringify({
        code: cookie.code,
        code_verifier: cookie.codeVerifier,
        choose: cookie.choose === true,
        installation_id: cookie.installationId ?? null,
      }),
    });
    const data = (await res.json()) as Record<string, unknown>;
    // Straight after an install an empty list means GitHub is not ready, or the
    // app went to an account of somebody else. Another install would not help.
    if (res.ok && data.status === "install" && cookie.afterInstall) {
      return spent(NextResponse.json({ status: "not_listed" }));
    }
    return spent(NextResponse.json(data, { status: res.status }));
  } catch {
    return spent(refusal(502, "GITHUB_SIGN_IN_FAILED", GITHUB_FAILED));
  }
}
