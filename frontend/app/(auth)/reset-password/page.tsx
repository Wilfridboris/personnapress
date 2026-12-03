import type { Metadata } from "next";
import { Suspense } from "react";
import { ResetPasswordClient } from "./ResetPasswordClient";

export const metadata: Metadata = {
  title: "Choose a new password",
  robots: { index: false, follow: false },
  // The token sits in the query string; never leak it to another origin.
  referrer: "no-referrer",
};

export default function ResetPasswordPage() {
  return (
    <div className="w-full max-w-sm">
      <Suspense
        fallback={<p className="text-sm text-graphite text-center">Loading...</p>}
      >
        <ResetPasswordClient />
      </Suspense>
    </div>
  );
}
