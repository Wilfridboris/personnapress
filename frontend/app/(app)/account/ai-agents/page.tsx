import type { Metadata } from "next";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";

import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { findTokenApp } from "@/lib/aiApps";
import { SIGN_IN_AGAIN_HREF } from "@/lib/loginReturn";
import { AiAgentsClient } from "./AiAgentsClient";

export const metadata: Metadata = {
  title: "AI agents",
};

interface AiAgentsPageProps {
  searchParams: Promise<{ app?: string | string[] }>;
}

// Session check only: the tokens load on the client (TanStack Query).
export default async function AiAgentsPage({ searchParams }: AiAgentsPageProps) {
  if (!aiAgentsEnabled()) notFound();

  const cookieStore = await cookies();
  if (!cookieStore.get("session")?.value) {
    redirect(SIGN_IN_AGAIN_HREF);
  }

  const { app } = await searchParams;
  return <AiAgentsClient initialApp={findTokenApp(app)?.id ?? null} />;
}
