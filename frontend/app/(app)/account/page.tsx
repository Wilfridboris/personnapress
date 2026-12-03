import type { Metadata } from "next";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { AccountClient } from "./AccountClient";

export const metadata: Metadata = {
  title: "Account",
};

// Session check only: the plan and the profile load on the client (TanStack
// Query), so a failed plan request shows an error here instead of sending the
// user to /login, which would bounce back to /dashboard.
export default async function AccountPage() {
  const cookieStore = await cookies();
  const session = cookieStore.get("session")?.value;

  if (!session) {
    redirect("/login");
  }

  return <AccountClient />;
}
