import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { NewArticle } from "../../blog/new-article";

export const metadata: Metadata = {
  title: "New article",
  robots: { index: false },
};

export default async function NewArticlePage() {
  const cookieStore = await cookies();
  const session = cookieStore.get("session")?.value;
  if (!session) redirect("/login");

  // Server component does auth check ONLY (RSC loop rule).
  return <NewArticle />;
}
