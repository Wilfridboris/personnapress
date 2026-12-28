import type { Metadata } from "next";
import { cookies } from "next/headers";
import { Suspense } from "react";
import { BrandLogo } from "@/components/brand/BrandMark";
import { LOGIN_RETURN_COOKIE, knownReturnKey } from "@/lib/loginReturn";
import { VerifyEmailConfirmClient } from "./VerifyEmailConfirmClient";

export const metadata: Metadata = {
  title: "Confirm your email",
  robots: { index: false, follow: false },
  // The token sits in the query string; never leak it to another origin.
  referrer: "no-referrer",
};

export default async function VerifyEmailConfirmPage() {
  // Someone whose email is confirmed already logs in, and still ends up where they were going.
  const returnKey = knownReturnKey((await cookies()).get(LOGIN_RETURN_COOKIE)?.value);
  return (
    <div className="w-full max-w-sm">
      <div className="mb-8">
        <BrandLogo />
      </div>
      <Suspense fallback={<p className="text-sm text-graphite">Loading...</p>}>
        <VerifyEmailConfirmClient returnKey={returnKey} />
      </Suspense>
    </div>
  );
}
