import { jwtVerify } from "jose";
import { NextRequest, NextResponse } from "next/server";
import { MCP_PAGE_HREF } from "@/lib/aiAgentsSwitch";
import {
  LOGIN_RETURN_COOKIE,
  LOGIN_RETURN_PARAM,
  SIGN_UP_SECONDS,
  knownReturnKey,
  loginHrefFor,
  loginReturnCookieOptions,
  loginReturnPath,
  returnKeyFor,
} from "@/lib/loginReturn";

if (!process.env.JWT_SECRET) {
  throw new Error("JWT_SECRET environment variable is required");
}
const secret = new TextEncoder().encode(process.env.JWT_SECRET);

/** Keeps the key until onboarding is finished, or removes an old one when there is no key. */
function keepReturnKey(response: NextResponse, key: string | undefined): NextResponse {
  if (key) response.cookies.set(LOGIN_RETURN_COOKIE, key, loginReturnCookieOptions(SIGN_UP_SECONDS, key));
  else response.cookies.delete(LOGIN_RETURN_COOKIE);
  return response;
}

export async function proxy(request: NextRequest) {
  const { pathname, searchParams } = request.nextUrl;

  const isPublicRoute =
    pathname === "/" ||
    pathname === "/sitemap.xml" ||
    pathname === "/robots.txt" ||
    pathname === "/llms.txt" ||
    pathname.startsWith("/login") ||
    pathname.startsWith("/register") ||
    pathname.startsWith("/verify-email") ||
    pathname.startsWith("/forgot-password") ||
    pathname.startsWith("/reset-password") ||
    pathname.startsWith("/api/auth/") ||
    pathname.startsWith("/api/webhooks/") ||
    pathname.startsWith("/api/email-capture") ||
    // The consent page for AI apps shows its own signed-out, unverified and unfinished states.
    pathname.startsWith("/oauth/") ||
    pathname.startsWith("/headless-blog-api") ||
    pathname.startsWith("/github-publisher") ||
    // Public also while AI agents are switched off, so it is a 404 and not a login page.
    pathname === MCP_PAGE_HREF ||
    pathname.startsWith(`${MCP_PAGE_HREF}/`) ||
    pathname.startsWith("/brand-voice-generator") ||
    pathname.startsWith("/ai-video-clip-maker") ||
    pathname.startsWith("/social-media-content-planner") ||
    pathname.startsWith("/best-ai-blog-writers") ||
    pathname.startsWith("/jasper-alternatives") ||
    pathname.startsWith("/copy-ai-alternatives") ||
    pathname.startsWith("/writesonic-alternatives") ||
    pathname.startsWith("/ai-blog-writer-for-saas-founders") ||
    pathname.startsWith("/ai-content-for-coaches") ||
    pathname.startsWith("/white-label-content-for-agencies") ||
    pathname.startsWith("/privacy") ||
    pathname.startsWith("/terms") ||
    pathname.startsWith("/blog") ||
    pathname.startsWith("/about") ||
    pathname.startsWith("/pricing");

  const sessionCookie = request.cookies.get("session")?.value;

  if (!isPublicRoute) {
    const app = searchParams.get("app");
    // Set only for a page that signing in may lead to; any other page has no key.
    const returnKey = returnKeyFor(pathname, app);
    if (!sessionCookie) {
      return NextResponse.redirect(new URL(loginHrefFor(pathname, app), request.url));
    }
    // Verifying an email and onboarding come first, then the page that was asked for.
    const firstTo = (path: string) => {
      const response = NextResponse.redirect(new URL(path, request.url));
      return returnKey ? keepReturnKey(response, returnKey) : response;
    };
    try {
      const { payload } = await jwtVerify(sessionCookie, secret);
      if (!payload.verified) {
        return firstTo("/verify-email");
      }
      const onboardingCompleted = Boolean(payload.onboarding_completed);
      if (onboardingCompleted && pathname.startsWith("/onboarding")) {
        return NextResponse.redirect(new URL("/dashboard", request.url));
      }
      if (!onboardingCompleted && !pathname.startsWith("/onboarding")) {
        return firstTo("/onboarding");
      }
      const requestHeaders = new Headers(request.headers);
      requestHeaders.set("x-user-id", payload.user_id as string);
      requestHeaders.set("x-plan-tier", payload.plan_tier as string);
      // Only the verified JWT may supply the resume step; drop any client-sent copy.
      requestHeaders.delete("x-onboarding-step");
      if (payload.onboarding_step != null && (payload.onboarding_step as number) >= 1) {
        requestHeaders.set("x-onboarding-step", String(payload.onboarding_step));
      }
      const response = NextResponse.next({ request: { headers: requestHeaders } });
      // Arrived: the key has done its work.
      if (returnKey && request.cookies.has(LOGIN_RETURN_COOKIE)) response.cookies.delete(LOGIN_RETURN_COOKIE);
      return response;
    } catch {
      const response = NextResponse.redirect(new URL(loginHrefFor(pathname, app), request.url));
      response.cookies.delete("session");
      return response;
    }
  }

  // Signing in again while signed in: creating an access token needs a sign-in
  // newer than the last password reset, so /login must open for this key, and
  // so must "Forgot password?" from there.
  const returnPath = loginReturnPath(searchParams.get(LOGIN_RETURN_PARAM));
  const signsInAgain = (pathname === "/login" || pathname === "/forgot-password") && returnPath !== null;

  if (
    !signsInAgain &&
    (pathname === "/login" || pathname === "/register" || pathname === "/forgot-password") &&
    sessionCookie
  ) {
    try {
      await jwtVerify(sessionCookie, secret);
      // "Connect your AI app" on the public pages leads to sign-up with a key:
      // someone who has an account goes straight to the page it stands for.
      return NextResponse.redirect(new URL(returnPath ?? "/dashboard", request.url));
    } catch {
      // expired or invalid — let them see the auth page
    }
  }

  // The sign-up form hands the key over here, and says so when there is none.
  if (pathname === "/verify-email" && searchParams.has(LOGIN_RETURN_PARAM)) {
    return keepReturnKey(NextResponse.next(), knownReturnKey(searchParams.get(LOGIN_RETURN_PARAM)));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|images/|videos/|icons/|fonts/|vendor/|.*\\.(?:png|jpg|jpeg|gif|svg|ico|webp|mp4|webm|woff2?|ttf|eot)).*)"],
};
