import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { PlatformConnectionsClient } from "@/components/publishing/PlatformConnectionsClient";
import { parseCampaignId, parseOAuthReturnTo } from "@/lib/oauthState";

type Props = {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ return_to?: string | string[]; campaign_id?: string | string[] }>;
};

export const metadata: Metadata = {
  title: "Connections",
  robots: { index: false },
};

export default async function PlatformConnectionsPage({ params, searchParams }: Props) {
  const { id } = await params;
  // Fixed keys only: "media" sends sign-ins back to "Post my media" step 2,
  // "campaign" (with a UUID campaign id) back to that Campaign page.
  const query = await searchParams;
  const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
  const returnTo = parseOAuthReturnTo(first(query.return_to));
  const campaignId = parseCampaignId(first(query.campaign_id));

  const cookieStore = await cookies();
  const session = cookieStore.get("session")?.value;
  if (!session) redirect("/login");

  return (
    <div className="max-w-[720px] mx-auto px-8 py-10 max-md:px-0">
      <PlatformConnectionsClient clientId={id} returnTo={returnTo} campaignId={campaignId} />
    </div>
  );
}
