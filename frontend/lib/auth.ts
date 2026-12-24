import type { QueryClient } from "@tanstack/react-query";
import { fetchAPI } from "./api";
import { useClientStore } from "./stores/useClientStore";

export async function logout(router: { push: (path: string) => void }): Promise<void> {
  await fetchAPI("/auth/logout", { method: "POST" });
  useClientStore.getState().setClients([]);
  useClientStore.setState({ activeClientId: null, isInitialized: false });
  router.push("/login");
}

/**
 * Drops what the last account left in memory, for a sign-in that does not
 * reload the page. The saved Client choice stays, as it does on any page load:
 * AppShell replaces it when the new account does not have that Client.
 */
export function clearAccountData(queryClient: QueryClient): void {
  queryClient.clear();
  const { activeClientId } = useClientStore.getState();
  useClientStore.setState({ ...useClientStore.getInitialState(), activeClientId });
}
