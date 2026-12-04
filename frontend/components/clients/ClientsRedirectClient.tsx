"use client";

import { useEffect, useId } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CircleAlert } from "lucide-react";
import { useClientStore } from "@/lib/stores/useClientStore";
import { PageHeader } from "@/components/ui/PageHeader";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";

interface ClientsRedirectClientProps {
  /**
   * Set when `/clients` was opened with `?error=` (a connection callback whose
   * state check failed). The page then stays and shows a fixed notice.
   */
  connectionError?: boolean;
}

export function ClientsRedirectClient({ connectionError = false }: ClientsRedirectClientProps) {
  const router = useRouter();
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);

  useEffect(() => {
    if (connectionError || !isInitialized) return;
    router.replace(activeClientId ? `/clients/${activeClientId}` : "/dashboard");
  }, [activeClientId, connectionError, isInitialized, router]);

  if (!connectionError) return null;
  return (
    <ConnectionNotFinishedNotice
      initialized={isInitialized}
      href={activeClientId ? `/clients/${activeClientId}/connections` : null}
    />
  );
}

const NOTICE_TITLE = "The connection did not finish";

function ConnectionNotFinishedNotice({ initialized, href }: { initialized: boolean; href: string | null }) {
  const titleId = useId();
  // The route's title says "Clients"; this notice is the page, so the tab names it.
  useDocumentTitle(NOTICE_TITLE);
  return (
    <div className="mx-auto max-w-xl px-4 py-12">
      <PageHeader title={NOTICE_TITLE} titleId={titleId} />
      <section
        role="alert"
        aria-labelledby={titleId}
        className="border-[1.5px] border-ink bg-white p-6 sm:p-8"
      >
        <div className="flex items-start gap-4">
          <CircleAlert className="size-6 shrink-0 text-danger mt-0.5" aria-hidden="true" />
          <div className="min-w-0">
            <p className="text-sm text-graphite text-pretty">
              PersonnaPress could not tell which client this sign-in was for, so nothing was connected. This can
              happen when the sign-in takes too long or is finished in another tab. Open the client&apos;s
              connections and connect again.
            </p>
            {/* The action waits for the client list, so it never changes inside the alert. */}
            {initialized && (
              <Link
                href={href ?? "/dashboard"}
                className="mt-6 inline-flex min-h-11 items-center border-[1.5px] border-ink bg-paper px-4 text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-paper focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                {href ? "Open connections" : "Go to dashboard"}
              </Link>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
