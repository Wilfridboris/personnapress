import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { ClipsLibrary } from "@/components/clipping/library/ClipsLibrary";

type Props = {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ open?: string | string[] }>;
};

export const metadata: Metadata = {
  title: "Clips",
  robots: { index: false },
};

/**
 * The Clips library of a Client (Story 31.12). Data is read in the client
 * component with TanStack Query: a server component calling the API loops in
 * Turbopack dev mode.
 */
export default async function ClipsLibraryPage({ params, searchParams }: Props) {
  const { id } = await params;
  // `?open=1` comes from Create's "Make clips from a recording".
  const { open } = await searchParams;
  const session = (await cookies()).get("session")?.value;
  if (!session) redirect("/login");
  return <ClipsLibrary clientId={id} focusOpenRecording={open === "1"} />;
}
