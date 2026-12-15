import type { Metadata } from "next";
import { BrandLogo } from "@/components/brand/BrandMark";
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
      <h1 className="mb-8 flex justify-center">
        <BrandLogo markClassName="size-9" wordmarkClassName="text-3xl" />
      </h1>
      <LoginForm deleted={deleted === "1"} />
    </div>
  );
}
