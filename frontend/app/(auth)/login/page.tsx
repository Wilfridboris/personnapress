import type { Metadata } from "next";
import { cookies } from "next/headers";
import { BrandLogo } from "@/components/brand/BrandMark";
import { GOOGLE_FAILED, loginReturnPath } from "@/lib/loginReturn";
import { LoginForm } from "./LoginForm";

export const metadata: Metadata = {
  title: "Log in",
};

interface LoginPageProps {
  searchParams: Promise<{ deleted?: string | string[]; next?: string | string[]; error?: string | string[] }>;
}

export default async function LoginPage({ searchParams }: LoginPageProps) {
  const { deleted, next, error } = await searchParams;
  const returnKey = typeof next === "string" && loginReturnPath(next) ? next : undefined;
  // With a key the proxy lets signed-in people in, to sign in again.
  const signedIn = returnKey !== undefined && (await cookies()).has("session");
  return (
    <div className="w-full max-w-sm">
      <h1 className="mb-8 flex justify-center">
        <BrandLogo markClassName="size-9" wordmarkClassName="text-3xl" />
      </h1>
      <LoginForm
        deleted={deleted === "1"}
        returnKey={returnKey}
        signedIn={signedIn}
        googleFailed={returnKey !== undefined && error === GOOGLE_FAILED}
      />
    </div>
  );
}
