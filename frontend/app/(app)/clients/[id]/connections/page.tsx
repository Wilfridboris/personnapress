import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { PlatformConnectionsClient } from "@/components/publishing/PlatformConnectionsClient";
import { parseOAuthReturnTo } from "@/lib/oauthState";

type Props = {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ return_to?: string | string[] }>;
};

export const metadata: Metadata = {
  title: "Connections",
  robots: { index: false },
};

export default async function PlatformConnectionsPage({ params, searchParams }: Props) {
  const { id } = await params;
  // A fixed key only: "media" sends sign-ins back to "Post my media" step 2.
  const rawReturnTo = (await searchParams).return_to;
  const returnTo = parseOAuthReturnTo(Array.isArray(rawReturnTo) ? rawReturnTo[0] : rawReturnTo);

  const cookieStore = await cookies();
  const session = cookieStore.get("session")?.value;
  if (!session) redirect("/login");

  return (
    <div className="max-w-[720px] mx-auto px-8 py-10 max-md:px-0">
      <PlatformConnectionsClient clientId={id} returnTo={returnTo} />
    </div>
  );
}
