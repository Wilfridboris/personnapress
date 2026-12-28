import type { Metadata } from "next";
import { cookies } from "next/headers";
import { BrandLogo } from "@/components/brand/BrandMark";
import { LOGIN_RETURN_COOKIE, knownReturnKey } from "@/lib/loginReturn";
import { NEW_LINK_PARAM } from "@/lib/signupEmail";
import { VerifyEmailClient } from "./VerifyEmailClient";

interface Props {
  searchParams: Promise<{ email?: string; next?: string | string[]; [NEW_LINK_PARAM]?: string | string[] }>;
}

export async function generateMetadata({ searchParams }: Props): Promise<Metadata> {
  return { title: NEW_LINK_PARAM in (await searchParams) ? "Get a new link" : "Check your inbox" };
}

// `?email=` keeps older links working; new sign-ups pass the address through
// sessionStorage, so it is never put in a URL.
export default async function VerifyEmailPage({ searchParams }: Props) {
  const params = await searchParams;
  const { email, next } = params;
  // "Wrong email?" goes back to sign-up, which must keep the key.
  const returnKey = knownReturnKey(next ?? (await cookies()).get(LOGIN_RETURN_COOKIE)?.value);
  return (
    <div className="w-full max-w-sm">
      <div className="mb-8">
        <BrandLogo />
      </div>
      <VerifyEmailClient
        email={typeof email === "string" ? email : undefined}
        returnKey={returnKey}
        askFirst={NEW_LINK_PARAM in params}
      />
    </div>
  );
}
