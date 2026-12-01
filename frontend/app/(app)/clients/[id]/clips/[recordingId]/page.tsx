import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { RecordingPage } from "@/components/clipping/library/RecordingPage";

type Props = { params: Promise<{ id: string; recordingId: string }> };

export const metadata: Metadata = {
  title: "Recording | Clips | PersonnaPress",
  robots: { index: false },
};

/**
 * One recording in the Clips area (Story 31.12); the path is the one
 * `clipsRecordingHref` builds (`/clients/{clientId}/clips/{recordingId}`).
 */
export default async function ClipsRecordingPage({ params }: Props) {
  const { id, recordingId } = await params;
  const session = (await cookies()).get("session")?.value;
  if (!session) redirect("/login");
  return <RecordingPage clientId={id} recordingId={recordingId} />;
}
