import type { NextRequest } from "next/server";
import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { notFound, passDecision } from "@/lib/oauthRequest";

export async function POST(request: NextRequest) {
  return aiAgentsEnabled() ? passDecision(request, "cancel") : notFound();
}
