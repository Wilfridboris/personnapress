import type { Metadata } from "next";
import { loginReturnPath } from "@/lib/loginReturn";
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
      <ForgotPasswordForm returnKey={typeof next === "string" && loginReturnPath(next) ? next : undefined} />
    </div>
  );
}
