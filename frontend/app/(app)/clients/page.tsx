import type { Metadata } from "next";
import { AllClientsClient } from "@/components/clients/AllClientsClient";

export const metadata: Metadata = {
  title: "All clients",
  robots: { index: false },
};

interface ClientsPageProps {
  searchParams: Promise<{ error?: string | string[] }>;
}

export default async function ClientsPage({ searchParams }: ClientsPageProps) {
  const { error } = await searchParams;
  // Any error value shows the same fixed notice; the value itself is never shown.
  return <AllClientsClient connectionError={!!error} />;
}
