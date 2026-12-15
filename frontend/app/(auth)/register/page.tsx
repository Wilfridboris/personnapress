import type { Metadata } from "next";
import { BrandLogo } from "@/components/brand/BrandMark";
import { RegisterForm } from "./RegisterForm";

export const metadata: Metadata = {
  title: "Create account",
};

export default function RegisterPage() {
  return (
    <div className="w-full max-w-sm">
      <h1 className="mb-8 flex justify-center">
        <BrandLogo markClassName="size-9" wordmarkClassName="text-3xl" />
      </h1>
      <RegisterForm />
    </div>
  );
}
