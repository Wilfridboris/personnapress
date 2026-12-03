import type { Metadata } from "next";
import { LoginForm } from "./LoginForm";

export const metadata: Metadata = {
  title: "Log in",
};

interface LoginPageProps {
  searchParams: Promise<{ deleted?: string | string[] }>;
}

export default async function LoginPage({ searchParams }: LoginPageProps) {
  const { deleted } = await searchParams;
  return (
    <div className="w-full max-w-sm">
      <h1 className="font-display text-3xl font-bold text-ink mb-8 text-center">
        PersonnaPress
      </h1>
      <LoginForm deleted={deleted === "1"} />
    </div>
  );
}
