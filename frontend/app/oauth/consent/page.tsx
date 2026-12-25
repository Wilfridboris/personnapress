import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { ConsentClient } from "./ConsentClient";

export const metadata: Metadata = {
  title: "Connect an AI app",
  robots: { index: false },
};

// The request loads on the client (TanStack Query): nothing comes from the address.
export default function ConsentPage() {
  if (!aiAgentsEnabled()) notFound();
  return <ConsentClient />;
}
