import { BrandLogo } from "@/components/brand/BrandMark";

/** No sidebar, banner or menu: the person came from another app to answer one question. */
export default function OAuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="flex min-h-screen items-start justify-center bg-paper px-4 py-10 md:py-16">
      <div className="w-full max-w-[480px]">
        <BrandLogo className="mb-8" />
        {children}
      </div>
    </main>
  );
}
