import type { Metadata } from "next";
import { ClientsRedirectClient } from "@/components/clients/ClientsRedirectClient";

export const metadata: Metadata = {
  title: "Clients",
  robots: { index: false },
};

interface ClientsPageProps {
  searchParams: Promise<{ error?: string | string[] }>;
}

export default async function ClientsPage({ searchParams }: ClientsPageProps) {
  const { error } = await searchParams;
  // Any error value shows the same fixed notice; the value itself is never shown.
  return <ClientsRedirectClient connectionError={!!error} />;
}
