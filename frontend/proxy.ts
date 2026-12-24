import { jwtVerify } from "jose";
import { NextRequest, NextResponse } from "next/server";
import { LOGIN_RETURN_PARAM, loginHrefFor, loginReturnPath } from "@/lib/loginReturn";

if (!process.env.JWT_SECRET) {
  throw new Error("JWT_SECRET environment variable is required");
}
const secret = new TextEncoder().encode(process.env.JWT_SECRET);

export async function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;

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
    pathname.startsWith("/headless-blog-api") ||
    pathname.startsWith("/github-publisher") ||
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
    if (!sessionCookie) {
      return NextResponse.redirect(new URL(loginHrefFor(pathname), request.url));
    }
    try {
      const { payload } = await jwtVerify(sessionCookie, secret);
      if (!payload.verified) {
        return NextResponse.redirect(new URL("/verify-email", request.url));
      }
      const onboardingCompleted = Boolean(payload.onboarding_completed);
      if (onboardingCompleted && pathname.startsWith("/onboarding")) {
        return NextResponse.redirect(new URL("/dashboard", request.url));
      }
      if (!onboardingCompleted && !pathname.startsWith("/onboarding")) {
        return NextResponse.redirect(new URL("/onboarding", request.url));
      }
      const requestHeaders = new Headers(request.headers);
      requestHeaders.set("x-user-id", payload.user_id as string);
      requestHeaders.set("x-plan-tier", payload.plan_tier as string);
      // Only the verified JWT may supply the resume step; drop any client-sent copy.
      requestHeaders.delete("x-onboarding-step");
      if (payload.onboarding_step != null && (payload.onboarding_step as number) >= 1) {
        requestHeaders.set("x-onboarding-step", String(payload.onboarding_step));
      }
      return NextResponse.next({ request: { headers: requestHeaders } });
    } catch {
      const response = NextResponse.redirect(new URL(loginHrefFor(pathname), request.url));
      response.cookies.delete("session");
      return response;
    }
  }

  // Signing in again while signed in: creating an access token needs a sign-in
  // newer than the last password reset, so /login must open for this key, and
  // so must "Forgot password?" from there.
  const signsInAgain =
    (pathname === "/login" || pathname === "/forgot-password") &&
    loginReturnPath(request.nextUrl.searchParams.get(LOGIN_RETURN_PARAM)) !== null;

  if (
    !signsInAgain &&
    (pathname === "/login" || pathname === "/register" || pathname === "/forgot-password") &&
    sessionCookie
  ) {
    try {
      await jwtVerify(sessionCookie, secret);
      return NextResponse.redirect(new URL("/dashboard", request.url));
    } catch {
      // expired or invalid — let them see the auth page
    }
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|images/|videos/|icons/|fonts/|vendor/|.*\\.(?:png|jpg|jpeg|gif|svg|ico|webp|mp4|webm|woff2?|ttf|eot)).*)"],
};
