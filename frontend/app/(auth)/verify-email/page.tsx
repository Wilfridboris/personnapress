import type { Metadata } from "next";
import { cookies } from "next/headers";
import { LOGIN_RETURN_COOKIE, knownReturnKey } from "@/lib/loginReturn";
import { VerifyEmailClient } from "./VerifyEmailClient";

export const metadata: Metadata = {
  title: "Check your inbox",
};

interface Props {
  searchParams: Promise<{ email?: string; next?: string | string[] }>;
}

// `?email=` keeps older links working; new sign-ups pass the address through
// sessionStorage, so it is never put in a URL.
export default async function VerifyEmailPage({ searchParams }: Props) {
  const { email, next } = await searchParams;
  // "Wrong email?" goes back to sign-up, which must keep the key.
  const returnKey = knownReturnKey(next ?? (await cookies()).get(LOGIN_RETURN_COOKIE)?.value);
  return (
    <div className="w-full max-w-sm">
      <VerifyEmailClient email={typeof email === "string" ? email : undefined} returnKey={returnKey} />
    </div>
  );
}
