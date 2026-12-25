import type { Metadata } from "next";
import { cookies, headers } from "next/headers";
import { OnboardingFlow } from "@/components/onboarding/OnboardingFlow";
import { LOGIN_RETURN_COOKIE, loginReturnPath } from "@/lib/loginReturn";

export const metadata: Metadata = {
  title: "Welcome",
  robots: { index: false },
};

export default async function OnboardingPage() {
  // Server component reads the onboarding_step from the request header forwarded
  // by proxy.ts (decoded from the JWT). The client component initializes step state
  // from this value so returning users resume where they left off (AC 1).
  const headerStore = await headers();
  const rawStep = headerStore.get("x-onboarding-step");
  const parsed = rawStep != null ? parseInt(rawStep, 10) : NaN;
  const initialStep = Number.isFinite(parsed) ? parsed : null;

  // Someone who came to connect an AI app goes there when onboarding is finished.
  const returnPath = loginReturnPath((await cookies()).get(LOGIN_RETURN_COOKIE)?.value);

  return <OnboardingFlow initialStep={initialStep} returnPath={returnPath} />;
}
