import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { ClipsLibrary } from "@/components/clipping/library/ClipsLibrary";

type Props = { params: Promise<{ id: string }> };

export const metadata: Metadata = {
  title: "Clips | PersonnaPress",
  robots: { index: false },
};

/**
 * The Clips library of a Client (Story 31.12). Data is read in the client
 * component with TanStack Query: a server component calling the API loops in
 * Turbopack dev mode.
 */
export default async function ClipsLibraryPage({ params }: Props) {
  const { id } = await params;
  const session = (await cookies()).get("session")?.value;
  if (!session) redirect("/login");
  return <ClipsLibrary clientId={id} />;
}
