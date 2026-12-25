import type { Metadata } from "next";
import { cookies } from "next/headers";
import { BrandLogo } from "@/components/brand/BrandMark";
import { LOGIN_RETURN_COOKIE, knownReturnKey } from "@/lib/loginReturn";
import { RegisterForm } from "./RegisterForm";

export const metadata: Metadata = {
  title: "Create account",
};

interface RegisterPageProps {
  searchParams: Promise<{ next?: string | string[] }>;
}

export default async function RegisterPage({ searchParams }: RegisterPageProps) {
  const { next } = await searchParams;
  const returnKey = knownReturnKey(next);
  // Kept from an earlier sign-up that did not finish: this one has no key.
  const staleKey = returnKey === undefined && (await cookies()).has(LOGIN_RETURN_COOKIE);
  return (
    <div className="w-full max-w-sm">
      <h1 className="mb-8 flex justify-center">
        <BrandLogo markClassName="size-9" wordmarkClassName="text-3xl" />
      </h1>
      <RegisterForm returnKey={returnKey} staleKey={staleKey} />
    </div>
  );
}
