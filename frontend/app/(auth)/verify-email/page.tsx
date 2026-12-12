import type { Metadata } from "next";
import { VerifyEmailClient } from "./VerifyEmailClient";

export const metadata: Metadata = {
  title: "Check your inbox",
};

interface Props {
  searchParams: Promise<{ email?: string }>;
}

// `?email=` keeps older links working; new sign-ups pass the address through
// sessionStorage, so it is never put in a URL.
export default async function VerifyEmailPage({ searchParams }: Props) {
  const { email } = await searchParams;
  return (
    <div className="w-full max-w-sm">
      <VerifyEmailClient email={typeof email === "string" ? email : undefined} />
    </div>
  );
}
