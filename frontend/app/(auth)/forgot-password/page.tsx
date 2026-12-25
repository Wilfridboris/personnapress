import type { Metadata } from "next";
import { knownReturnKey } from "@/lib/loginReturn";
import { ForgotPasswordForm } from "./ForgotPasswordForm";

export const metadata: Metadata = {
  title: "Reset your password",
  robots: { index: false, follow: false },
};

interface ForgotPasswordPageProps {
  searchParams: Promise<{ next?: string | string[] }>;
}

export default async function ForgotPasswordPage({ searchParams }: ForgotPasswordPageProps) {
  const { next } = await searchParams;
  return (
    <div className="w-full max-w-sm">
      <ForgotPasswordForm returnKey={knownReturnKey(next)} />
    </div>
  );
}
